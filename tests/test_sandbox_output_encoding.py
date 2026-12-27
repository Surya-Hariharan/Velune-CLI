"""Command output is UTF-8 whatever the system's code page is."""

from __future__ import annotations

import pytest

from velune.execution.command_spec import CommandSpec
from velune.execution.sandbox import SubprocessSandbox

pytestmark = pytest.mark.usefixtures("interpreter_under_test_on_path")


def run(tmp_path, source: str):
    (tmp_path / "x.py").write_text(source, encoding="utf-8")
    spec = CommandSpec.from_string("python x.py", cwd=tmp_path, timeout=20.0)
    return SubprocessSandbox(tmp_path).execute(spec)


def test_utf8_bytes_from_any_program_are_kept(tmp_path):
    # "┐" and "←" contain bytes that Windows code page 1252 cannot decode at all.
    text = "before ┌──┐ ← ✓ é 🚀 after"
    result = run(
        tmp_path,
        "import sys\n"
        f"for s in (sys.stdout, sys.stderr): s.buffer.write({text!r}.encode('utf-8'))\n",
    )
    assert (result.exit_code, result.stdout, result.stderr) == (0, text, text)


def test_python_programs_can_print_any_character(tmp_path):
    result = run(tmp_path, "print('┌──┐ ✓ é 🚀')\n")
    assert (result.exit_code, result.stdout, result.stderr) == (0, "┌──┐ ✓ é 🚀\n", "")


def test_bytes_that_are_not_utf8_do_not_lose_the_rest(tmp_path):
    result = run(tmp_path, "import sys\nsys.stdout.buffer.write(b'start \\xe9\\xff end')\n")
    assert result.stdout.startswith("start ") and result.stdout.endswith(" end")
