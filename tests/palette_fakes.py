"""Slash commands used by the command palette tests."""

from __future__ import annotations

from velune.cli.slash_commands import SlashCommand


async def _noop(args: str) -> None:
    pass


def palette_commands() -> list[SlashCommand]:
    return [
        SlashCommand(
            name=name,
            aliases=aliases,
            description="d",
            usage=f"/{name}",
            handler=_noop,
            category=category,
        )
        for name, aliases, category in (
            ("help", [], "General"),
            ("memory", ["mem"], "Memory"),
            ("backup", [], "Session"),
            ("mcp", [], "Tools"),
        )
    ]
