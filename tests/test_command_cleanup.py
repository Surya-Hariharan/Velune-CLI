"""Public command inventory, compatibility paths and dispatch safeguards."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from velune.cli.command_palette import CommandPalette
from velune.cli.model_palette import ModelPaletteModel
from velune.cli.registry import COMMAND_SPECS
from velune.cli.repl import VeluneREPL
from velune.cli.sessions import SessionStore
from velune.cli.slash_dispatcher import build_slash_registry


@pytest.fixture
def repl():
    instance = object.__new__(VeluneREPL)
    instance.console = MagicMock()
    instance.container = MagicMock()
    instance._registry = build_slash_registry(instance)
    instance._completer = None
    return instance


def test_public_commands_and_compatibility(repl):
    registry = repl._registry
    palette = CommandPalette(registry.all_unique())
    assert len(palette.model.commands) == 35
    assert sum(not s.hidden for s in COMMAND_SPECS) == 20
    for old, new in [("jobs", "tasks"), ("dashboard", "status"), ("stats", "usage")]:
        assert registry.get(old) is registry.get(new)
    for name in ("mode", "auto", "manual", "session", "delete", "push", "pr", "issue", "sb"):
        assert registry.get(name).hidden
        palette._buffer_text = lambda n=name: "/" + n
        assert not palette.is_active()


@pytest.mark.parametrize(
    ("text", "target", "argument"),
    [
        ("/permissions auto", "mode", "auto"),
        ("/permissions sandbox", "sandbox", ""),
        ("/effort max", "mode", "max"),
        ("/resume", "session", ""),
        ("/resume abcd1234", "session", "resume abcd1234"),
        ("/export", "session", "export"),
        ("/config vim", "vim", "status"),
        ("/config websearch on", "websearch", "on"),
        ("/config crashreports off", "crashreports", "off"),
        ("/doctor trace 10 shell", "trace", "10 shell"),
        ("/doctor hardware", "rig", ""),
        ("/tasks todos", "todos", ""),
        ("/skills git issue 42", "issue", "42"),
        ("/skills git pr Add a feature", "pr", "Add a feature"),
        ("/skills git push", "push", ""),
        ("/project index deep", "cognition", "deep"),
        ("/agents coding", "skills", "view coding"),
    ],
)
async def test_routes(repl, text, target, argument):
    handler = AsyncMock()
    setattr(repl, "_cmd_" + target, handler)
    await repl._handle_slash_command(text)
    handler.assert_awaited_once_with(argument)


async def test_effort_cannot_grant_permissions(repl):
    repl._cmd_mode = AsyncMock()
    await repl._handle_slash_command("/effort auto")
    repl._cmd_mode.assert_not_awaited()


async def test_model_delete_keeps_confirmation(repl, monkeypatch):
    from velune.cli.handlers import confirm
    from velune.providers.ollama_manager import OllamaManager

    for op in ("pull", "delete"):
        assert ModelPaletteModel.parse(f"/model {op} local") is None
    ask = AsyncMock(return_value=False)
    delete = AsyncMock()
    monkeypatch.setattr(confirm, "confirm_destructive", ask)
    monkeypatch.setattr(OllamaManager, "delete_model", delete)
    await repl._handle_slash_command("/model delete local")
    ask.assert_awaited_once()
    delete.assert_not_awaited()


async def test_rename_survives_another_snapshot(repl, tmp_path):
    repl._session_store = SessionStore(tmp_path)
    repl._session_id = "abcdef12"
    repl._conversation = [{"role": "user", "content": "Hello"}]
    repl._mode_manager = MagicMock()
    repl._mode_manager.current.value = "normal"
    repl.active_model = None
    repl.session_tokens = 0
    await repl._handle_slash_command("/rename Review the build")
    repl._conversation.append({"role": "assistant", "content": "Done"})
    await repl._handle_slash_command("/session save")
    assert repl._session_store.load_meta(repl._session_id).title == "Review the build"


@pytest.mark.parametrize("plain", [True, False])
async def test_copy_uses_current_conversation(repl, monkeypatch, plain):
    from velune.cli import clipboard

    repl._fullscreen_ui = None if plain else MagicMock()
    repl._plain_session = MagicMock() if plain else None
    repl._conversation = [{"role": "assistant", "content": "example\n```py\nprint(1)\n```"}]
    copy = MagicMock()
    monkeypatch.setattr(clipboard, "copy_to_clipboard", copy)
    await repl._handle_slash_command("/copy code")
    app = repl._plain_session.app if plain else repl._fullscreen_ui._app
    copy.assert_called_once_with(app, "print(1)")


def test_terminal_compatibility_and_primary_names():
    from typer.main import get_command

    from velune.cli.app import create_app

    root = get_command(create_app())
    commands = root.commands["project"].commands
    assert commands["init"].hidden and not commands["index"].hidden
    assert commands["init"].callback.__wrapped__ is commands["index"].callback.__wrapped__
    assert root.commands["logs"].commands["live"].hidden
    assert "--follow" in {option for p in root.commands["logs"].params for option in p.opts}


def test_logs_follow_routes_to_live(monkeypatch):
    from typer.testing import CliRunner

    from velune.cli.commands import trace

    live = MagicMock()
    monkeypatch.setattr(trace, "trace_live", live)
    result = CliRunner().invoke(trace.trace_cmd, ["--follow", "--type", "shell"])
    assert result.exit_code == 0, result.output
    assert live.call_args.args[1] == "shell"


def test_project_freshness_uses_requested_path(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from velune.cli.commands import context, workspace

    report = MagicMock()
    monkeypatch.setattr(context, "show_context", report)
    result = CliRunner().invoke(
        workspace.workspace_cmd, ["status", "--freshness", "--path", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert report.call_args.args[1] == tmp_path


def test_palette_preserves_exact_names_aliases_and_actions(repl):
    palette = CommandPalette(repl._registry.all_unique()).model
    for command in palette.commands:
        for key in (command.name, *command.aliases):
            row = palette.selected_match(key)
            assert row and row.command is command and row.subcommand is None, key
        for sub in command.subcommands:
            if sub.name.startswith("<"):
                continue
            row = palette.selected_match(sub.name, command)
            assert row and row.subcommand is sub, (command.name, sub.name)


def test_plain_tab_completion_uses_the_live_registry(repl):
    from prompt_toolkit.document import Document

    from velune.cli.handlers.plugins import _refresh_command_ui

    repl.container.get.return_value.list_all.return_value = [MagicMock(model_id="test-model")]
    repl._command_palette = None
    completer = repl._build_completer(plain=True)

    def options(text):
        return [item.text for item in completer.get_completions(Document(text), None)]

    for command in repl._registry.all_unique():
        if command.hidden:
            continue
        assert options("/" + command.name)[0] == command.name
        for sub in command.subcommands:
            if not sub.name.startswith("<"):
                assert sub.name in options("/" + command.name + " ")
    _refresh_command_ui(repl)
    assert options("/cfg web") == ["websearch"]
    assert options("/model use test") == ["test-model"]
    assert options("/m remove test") == ["test-model"]
    assert options("/model pull unknown") == []


def test_help_for_every_terminal_path(monkeypatch):
    import sys

    from typer.main import get_command
    from typer.testing import CliRunner

    from velune.cli.app import create_app

    app = create_app()
    runner = CliRunner()

    def walk(group, prefix):
        for name, child in getattr(group, "commands", {}).items():
            path = [*prefix, name]
            yield path
            yield from walk(child, path)

    for path in walk(get_command(app), []):
        # The root callback checks argv to skip runtime initialization for help.
        args = [*path, "--help"]
        monkeypatch.setattr(sys, "argv", ["velune", *args])
        result = runner.invoke(app, args)
        assert result.exit_code == 0, (path, result.exception, result.output)
        assert "Usage" in result.output, path


@pytest.mark.parametrize("action", ["connect", "disconnect", "refresh"])
async def test_unknown_mcp_server_reports_how_to_list_names(repl, action):
    repl._mcp_registry = MagicMock()
    repl._mcp_registry.status.return_value = []
    await repl._handle_slash_command(f"/mcp {action} missing")
    assert "/mcp servers" in repl.console.print.call_args.args[0]
    repl._mcp_registry.connect.assert_not_called()
    repl._mcp_registry.set_auto_connect.assert_not_called()


def test_plain_flag_before_chat_reaches_the_repl(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from velune.cli.app import create_app

    launch = MagicMock()
    monkeypatch.setattr("velune.kernel.entrypoint.launch", launch)
    monkeypatch.setattr("velune.cli.interactive.tty.is_interactive_tty", lambda: True)
    monkeypatch.setattr("velune.core.runtime.build_runtime", MagicMock())
    result = CliRunner().invoke(
        create_app(register="chat"), ["-w", str(tmp_path), "--plain", "chat"]
    )
    assert result.exit_code == 0, result.output
    assert launch.call_args.kwargs["plain"] is True
