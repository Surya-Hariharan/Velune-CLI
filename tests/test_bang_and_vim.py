"""!command passthrough and /vim."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from velune.cli.handlers import shell


class _Console:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *args, **_kw):
        self.lines.append(" ".join(str(a) for a in args))

    def text(self) -> str:
        return "\n".join(self.lines)


def _repl(tmp_path, registry=None, config=None):
    values = {
        "runtime.workspace": str(tmp_path),
        "runtime.tool_registry": registry,
        "runtime.config": config,
    }

    class _Container:
        def get(self, key):
            return values.get(key)

        def has(self, key):
            return key in values

    return SimpleNamespace(
        container=_Container(),
        console=_Console(),
        _conversation=[],
        _autosave=lambda force=False: None,
        _session_id="s",
        _execution_mode=None,
        _tool_session_grants=set(),
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [("!git status", True), ("!", True), ("what is 2!", False), ("hello !x", False)],
)
def test_routing(text, expected):
    assert shell.is_bang_input(text) is expected


def test_bare_bang_shows_usage(tmp_path):
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!"))
    assert "Usage" in repl.console.text()
    assert repl._conversation == []


def test_multiline_is_refused(tmp_path):
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!echo a\necho b"))
    assert "one command per line" in repl.console.text()


def test_runs_and_shares_output(tmp_path, monkeypatch):
    calls = {}

    async def fake_run(repl, tool, **kwargs):
        calls.update(kwargs)
        return {"exit_code": 1, "stdout": "1 failed", "stderr": "boom", "duration_ms": 3}

    monkeypatch.setattr("velune.cli.handlers.tool_chat.run_user_command_tool", fake_run)
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!pytest -q"))
    assert calls == {"command": "pytest -q"}
    assert "1 failed" in repl.console.text() and "exit 1" in repl.console.text()
    entry = repl._conversation[-1]
    assert entry["role"] == "tool"
    assert "pytest -q" in entry["content"] and "boom" in entry["content"]


def test_denied_command_is_reported_not_recorded(tmp_path, monkeypatch):
    async def fake_run(repl, tool, **kwargs):
        raise PermissionError("Command refused — destructive")

    monkeypatch.setattr("velune.cli.handlers.tool_chat.run_user_command_tool", fake_run)
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!rm -rf /"))
    assert "Not run" in repl.console.text()
    assert repl._conversation == []


def test_shell_syntax_note(tmp_path, monkeypatch):
    async def fake_run(repl, tool, **kwargs):
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr("velune.cli.handlers.tool_chat.run_user_command_tool", fake_run)
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!git log | head"))
    assert "without a shell" in repl.console.text()
    assert "(no output)" in repl._conversation[-1]["content"]


def test_huge_output_is_capped(tmp_path, monkeypatch):
    async def fake_run(repl, tool, **kwargs):
        return {"exit_code": 0, "stdout": "x" * 200_000, "stderr": ""}

    monkeypatch.setattr("velune.cli.handlers.tool_chat.run_user_command_tool", fake_run)
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!big"))
    assert len(repl._conversation[-1]["content"]) < shell._MAX_CONTEXT_CHARS + 500


def test_real_command_end_to_end(tmp_path):
    """Through the real permission gate and sandbox: a harmless read-only command."""
    repl = _repl(tmp_path)
    asyncio.run(shell.run_bang(repl, "!git --version"))
    out = repl.console.text()
    assert "git version" in out, out
    assert "exit 0" in out


def test_vim_toggle_persists(tmp_path, monkeypatch):
    saved = []
    monkeypatch.setattr(
        "velune.cli.handlers.settings.save_setting_to_toml",
        lambda repl, section, key, value: saved.append((section, key, value)) or True,
    )
    config = SimpleNamespace(display=SimpleNamespace(vim_mode=False))
    repl = _repl(tmp_path, config=config)
    modes = []
    repl._fullscreen_ui = SimpleNamespace(set_vim_mode=modes.append)
    asyncio.run(shell.cmd_vim(repl, ""))
    assert config.display.vim_mode is True and modes == [True]
    assert saved == [("display", "vim_mode", True)]
    asyncio.run(shell.cmd_vim(repl, "off"))
    assert config.display.vim_mode is False and modes[-1] is False
    asyncio.run(shell.cmd_vim(repl, "bogus"))
    assert "Unknown value" in repl.console.text()


def test_fullscreen_set_vim_mode_before_app():
    from velune.cli.fullscreen import FullscreenREPLUI

    ui = FullscreenREPLUI.__new__(FullscreenREPLUI)
    ui._app = None
    ui.set_vim_mode(True)
    assert ui._vim_mode is True
