"""Turns source code into symbols, calls and imports, using tree-sitter syntax trees."""

import inspect
import re
from dataclasses import dataclass, field
from functools import lru_cache

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

MAX_SIGNATURE = 500
FUNCTION_KINDS = {"function", "method"}


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str  # function, method, class, interface, type or enum
    parent: int | None  # index into ParsedFile.symbols; a parent always comes first
    signature: str
    docstring: str | None
    start_line: int  # 1-based and inclusive, like end_line; includes decorators
    end_line: int
    chunk_start: int  # start_line, or earlier when comments sit directly above


@dataclass(frozen=True)
class Call:
    name: str
    receiver: str | None  # "self" in self.save(); None for a plain call; "" if too complex
    line: int
    caller: int | None  # index of the enclosing symbol; None at module level


@dataclass(frozen=True)
class Import:
    module: str
    name: str | None  # None when the whole module is imported
    local: str  # what this file calls it
    line: int


@dataclass
class ParsedFile:
    symbols: list[Symbol] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)


@lru_cache
def _language(name: str) -> Language:
    return Language(
        {
            "python": tree_sitter_python.language,
            "javascript": tree_sitter_javascript.language,
            "typescript": tree_sitter_typescript.language_typescript,
            "tsx": tree_sitter_typescript.language_tsx,
        }[name]()
    )


def parse(language: str, content: str) -> ParsedFile:
    """Parse one file. Syntax errors are fine: tree-sitter still returns what it understood."""
    result = ParsedFile()
    source = content.encode()
    visit = _visit_python if language == "python" else _visit_javascript
    # An explicit stack, because deeply nested code would overflow Python's own.
    stack: list[tuple[Node, int | None]] = [
        (Parser(_language(language)).parse(source).root_node, None)
    ]
    while stack:
        node, scope = stack.pop()
        inner = visit(node, scope, source, result)
        stack.extend((child, inner) for child in reversed(node.named_children))
    return result


def _text(node: Node | None) -> str:
    return node.text.decode(errors="replace") if node is not None and node.text else ""


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _add_symbol(
    result: ParsedFile,
    source: bytes,
    scope: int | None,
    *,
    name: str,
    kind: str,
    span: Node,
    signature_from: Node,
    body: Node | None,
    docstring: str | None,
) -> int:
    end = body.start_byte if body is not None else signature_from.end_byte
    signature = " ".join(source[signature_from.start_byte : end].decode(errors="replace").split())
    start, chunk_start = _leading_lines(span)
    result.symbols.append(
        Symbol(
            name=name,
            kind=kind,
            parent=scope,
            signature=signature.rstrip(":{ ")[:MAX_SIGNATURE],
            docstring=docstring,
            start_line=start,
            end_line=span.end_point[0] + 1,
            chunk_start=chunk_start,
        )
    )
    return len(result.symbols) - 1


def _leading_lines(span: Node) -> tuple[int, int]:
    """First line of a definition, without and with the comments directly above it."""
    start = chunk_start = _line(span)
    previous = span.prev_named_sibling
    while previous is not None and previous.type in {"comment", "decorator"}:
        before = previous.prev_named_sibling
        trails_code = before is not None and before.end_point[0] == previous.start_point[0]
        if previous.end_point[0] + 1 < chunk_start - 1 or trails_code:
            break
        chunk_start = _line(previous)
        if previous.type == "decorator":
            start = chunk_start
        previous = before
    return start, chunk_start


def _is_class(result: ParsedFile, scope: int | None) -> bool:
    return scope is not None and result.symbols[scope].kind == "class"


_SIMPLE_RECEIVER = re.compile(r"[\w$.]{1,100}")


def _add_call(result: ParsedFile, target: Node | None, scope: int | None) -> None:
    if target is None:
        return
    if target.type in {"identifier", "type_identifier"}:
        result.calls.append(Call(_text(target), None, _line(target), scope))
    elif target.type in {"attribute", "member_expression"}:
        name = target.child_by_field_name("attribute") or target.child_by_field_name("property")
        receiver = _text(target.child_by_field_name("object"))
        if receiver.startswith("super"):
            receiver = "super"
        elif not _SIMPLE_RECEIVER.fullmatch(receiver):
            receiver = ""
        if name is not None:
            result.calls.append(Call(_text(name), receiver, _line(name), scope))


# --- Python ---


def _visit_python(node: Node, scope: int | None, source: bytes, result: ParsedFile) -> int | None:
    kind = node.type
    if kind in {"function_definition", "class_definition"}:
        parent = node.parent
        body = node.child_by_field_name("body")
        symbol_kind = "class" if kind == "class_definition" else "function"
        if symbol_kind == "function" and _is_class(result, scope):
            symbol_kind = "method"
        return _add_symbol(
            result,
            source,
            scope,
            name=_text(node.child_by_field_name("name")),
            kind=symbol_kind,
            span=parent if parent is not None and parent.type == "decorated_definition" else node,
            signature_from=node,
            body=body,
            docstring=_python_docstring(body),
        )
    if kind == "call":
        _add_call(result, node.child_by_field_name("function"), scope)
    elif kind == "decorator" and node.named_children:
        # "@cached" uses `cached` just as "@cached()" does; the latter is a call node already.
        _add_call(result, node.named_children[0], scope)
    elif kind == "import_statement":
        for item in node.children_by_field_name("name"):
            module = _text(item.child_by_field_name("name") or item)
            local = _text(item.child_by_field_name("alias")) or module
            result.imports.append(Import(module, None, local, _line(item)))
    elif kind == "import_from_statement":
        module = _text(node.child_by_field_name("module_name"))
        for item in node.children_by_field_name("name"):
            name = _text(item.child_by_field_name("name") or item)
            local = _text(item.child_by_field_name("alias")) or name
            result.imports.append(Import(module, name, local, _line(item)))
    return scope


def _python_docstring(body: Node | None) -> str | None:
    first = next((c for c in body.named_children if c.type != "comment"), None) if body else None
    if first is not None and first.type == "expression_statement" and first.named_children:
        first = first.named_children[0]
    if first is None or first.type != "string":
        return None
    text = "".join(_text(c) for c in first.named_children if c.type == "string_content")
    return inspect.cleandoc(text) or None


# --- JavaScript and TypeScript ---

_JS_DEFINITIONS = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "method_definition": "function",  # becomes "method" inside a class
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}
_JS_FUNCTION_VALUES = {"arrow_function", "function_expression", "generator_function"}
_JS_HOLDERS = {
    # Nodes that name a function by holding it: const f = () => {}, class fields, exports.f = ...
    "variable_declarator": ("name", "value"),
    "public_field_definition": ("name", "value"),
    "field_definition": ("property", "value"),
    "assignment_expression": ("left", "right"),
}


def _visit_javascript(
    node: Node, scope: int | None, source: bytes, result: ParsedFile
) -> int | None:
    kind = node.type
    if kind in _JS_DEFINITIONS:
        name = _text(node.child_by_field_name("name")) or "default"
        return _add_js_symbol(result, source, scope, name, _JS_DEFINITIONS[kind], node, node)
    if kind in _JS_HOLDERS:
        name_field, value_field = _JS_HOLDERS[kind]
        target, value = node.child_by_field_name(name_field), node.child_by_field_name(value_field)
        if target is not None and target.type == "member_expression":
            target = target.child_by_field_name("property")
        if target is not None and value is not None and value.type in _JS_FUNCTION_VALUES:
            return _add_js_symbol(result, source, scope, _text(target), "function", node, value)
        if kind == "variable_declarator" and target is not None and value is not None:
            _add_require(result, target, value)
    elif kind in _JS_FUNCTION_VALUES and _parent_type(node) == "export_statement":
        return _add_js_symbol(result, source, scope, "default", "function", node, node)
    elif kind == "call_expression":
        _add_call(result, node.child_by_field_name("function"), scope)
    elif kind == "new_expression":
        _add_call(result, node.child_by_field_name("constructor"), scope)
    elif kind in {"jsx_opening_element", "jsx_self_closing_element"}:
        element = node.child_by_field_name("name")
        if _text(element)[:1].isupper():  # lowercase names are HTML tags
            _add_call(result, element, scope)
    elif kind == "import_statement":
        _add_js_imports(result, node)
    return scope


def _parent_type(node: Node) -> str | None:
    return node.parent.type if node.parent is not None else None


def _add_js_symbol(
    result: ParsedFile,
    source: bytes,
    scope: int | None,
    name: str,
    kind: str,
    node: Node,
    value: Node,
) -> int:
    span = node
    # Widen to the whole statement: "export const f = ..." rather than "f = ...".
    while (parent := span.parent) is not None and (
        parent.type in {"export_statement", "expression_statement"}
        or (
            parent.type in {"lexical_declaration", "variable_declaration"}
            and parent.named_child_count == 1
        )
    ):
        span = parent
    if kind == "function" and _is_class(result, scope):
        kind = "method"
    has_body = kind in {"function", "method", "class"}
    return _add_symbol(
        result,
        source,
        scope,
        name=name,
        kind=kind,
        span=span,
        signature_from=span,
        body=value.child_by_field_name("body") if has_body else None,
        docstring=_jsdoc(span),
    )


def _jsdoc(span: Node) -> str | None:
    comment = span.prev_named_sibling
    while comment is not None and comment.type == "decorator":
        comment = comment.prev_named_sibling
    text = _text(comment) if comment is not None and comment.type == "comment" else ""
    if comment is None or not text.startswith("/**") or comment.end_point[0] + 1 < _line(span) - 1:
        return None
    lines = (line.strip().removeprefix("*").strip() for line in text[3:-2].splitlines())
    return "\n".join(lines).strip() or None


def _string_value(node: Node | None) -> str:
    return _text(node).strip("'\"`")


def _add_js_imports(result: ParsedFile, node: Node) -> None:
    module = _string_value(node.child_by_field_name("source"))
    clause = next((c for c in node.named_children if c.type == "import_clause"), None)
    for item in clause.named_children if clause is not None else []:
        if item.type == "identifier":
            # A default import can have any name; the exported symbol usually has the same one.
            result.imports.append(Import(module, _text(item), _text(item), _line(item)))
        elif item.type == "namespace_import" and item.named_children:
            result.imports.append(Import(module, None, _text(item.named_children[0]), _line(item)))
        elif item.type == "named_imports":
            for spec in item.named_children:
                name = _text(spec.child_by_field_name("name"))
                local = _text(spec.child_by_field_name("alias")) or name
                if name:
                    result.imports.append(Import(module, name, local, _line(spec)))


def _add_require(result: ParsedFile, target: Node, value: Node) -> None:
    """const a = require("./a") and const { b, c: d } = require("./a")."""
    arguments = value.child_by_field_name("arguments")
    if (
        value.type != "call_expression"
        or _text(value.child_by_field_name("function")) != "require"
        or arguments is None
        or not arguments.named_children
        or arguments.named_children[0].type != "string"
    ):
        return
    module = _string_value(arguments.named_children[0])
    if target.type == "identifier":
        result.imports.append(Import(module, None, _text(target), _line(target)))
    for item in target.named_children if target.type == "object_pattern" else []:
        if item.type == "shorthand_property_identifier_pattern":
            result.imports.append(Import(module, _text(item), _text(item), _line(item)))
        elif item.type == "pair_pattern":
            name = _text(item.child_by_field_name("key"))
            local = _text(item.child_by_field_name("value"))
            result.imports.append(Import(module, name, local, _line(item)))
