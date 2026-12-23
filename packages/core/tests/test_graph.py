from copilot_core.graph import build_edges
from copilot_core.parsing import parse


def links(**sources: str) -> set[tuple[str, str, str | None]]:
    """(kind, written name, target) for every edge; keys use __ for / and end in the language."""
    files = {}
    for key, content in sources.items():
        stem, _, extension = key.rpartition("_")
        language = {"py": "python", "ts": "typescript"}[extension]
        files[f"{stem.replace('__', '/')}.{extension}"] = parse(language, content)
    return {
        (
            edge.kind,
            edge.dst_name,
            f"{edge.target[0]}:{files[edge.target[0]].symbols[edge.target[1]].name}"
            if edge.target
            else None,
        )
        for edge in build_edges(files)
    }


def test_python_imports_link_to_their_definition() -> None:
    found = links(
        src__app__db_py="def connect(): pass\nclass Pool:\n    def make(self): pass\n",
        src__app__main_py=(
            "import os\nfrom app import db\nfrom .db import connect as c, Pool\n"
            "c()\ndb.connect()\nPool.make()\nos.connect()\n"
        ),
        other_py="def connect(): pass\n",
    )
    assert ("imports", ".db.connect", "src/app/db.py:connect") in found
    assert ("imports", "os", None) in found
    assert ("calls", "c", "src/app/db.py:connect") in found
    assert ("calls", "make", "src/app/db.py:make") in found
    # db.connect() is linked and os.connect() is not.
    assert ("calls", "connect", "src/app/db.py:connect") in found
    assert ("calls", "connect", None) in found


def test_methods_link_only_when_unambiguous() -> None:
    found = links(
        a_py=(
            "class A:\n"
            "    def run(self):\n        self.step()\n        x.unique()\n        x.step()\n"
            "        x.get()\n"
            "    def step(self): pass\n    def unique(self): pass\n    def get(self): pass\n"
        ),
        b_py="class B:\n    def step(self): pass\nprint()\n",
    )
    assert found == {
        ("calls", "step", "a.py:step"),  # self.step()
        ("calls", "step", None),  # x.step() could be A's or B's
        ("calls", "unique", "a.py:unique"),
        ("calls", "get", None),  # probably a dict
        ("calls", "print", None),
    }


def test_delegating_to_a_method_of_the_same_name_is_not_recursion() -> None:
    source = "class W:\n    def load(self):\n        self.inner.load()\n"
    assert links(a_py=source) == {("calls", "load", None)}
    recursive = source.replace("self.inner.load", "self.load")
    assert links(a_py=recursive) == {("calls", "load", "a.py:load")}


def test_typescript_paths() -> None:
    found = links(
        lib__util_ts="export function go() {}\n",
        lib__index_ts="export { go } from './util';\n",
        main_ts="import { go } from './lib';\nimport { go as g } from './lib/util.js';\n"
        "import { go as h } from 'lodash';\ngo(); g(); h();\n",
    )
    assert ("calls", "go", "lib/util.ts:go") in found  # through the re-export in index.ts
    assert ("calls", "g", "lib/util.ts:go") in found
    assert ("calls", "h", None) in found
