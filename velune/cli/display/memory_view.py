"""How memories and memory status look, in the REPL and in ``velune memory`` alike."""

from __future__ import annotations

import textwrap
from collections.abc import Iterable
from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text

from velune.cli import design, ui
from velune.memory.store import MODEL_LIMIT, PINNED_TOKENS, Memory
from velune.memory.tiers.semantic import format_age

PIN = "★"
PINNED, PROJECT, AUTO, USER = "Pinned", "Project", "Saved by Velune", "User (every project)"


def group_of(memory: Memory) -> str:
    """The heading a memory is listed under."""
    if memory.pinned:
        return PINNED
    if memory.origin == "model":
        return AUTO
    return USER if memory.scope == "user" else PROJECT


def grouped(memories: Iterable[Memory]) -> list[tuple[str, list[Memory]]]:
    """Memories under their headings, in display order, without empty headings."""
    groups: dict[str, list[Memory]] = {PINNED: [], PROJECT: [], AUTO: [], USER: []}
    for memory in memories:
        groups[group_of(memory)].append(memory)
    return [(name, items) for name, items in groups.items() if items]


def one_line(text: str, width: int = 100) -> str:
    """*text* on one line, cut to *width*."""
    text = " ".join(text.split())
    return text if len(text) <= width else textwrap.wrap(text, width - 1)[0] + "…"


def detail_lines(memory: Memory, now: float) -> list[tuple[str, str]]:
    """``(label, value)`` pairs describing one memory."""
    who = "by you" if memory.origin == "user" else "by Velune"
    lines = [
        ("Kind", memory.kind),
        ("Scope", "every project" if memory.scope == "user" else "this project"),
        ("Saved", f"{format_age(now - memory.created_at)}, {who}"),
    ]
    if memory.pinned:
        lines.append(("Sent", "every turn (pinned)"))
    elif memory.last_used_at:
        times = "once" if memory.use_count == 1 else f"{memory.use_count} times"
        lines.append(("Recalled", f"{times}, last {format_age(now - memory.last_used_at)}"))
    else:
        lines.append(("Recalled", "not yet"))
    if memory.unused:
        lines.append(("Review", "unused for over 90 days"))
    return lines


class MemoryDisplayView:
    """Renders to one console. All text comes from the user or a model, so none is markup."""

    def __init__(self, console: Console) -> None:
        self.console = console

    def _table(self) -> Table:
        return Table(box=None, show_header=False, pad_edge=False, padding=design.PADDING_DEFAULT)

    def render_memories(self, memories: list[Memory]) -> None:
        """Every memory under its heading."""
        if not memories:
            self.console.print(
                Text(
                    "Nothing saved yet. Try: /memory add Run the tests with make test",
                    style=design.MUTED,
                )
            )
            return
        for name, items in grouped(memories):
            self.console.print(ui.header(name))
            table = self._table()
            table.add_column(style=design.MUTED, no_wrap=True)
            table.add_column(overflow="fold", style=design.WHITE)
            table.add_column(style=design.MUTED, no_wrap=True)
            for memory in items:
                mark = f"{PIN} " if memory.pinned else ""
                table.add_row(
                    memory.id,
                    Text(mark + one_line(memory.text)),
                    f"{memory.kind} · unused" if memory.unused else memory.kind,
                )
            self.console.print(table)

    def render_memory(self, memory: Memory, now: float) -> None:
        """One memory in full."""
        self.console.print(ui.header(memory.id))
        self.console.print(Text(memory.text, style=design.WHITE))
        table = self._table()
        table.add_column(style=design.MUTED, no_wrap=True)
        table.add_column(style=design.WHITE)
        for label, value in detail_lines(memory, now):
            table.add_row(label, value)
        self.console.print(table)

    def render_turns(self, turns: list[tuple[str, str, str, str]]) -> None:
        """Past turns as ``(when or id, session, role, text)``."""
        self.console.print(ui.header("Past sessions"))
        table = self._table()
        table.add_column(style=design.MUTED, no_wrap=True)
        table.add_column(style=design.MUTED, no_wrap=True)
        table.add_column(overflow="fold", style=design.WHITE)
        for when, session, role, text in turns:
            table.add_row(Text(when), Text(session), Text(f"{role}: {one_line(text, 160)}"))
        self.console.print(table)

    def render_status(self, health: Any, *, auto_save: bool, left_out: list[Memory]) -> None:
        """Each store's state and, when it is off, the reason."""
        table = self._table()
        table.add_column(style=design.WHITE, no_wrap=True)
        table.add_column(no_wrap=True)
        table.add_column(style=design.MUTED, overflow="fold")

        def row(name: str, count: int, detail: str, off: str = "") -> None:
            if off:
                state = Text(f"{design.ICON_WARNING} off", style=design.WARN)
            elif count:
                state = Text(f"{design.ICON_SUCCESS} ready", style=design.OK)
            else:
                state = Text(f"{design.ICON_INFO} empty", style=design.MUTED)
            table.add_row(name, state, Text(off or detail))

        row("Project memories", health.project_memories, f"{health.project_memories} saved")
        row(
            "User memories",
            health.user_memories,
            f"{health.user_memories} saved",
            health.user_off_reason,
        )
        history = f"{health.episodic_turns} turns in {health.episodic_sessions} sessions"
        if health.turns_pending:
            history += f"; {health.turns_pending} older ones still being checked for secrets"
        row("Past sessions", health.episodic_turns, history)
        meaning = f"{health.semantic_indexed_count} indexed, {health.lancedb_size_mb:.1f} MB"
        if health.embedding_queue_depth:
            meaning += f"; {health.embedding_queue_depth} waiting"
        reason = health.semantic_off_reason
        row(
            "Search by meaning",
            health.semantic_indexed_count,
            meaning,
            f"{reason}. Word search still works." if reason else "",
        )
        table.add_row(
            "Automatic saving",
            Text("on", style=design.OK) if auto_save else Text("off", style=design.MUTED),
            Text(
                f"{health.auto_saved} of {MODEL_LIMIT} used here; change with /memory auto on|off"
            ),
        )
        self.console.print(ui.header("Memory"))
        self.console.print(table)
        if left_out:
            ids = ", ".join(m.id for m in left_out)
            self.console.print(
                Text(
                    f"Pinned but not sent, over the {PINNED_TOKENS}-token limit: {ids}",
                    style=design.WARN,
                )
            )
        self.console.print(
            Text(
                "Stored only on this computer. Saved memories go to whichever model you use; "
                "turns from a local model are never recalled for a cloud model.",
                style=design.MUTED,
            )
        )
