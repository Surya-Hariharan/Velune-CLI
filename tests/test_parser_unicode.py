"""Symbols must be right when a file holds characters longer than one byte.

tree-sitter reports byte offsets. Using them on a ``str`` shifted every name after the first
accented letter or arrow, and dropped the imports whose shifted text no longer parsed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from velune.repository import parser as parser_mod
from velune.repository.grapher import RepositoryGrapher
from velune.repository.parser import RepositorySnapshotParser

pytest.importorskip("tree_sitter")

# {note} sits in a comment or docstring before everything that is extracted.
_SOURCES = {
    "a.py": (
        '"""{note}"""\nimport os\nfrom pkg.mod import thing\n\n\n'
        "class Foo(Base, pkg.Other):\n"
        "    def __init__(self, svc: UserService, n: int): ...\n\n"
        '    @app.get("/x")\n    @cached\n    def bar(self): ...\n\n\n'
        "async def baz(): ...\n"
    ),
    "a.ts": (
        '// {note}\nimport {{ a }} from "./mod";\nclass Foo {{\n  bar() {{}}\n}}\nfunction baz() {{}}\n'
    ),
    "a.js": (
        "// {note}\nimport a from './mod';\nclass Foo {{\n  bar() {{}}\n}}\nfunction baz() {{}}\n"
    ),
    "a.go": (
        '// {note}\npackage m\n\nimport "fmt"\n\ntype Foo struct{{}}\n\n'
        "func (f Foo) bar() {{}}\n\nfunc baz() {{}}\n"
    ),
    "a.rs": "// {note}\nuse std::fmt;\nstruct Foo;\nimpl Foo {{ fn bar() {{}} }}\nfn baz() {{}}\n",
}
_NOTES = (
    "naïve café",
    "→ … —",
    "日本語のコメント",
    "🚀🚀 emoji",
    "e\u0301 combining",
    "\u202e rtl",
)


def _parse(name: str, code: str):
    parser = RepositorySnapshotParser()
    result = parser._parse_tree_sitter(
        Path(name), code, _loaded(parser)._detect_language(Path(name))
    )
    return result


def _loaded(parser: RepositorySnapshotParser) -> RepositorySnapshotParser:
    if not parser._ensure_loaded():
        pytest.skip("no tree-sitter grammars")
    return parser


@pytest.mark.parametrize("name", _SOURCES)
@pytest.mark.parametrize("note", _NOTES)
def test_text_before_a_symbol_does_not_change_it(name: str, note: str) -> None:
    plain = _parse(name, _SOURCES[name].format(note="plain"))
    assert {"Foo", "bar", "baz"} <= {s.name for s in plain[0]}
    assert plain[1], "the sample has an import"
    assert _parse(name, _SOURCES[name].format(note=note)) == plain


@pytest.mark.parametrize(
    ("name", "code", "expected"),
    [
        (
            "a.py",
            "class Größe:\n    def mäße(self): ...\ndef 計算(): ...\n",
            ["Größe", "mäße", "計算"],
        ),
        ("a.ts", "class Größe { mäße() {} }\nfunction 計算() {}\n", ["Größe", "mäße", "計算"]),
        ("a.go", "package m\nfunc größe() {}\nfunc 計算() {}\n", ["größe", "計算"]),
        ("a.rs", "struct Größe;\nfn 計算() {}\n", ["Größe", "計算"]),
    ],
)
def test_names_that_are_not_ascii(name: str, code: str, expected: list[str]) -> None:
    assert sorted(s.name for s in _parse(name, code)[0]) == sorted(expected)


@pytest.mark.parametrize("separator", ["\f", "\v", "\x1c", "\x85", "\u2028", "\u2029"])
def test_decorators_after_a_character_only_python_calls_a_line_break(separator: str) -> None:
    code = f'"""a{separator}b{separator}c"""\n\n\n@app.get("/x")\n@cached\ndef view(): ...\n'
    (view,) = _parse("a.py", code)[0]
    assert view.name == "view"
    assert view.metadata["decorators"] == ["app.get", "cached"]


def test_windows_line_endings_with_accents() -> None:
    code = "# é\r\nimport os\r\n\r\n@cached\r\ndef view(): ...\r\n"
    symbols = _parse("a.py", code)[0]
    assert [(s.name, s.line_start) for s in symbols] == [("os", 2), ("view", 5)]
    assert symbols[1].metadata["decorators"] == ["cached"]


def test_an_import_after_an_accent_reaches_the_graph(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "core.py").write_text("x = 1\n", encoding="utf-8")
    main = tmp_path / "main.py"
    main.write_text('"""Größe → naïve."""\nimport pkg.core\n', encoding="utf-8")
    _loaded(RepositorySnapshotParser())
    symbols, _ = RepositorySnapshotParser().parse(main, main.read_text(encoding="utf-8"))

    grapher = RepositoryGrapher(tmp_path)
    files = ["main.py", "pkg/core.py"]
    for rel in files:
        grapher.add_file(rel, "python", 1)
    grapher.resolve_import_dependencies(files, symbols)

    assert grapher.get_dependencies("main.py") == ["pkg/core.py"]


def test_the_fallback_backends_agree_on_names_with_accents(monkeypatch) -> None:
    """The ast and regex backends work on characters already; they must stay right."""
    monkeypatch.setattr(parser_mod, "_ensure_tree_sitter", lambda: False)
    for name, note in (("a.py", _NOTES[0]), ("a.ts", _NOTES[1])):
        symbols, _ = RepositorySnapshotParser().parse(Path(name), _SOURCES[name].format(note=note))
        assert {"Foo", "baz"} <= {s.name for s in symbols}
