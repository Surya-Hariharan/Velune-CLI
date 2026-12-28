"""Exercise every built-in help route and palette entry without running mutations."""

from __future__ import annotations

import sys

from typer.main import get_command
from typer.testing import CliRunner

from velune.cli.app import create_app
from velune.cli.command_palette import CommandPaletteModel
from velune.cli.repl import VeluneREPL
from velune.cli.slash_dispatcher import build_slash_registry


def test_all_terminal_help_routes(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = create_app()
    runner = CliRunner()

    def walk(command, path):
        # The real root callback inspects argv before starting services.
        monkeypatch.setattr(sys, "argv", ["velune", *path, "--help"])
        result = runner.invoke(app, [*path, "--help"], color=False)
        assert result.exit_code == 0, (path, result.exception)
        assert "Usage" in result.output and "Traceback" not in result.output, path
        for name, child in getattr(command, "commands", {}).items():
            walk(child, [*path, name])

    walk(get_command(app), [])


def test_all_builtin_handlers_aliases_and_palette_rows(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    registry = build_slash_registry(VeluneREPL.__new__(VeluneREPL))
    palette = CommandPaletteModel(registry.all_unique())
    for command in registry.all_unique():
        assert callable(command.handler), command.name
        for key in [command.name, *command.aliases]:
            assert registry.get(key) is command, key
        for entry in command.subcommands:
            matches = palette.sub_matches(command, entry.name.lstrip("<"))
            assert any(row.subcommand == entry for row in matches), (command.name, entry.name)
    for name in ("mcp", "crashreports"):
        cmd = registry.get(name)
        options = cmd.usage.split("[", 1)[1].split("]", 1)[0].split("|")
        assert set(options) == {item.name for item in cmd.subcommands}
    assert {item.name for item in registry.get("plan").subcommands} >= {"--status", "--resume"}
