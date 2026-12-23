"""Links calls and imports to the symbols they refer to, by name.

There is no type checker here, so this prefers no link over a wrong one. Every edge keeps the name
it was written with, so an unlinked call can still be found.
"""

import posixpath
from collections import defaultdict
from dataclasses import dataclass

from copilot_core.parsing import Import, ParsedFile

SymbolRef = tuple[str, int]  # file path, index into that file's symbols

_PYTHON_SUFFIXES = (".py", ".pyi", "/__init__.py", "/__init__.pyi")
_JS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_JS_SUFFIXES = ("", *_JS_EXTENSIONS, *(f"/index{ext}" for ext in _JS_EXTENSIONS))
_SELF = {"self", "cls", "this", "super"}
# obj.get() is almost always a built-in type's method, even if the repo defines one `get`.
_JS_BUILTIN_METHODS = """
add all apply at bind call catch close concat delete entries every exec filter find findIndex
finally flat flatMap forEach has includes indexOf join keys log map match next on push read
reduce replaceAll resolve reject set shift slice some splice test then toString trim unshift
values write
"""
_BUILTIN_METHODS = {
    *(name for kind in (str, bytes, list, dict, set, int) for name in dir(kind)),
    *_JS_BUILTIN_METHODS.split(),
}


@dataclass(frozen=True)
class Edge:
    path: str
    source: int | None
    kind: str  # "calls" or "imports"
    dst_name: str
    line: int
    target: SymbolRef | None


def build_edges(files: dict[str, ParsedFile]) -> list[Edge]:
    resolver = _Resolver(files)
    edges: dict[Edge, None] = {}  # a dict keeps order while dropping duplicates
    for path, parsed in files.items():
        imports = {item.local: item for item in parsed.imports}
        for item in parsed.imports:
            separator = "" if item.module.endswith((".", "/")) else "."
            name = f"{item.module}{separator}{item.name}" if item.name else item.module
            target = resolver.imported(path, item)
            edges[Edge(path, None, "imports", name, item.line, target)] = None
        for call in parsed.calls:
            target = resolver.called(path, imports, call.name, call.receiver, call.caller)
            edges[Edge(path, call.caller, "calls", call.name, call.line, target)] = None
    return list(edges)


class _Resolver:
    def __init__(self, files: dict[str, ParsedFile]) -> None:
        self.files = files
        # Later definitions win, so an overloaded function resolves to its implementation.
        self.functions: dict[tuple[str, str], int] = {}
        self.methods: dict[tuple[str, int, str], int] = {}
        for path, parsed in files.items():
            for index, symbol in enumerate(parsed.symbols):
                if symbol.kind == "method" and symbol.parent is not None:
                    self.methods[path, symbol.parent, symbol.name] = index
                elif symbol.parent is None:
                    self.functions[path, symbol.name] = index
                else:
                    self.functions.setdefault((path, symbol.name), index)
        self.functions_by_name: dict[str, list[SymbolRef]] = defaultdict(list)
        for (path, name), index in self.functions.items():
            if files[path].symbols[index].parent is None:
                self.functions_by_name[name].append((path, index))
        self.methods_by_name: dict[str, list[SymbolRef]] = defaultdict(list)
        for (path, _, name), index in self.methods.items():
            self.methods_by_name[name].append((path, index))
        # "src/pkg/mod.py" can be imported as pkg.mod or src.pkg.mod; index every tail.
        self.python_modules: dict[str, list[str]] = defaultdict(list)
        for path in files:
            suffix = next((s for s in reversed(_PYTHON_SUFFIXES) if path.endswith(s)), None)
            if suffix is not None:
                parts = path.removesuffix(suffix).split("/")
                for start in range(len(parts)):
                    self.python_modules[".".join(parts[start:])].append(path)

    def imported(self, path: str, item: Import) -> SymbolRef | None:
        if item.name is None:
            return None
        module = self.module_file(path, item.module)
        if module is None:
            return None
        if (module, item.name) in self.functions:
            return module, self.functions[module, item.name]
        # Packages often re-export names defined elsewhere in the repo.
        if self.submodule_file(path, item) is not None:
            return None
        return _only(self.functions_by_name[item.name])

    def called(
        self,
        path: str,
        imports: dict[str, Import],
        name: str,
        receiver: str | None,
        caller: int | None,
    ) -> SymbolRef | None:
        if receiver is None:
            if (path, name) in self.functions:
                return path, self.functions[path, name]
            return self.imported(path, imports[name]) if name in imports else None
        if receiver in _SELF:
            owner = self.enclosing_class(path, caller)
            if receiver != "super" and owner is not None and (path, owner, name) in self.methods:
                return path, self.methods[path, owner, name]
            return self.only_method(name)
        if receiver in imports:
            item = imports[receiver]
            module = (
                self.module_file(path, item.module)
                if item.name is None
                else self.submodule_file(path, item)
            )
            if module is not None:
                index = self.functions.get((module, name))
                return (module, index) if index is not None else None
            return self.method_of(self.imported(path, item), name)
        if (path, receiver) in self.functions:
            return self.method_of((path, self.functions[path, receiver]), name)
        if receiver.split(".")[0] in imports:
            return None  # a call into something imported that we cannot follow
        target = self.only_method(name)
        # Inside Wrapper.load, inner.load() is delegating to another object, not recursing.
        return None if target == (path, caller) else target

    def only_method(self, name: str) -> SymbolRef | None:
        return None if name in _BUILTIN_METHODS else _only(self.methods_by_name[name])

    def method_of(self, owner: SymbolRef | None, name: str) -> SymbolRef | None:
        if owner is None:
            return None
        index = self.methods.get((*owner, name))
        return (owner[0], index) if index is not None else None

    def enclosing_class(self, path: str, index: int | None) -> int | None:
        symbols = self.files[path].symbols
        while index is not None and symbols[index].kind != "class":
            index = symbols[index].parent
        return index

    def submodule_file(self, path: str, item: Import) -> str | None:
        """The file behind "from package import module"."""
        if not path.endswith((".py", ".pyi")):
            return None
        separator = "" if item.module.endswith(".") else "."
        return self.module_file(path, f"{item.module}{separator}{item.name}")

    def module_file(self, path: str, module: str) -> str | None:
        """The repo file a module name refers to, or None if it is a third-party package."""
        folder = posixpath.dirname(path)
        if path.endswith((".py", ".pyi")):
            name = module.lstrip(".")
            dots = len(module) - len(name)
            if dots == 0:
                return _only(self.python_modules.get(name, []))
            for _ in range(dots - 1):
                folder = posixpath.dirname(folder)
            base = posixpath.join(folder, *name.split(".")) if name else folder
            # At the repo root the package folder is "", so "/__init__.py" loses its slash.
            candidates = [(base + suffix).lstrip("/") for suffix in _PYTHON_SUFFIXES]
        else:
            if not module.startswith("."):
                return None
            base = posixpath.normpath(posixpath.join(folder, module))
            candidates = [base + suffix for suffix in _JS_SUFFIXES]
            # TypeScript imports "./a.js" to mean "./a.ts".
            stem, extension = posixpath.splitext(base)
            if extension in _JS_EXTENSIONS:
                candidates += [stem + suffix for suffix in _JS_EXTENSIONS]
        return next((c for c in candidates if c in self.files), None)


def _only[T](items: list[T]) -> T | None:
    return items[0] if len(items) == 1 else None
