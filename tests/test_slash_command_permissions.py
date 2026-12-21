"""Tests for the SlashCommand.permissions confirm-gate and the /memory clear fix.

Phase-3-style requirement: commands carry declarative permission metadata,
and a destructive action never runs without an actionable confirmation.
Before this fix, /memory clear wiped working memory immediately with no
confirmation at all — the one genuinely unguarded destructive built-in found
during the audit.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from velune.cli.handlers.confirm import confirm_destructive
from velune.cli.handlers.memory import cmd_memory
from velune.cli.slash_commands import SlashCommand, SlashCommandRegistry


def test_slash_command_permissions_defaults_to_empty():
    cmd = SlashCommand(name="x", aliases=[], description="d", usage="/x", handler=AsyncMock())
    assert cmd.permissions == ()


async def test_confirm_permission_blocks_handler_when_declined(monkeypatch):
    from velune.cli.repl import VeluneREPL

    repl = VeluneREPL.__new__(VeluneREPL)
    repl._registry = SlashCommandRegistry()
    repl._completer = None
    repl.console = MagicMock()
    repl.container = MagicMock()

    handler = AsyncMock()
    repl._registry.register(
        SlashCommand(
            name="dangerous",
            aliases=[],
            description="d",
            usage="/dangerous",
            handler=handler,
            permissions=("confirm",),
        )
    )
    monkeypatch.setattr(
        "velune.cli.handlers.confirm.confirm_destructive", AsyncMock(return_value=False)
    )

    await repl._handle_slash_command("/dangerous")

    handler.assert_not_awaited()
    repl.console.print.assert_any_call("[dim]Cancelled.[/dim]")


async def test_confirm_permission_runs_handler_when_accepted(monkeypatch):
    from velune.cli.repl import VeluneREPL

    repl = VeluneREPL.__new__(VeluneREPL)
    repl._registry = SlashCommandRegistry()
    repl._completer = None
    repl.console = MagicMock()
    repl.container = MagicMock()

    handler = AsyncMock()
    repl._registry.register(
        SlashCommand(
            name="dangerous",
            aliases=[],
            description="d",
            usage="/dangerous",
            handler=handler,
            permissions=("confirm",),
        )
    )
    monkeypatch.setattr(
        "velune.cli.handlers.confirm.confirm_destructive", AsyncMock(return_value=True)
    )

    await repl._handle_slash_command("/dangerous")

    handler.assert_awaited_once_with("")


async def test_command_without_confirm_permission_runs_unconditionally():
    from velune.cli.repl import VeluneREPL

    repl = VeluneREPL.__new__(VeluneREPL)
    repl._registry = SlashCommandRegistry()
    repl._completer = None
    repl.console = MagicMock()

    handler = AsyncMock()
    repl._registry.register(
        SlashCommand(name="safe", aliases=[], description="d", usage="/safe", handler=handler)
    )

    await repl._handle_slash_command("/safe")

    handler.assert_awaited_once()


async def test_confirm_destructive_honors_auto_accept():
    repl = MagicMock()
    repl.container.get.return_value = True  # runtime.auto_accept
    assert await confirm_destructive(repl, "Sure?") is True


async def test_confirm_destructive_refuses_without_a_tty(monkeypatch):
    """No TTY means nobody is there to answer — a destructive action must not
    proceed on the strength of a default."""
    monkeypatch.setattr("velune.cli.handlers.confirm.is_interactive_tty", lambda: False)
    repl = MagicMock()
    repl.container.get.return_value = False  # auto_accept off

    assert await confirm_destructive(repl, "Delete everything?", default=True) is False


async def _forget(monkeypatch, answer: bool) -> MagicMock:
    store = MagicMock()
    store.wait_until_ready = AsyncMock(return_value=True)
    store.get = AsyncMock(return_value=SimpleNamespace(id="p-abc123", text="use pnpm"))
    store.forget = AsyncMock(return_value=SimpleNamespace(count=1, vectors_removed=True))
    repl = MagicMock()
    repl.container.wait_ready = AsyncMock(return_value=True)
    repl.container.get.side_effect = {"runtime.memory_store": store}.get
    monkeypatch.setattr(
        "velune.cli.handlers.confirm.confirm_destructive", AsyncMock(return_value=answer)
    )
    await cmd_memory(repl, "forget p-abc")
    return store


async def test_memory_forget_does_nothing_without_confirmation(monkeypatch):
    (await _forget(monkeypatch, False)).forget.assert_not_called()


async def test_memory_forget_deletes_once_confirmed(monkeypatch):
    (await _forget(monkeypatch, True)).forget.assert_awaited_once_with("p-abc123")


async def test_memory_clear_deletes_nothing_and_says_what_to_use():
    repl = MagicMock()
    await cmd_memory(repl, "clear")
    repl.container.get.assert_not_called()
    assert "/memory forget session" in repl.console.print.call_args[0][0].plain
