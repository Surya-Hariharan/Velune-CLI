"""Regressions: bare "/" must not crash the REPL; diff panels must not double-space."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from velune.cli.repl import VeluneREPL
from velune.execution.diff_preview import DiffPreview, FileDiff


def test_bare_slash_is_not_an_error():
    out = io.StringIO()
    repl = SimpleNamespace(console=Console(file=out, width=80))
    for text in ("/", "/   "):
        asyncio.run(VeluneREPL._handle_slash_command(repl, text))
    assert "/help" in out.getvalue()


def _render(diff: FileDiff) -> str:
    buf = io.StringIO()
    DiffPreview(Console(file=buf, width=80, color_system=None)).render_diff(diff)
    return buf.getvalue()


def test_modify_diff_has_no_blank_line_between_changes():
    p = Path.cwd() / "app.py"
    text = _render(FileDiff(p, "def f():\n    return 1\n", "def f():\n    return 2\n", False, False))
    lines = [ln.strip("\u2502 ") for ln in text.splitlines()]
    i = lines.index("-    return 1")
    assert lines[i + 1] == "+    return 2"


def test_new_file_panel_has_no_phantom_line_and_relative_title():
    p = Path.cwd() / "sub" / "a.txt"
    text = _render(FileDiff(p, "", "one\n", True, False))
    assert " 2 " not in text
    assert str(Path.cwd()) not in text
