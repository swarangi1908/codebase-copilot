from copilot_core.parsing import ParsedFile, parse


def outline(parsed: ParsedFile) -> list[tuple[str, str, str | None, int, int]]:
    return [
        (
            s.kind,
            s.name,
            parsed.symbols[s.parent].name if s.parent is not None else None,
            s.start_line,
            s.end_line,
        )
        for s in parsed.symbols
    ]


PYTHON = '''\
import os.path
from .db import connect as open_db, close

# Serves requests.
@app.route("/")
@cached
async def index(
    request, page: int = 1
) -> str:
    """Home page.

    More text.
    """
    def helper():
        return 1
    return render(helper())


class Store(Base):
    """Keeps things."""
    limit = 3

    def get(self, key):
        return self.db.fetch(key)
'''


def test_python_symbols() -> None:
    parsed = parse("python", PYTHON)
    assert outline(parsed) == [
        ("function", "index", None, 5, 16),
        ("function", "helper", "index", 14, 15),
        ("class", "Store", None, 19, 24),
        ("method", "get", "Store", 23, 24),
    ]
    index, _, store, _ = parsed.symbols
    assert index.signature == "async def index( request, page: int = 1 ) -> str"
    assert index.docstring == "Home page.\n\nMore text."
    assert index.chunk_start == 4
    assert (store.signature, store.docstring) == ("class Store(Base)", "Keeps things.")


def test_python_calls_and_imports() -> None:
    parsed = parse("python", PYTHON)
    callers = [
        (c.name, c.receiver, parsed.symbols[c.caller].name if c.caller is not None else None)
        for c in parsed.calls
    ]
    assert callers == [
        ("route", "app", None),
        ("cached", None, None),
        ("render", None, "index"),
        ("helper", None, "index"),
        ("fetch", "self.db", "get"),
    ]
    assert [(i.module, i.name, i.local) for i in parsed.imports] == [
        ("os.path", None, "os.path"),
        (".db", "connect", "open_db"),
        (".db", "close", "close"),
    ]


TSX = """\
import React, { useState as state } from "react";
import * as api from "./api";

/** Shows a user. */
export const Card = ({ id }: Props) => {
  const [user] = state(null);
  return <Avatar user={api.load(id)} />;
};

export interface Props { id: string }
type Id = string;
enum Color { Red }

export default class Store<T> extends Base {
  private save = async () => { this.flush(); };
  @logged()
  flush(): void { new Queue(); }
}
"""


def test_typescript_symbols_calls_and_imports() -> None:
    parsed = parse("tsx", TSX)
    assert outline(parsed) == [
        ("function", "Card", None, 5, 8),
        ("interface", "Props", None, 10, 10),
        ("type", "Id", None, 11, 11),
        ("enum", "Color", None, 12, 12),
        ("class", "Store", None, 14, 18),
        ("method", "save", "Store", 15, 15),
        ("method", "flush", "Store", 16, 17),
    ]
    card = parsed.symbols[0]
    assert card.docstring == "Shows a user."
    assert card.signature == "export const Card = ({ id }: Props) =>"
    assert [(c.name, c.receiver) for c in parsed.calls] == [
        ("state", None),
        ("Avatar", None),
        ("load", "api"),
        ("flush", "this"),
        ("logged", None),
        ("Queue", None),
    ]
    assert [(i.module, i.name, i.local) for i in parsed.imports] == [
        ("react", "React", "React"),
        ("react", "useState", "state"),
        ("./api", None, "api"),
    ]


def test_commonjs() -> None:
    parsed = parse(
        "javascript",
        "const { a, b: c } = require('./x');\n"
        "exports.run = function () { return a(); };\n"
        "App.prototype.stop = () => c();\n",
    )
    assert outline(parsed) == [("function", "run", None, 2, 2), ("function", "stop", None, 3, 3)]
    assert [(i.module, i.name, i.local) for i in parsed.imports] == [
        ("./x", "a", "a"),
        ("./x", "b", "c"),
    ]


def test_broken_and_deeply_nested_code_do_not_crash() -> None:
    assert parse("python", "def ok():\n    pass\n\ndef broken(:\n").symbols[0].name == "ok"
    parse("javascript", "(" * 5000 + ")" * 5000)
