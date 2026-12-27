"""Switching projects inside a session: paths, settings and approvals are per project."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from velune.cli.handlers.workspace import _resolve_project_path, _unquote
from velune.cli.workspaces import _load_workspace_config
from velune.context.mentions import parse_mentions
from velune.kernel.registry import ServiceContainer


@pytest.mark.parametrize(
    ("typed", "path"),
    [
        ('"C:\\My Projects\\app"', "C:\\My Projects\\app"),
        ("'/home/me/my app'", "/home/me/my app"),
        ("plain dir", "plain dir"),
        ('"unbalanced', '"unbalanced'),
        ("it's/here", "it's/here"),
    ],
)
def test_quotes_around_a_typed_path_are_dropped(typed, path):
    assert _unquote(typed) == path


def test_a_relative_path_is_taken_from_the_open_project(tmp_path):
    repl = MagicMock()
    repl.container.get.return_value = tmp_path
    assert _resolve_project_path(repl, "sub dir") == tmp_path / "sub dir"
    assert _resolve_project_path(repl, str(tmp_path / "x")) == tmp_path / "x"


def _container(config_path: Path | None = None) -> ServiceContainer:
    container = ServiceContainer()
    container.register_instance("runtime.config", "previous")
    container.register_instance("runtime.config_path", config_path)
    return container


def test_the_new_project_gets_its_own_settings(tmp_path):
    (tmp_path / "velune.toml").write_text('[project]\nname = "second"\n', encoding="utf-8")
    container, notes = _container(), []
    _load_workspace_config(container, tmp_path, notes)
    assert container.get("runtime.config").project.name == "second"
    assert not notes


def test_a_config_file_chosen_at_launch_stays(tmp_path):
    container = _container(tmp_path / "chosen.toml")
    _load_workspace_config(container, tmp_path, [])
    assert container.get("runtime.config") == "previous"


async def test_grants_and_rewind_do_not_follow_into_the_next_project(tmp_path):
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.history import FileHistory

    from velune.cli.repl import VeluneREPL

    repl = SimpleNamespace(
        _tool_session_grants={"run_command"},
        _history_file=tmp_path / "new_history",
        _fullscreen_ui=MagicMock(buffer=Buffer(history=FileHistory(str(tmp_path / "old_history")))),
        _plain_session=None,
        _permission_gate=object(),  # its boundary is the old project
        _last_turn_journal=object(),
        _sent_summary=object(),
        _cached_branch="main",
        _build_workspace_extensions=MagicMock(),
        _build_registry=MagicMock(),
        _apply_workspace_trust=AsyncMock(return_value=False),
        _load_workspace_extensions=AsyncMock(),
        _completer=None,
        _command_palette=None,
    )
    buffer = repl._fullscreen_ui.buffer
    buffer.text = "old draft"
    buffer.history.append_string("old prompt")
    await VeluneREPL._rescope_to_workspace(repl)
    assert not buffer.text and not buffer.history.get_strings()
    buffer.history.append_string("new prompt")
    assert list(FileHistory(str(repl._history_file)).load_history_strings()) == ["new prompt"]
    repl._fullscreen_ui.clear.assert_called_once()
    assert repl._tool_session_grants == set()
    assert repl._permission_gate is None
    assert repl._last_turn_journal is None
    assert repl._sent_summary is None
    repl._load_workspace_extensions.assert_awaited_once_with(False)


def test_file_commands_print_to_the_current_console():
    from velune.cli.slash_dispatcher import _ReplConsole

    repl = SimpleNamespace(console=MagicMock())
    bound = _ReplConsole(repl)
    repl.console = MagicMock()  # the full-screen interface swaps it in later
    bound.print("hi")
    repl.console.print.assert_called_once_with("hi")


def test_a_mentioned_utf8_file_is_read_as_utf8(tmp_path):
    (tmp_path / "note.py").write_text("greeting = 'héllo ✓'\n", encoding="utf-8")
    _, mentions, _ = parse_mentions("look at @note.py", tmp_path)
    assert "héllo ✓" in mentions[0].content
