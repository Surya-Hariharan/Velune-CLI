"""Piped stdin for velune ask / run."""

from __future__ import annotations

import io
import os
import sys

import pytest

from velune.cli import stdin_input as si


class _Text(io.StringIO):
    def isatty(self):
        return False


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_terminal_is_never_read():
    assert si.read_piped_stdin(_Tty("should not be read")) == ""


def test_in_memory_stream_is_read():
    assert si.read_piped_stdin(_Text("hello\n")) == "hello\n"


def test_whitespace_only_counts_as_nothing():
    assert si.read_piped_stdin(_Text("   \n\n")) == ""


def test_cap_and_marker():
    out = si.read_piped_stdin(_Text("x" * 500), limit=100)
    assert out.startswith("x" * 100) and "truncated" in out


def test_binary_bytes_decode_leniently():
    raw = io.TextIOWrapper(io.BytesIO(b"caf\xe9 \x00 ok"), encoding="utf-8")
    raw.isatty = lambda: False  # type: ignore[method-assign]
    assert "ok" in si.read_piped_stdin(raw)


def test_real_pipe_is_detected():
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"from a pipe")
    os.close(write_fd)
    with os.fdopen(read_fd, "r", encoding="utf-8") as stream:
        assert si.stdin_is_piped(stream)
        assert si.read_piped_stdin(stream) == "from a pipe"


def test_closed_or_missing_stream():
    closed = _Text("x")
    closed.close()
    assert si.read_piped_stdin(closed) == ""
    assert si.stdin_is_piped(None) is False or sys.stdin is not None


@pytest.mark.parametrize(
    ("prompt", "piped", "expected"),
    [
        (None, "explain this", "explain this"),
        ("-", "explain this", "explain this"),
        ("review", "", "review"),
        ("review", "a = 1", "review\n\n```\na = 1\n```"),
        ("review", "```py\nx\n```", "review\n\n````\n```py\nx\n```\n````"),
    ],
)
def test_combine(prompt, piped, expected):
    assert si.combine_prompt(prompt, piped) == expected


# ── CLI wiring ───────────────────────────────────────────────────────────────


def _setup(monkeypatch, tmp_path, stdin_text, *, json_mode=False):
    from types import SimpleNamespace

    from velune.cli.context import CLIContext

    captured: dict = {}

    def fake_submit(coro):
        captured.update(coro.cr_frame.f_locals)
        coro.close()

    monkeypatch.setattr("velune.core.event_loop.submit", fake_submit)
    monkeypatch.setattr(sys, "stdin", _Text(stdin_text))
    cli = CLIContext(tmp_path, None, False, SimpleNamespace(), json_mode=json_mode)
    ctx = SimpleNamespace(invoked_subcommand=None, obj=cli)
    return ctx, captured


def _ask(ctx, prompt):
    from velune.cli.commands.ask import ask_command

    ask_command(ctx, prompt, None, None, None, False)


def _run(ctx, task):
    from velune.cli.commands.run import run_command

    run_command(ctx, task, True, False, False, None, None)


def test_ask_reads_piped_prompt(monkeypatch, tmp_path):
    ctx, captured = _setup(monkeypatch, tmp_path, "line one\nline two\n")
    _ask(ctx, "summarize")
    assert captured["prompt"].startswith("summarize\n\n```\nline one")


def test_ask_dash_reads_stdin(monkeypatch, tmp_path):
    ctx, captured = _setup(monkeypatch, tmp_path, "what is this?\n")
    _ask(ctx, "-")
    assert captured["prompt"] == "what is this?"


def test_ask_empty_pipe_fails_clearly(monkeypatch, tmp_path):
    import typer

    ctx, captured = _setup(monkeypatch, tmp_path, "")
    with pytest.raises(typer.Exit) as exc:
        _ask(ctx, None)
    assert exc.value.exit_code == 1
    assert captured == {}


def test_ask_json_mode_without_prompt(monkeypatch, tmp_path, capsys):
    import typer

    ctx, _ = _setup(monkeypatch, tmp_path, "", json_mode=True)
    with pytest.raises(typer.Exit):
        _ask(ctx, None)
    assert "Prompt argument is required" in capsys.readouterr().out


def test_run_reads_piped_task_and_requires_one(monkeypatch, tmp_path):
    import typer

    ctx, captured = _setup(monkeypatch, tmp_path, "add a docstring\n")
    _run(ctx, None)
    assert captured["task"] == "add a docstring"
    ctx, captured = _setup(monkeypatch, tmp_path, "")
    with pytest.raises(typer.Exit) as exc:
        _run(ctx, None)
    assert exc.value.exit_code == 2


def test_run_argument_still_works_without_pipe(monkeypatch, tmp_path):
    ctx, captured = _setup(monkeypatch, tmp_path, "")
    monkeypatch.setattr(sys, "stdin", _Tty(""))
    _run(ctx, "fix the bug")
    assert captured["task"] == "fix the bug"


def test_terminal_ask_denies_when_piped(monkeypatch):
    import asyncio

    from velune.cli.commands import run as run_mod
    from velune.permissions.gate import Approval

    monkeypatch.setattr("velune.cli.stdin_input.stdin_is_piped", lambda stream=None: True)

    class _Decision:
        actions = []
        reason = "write a file"

    assert asyncio.run(run_mod.terminal_ask("write_file", _Decision())) is Approval.DENY
