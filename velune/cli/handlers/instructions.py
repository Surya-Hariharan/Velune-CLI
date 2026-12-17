"""``/init`` and the ``# note`` quick-add: manage the project's VELUNE.md."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from rich.markup import escape

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.instructions")


def _workspace(repl: VeluneREPL) -> Path:
    try:
        return Path(repl.container.get("runtime.workspace") or ".").resolve()
    except Exception:
        return Path.cwd()


def is_note_input(text: str) -> bool:
    """True for a single-line ``# something`` prompt (a note for VELUNE.md).

    Multi-line input (a pasted Markdown document) and ``#`` with no space
    (``#123``, ``#include``) are ordinary prompts.
    """
    return "\n" not in text and text.startswith("# ") and bool(text[2:].strip())


async def cmd_init(repl: VeluneREPL, args: str) -> None:
    from velune.context.instructions import PRIMARY_FILE, draft_instructions

    force = "--force" in args.split()
    workspace = _workspace(repl)
    target = workspace / PRIMARY_FILE
    if target.exists() and not force:
        repl.console.print(
            f"[yellow]{PRIMARY_FILE} already exists[/yellow] [dim]({escape(str(target))})[/dim]\n"
            "[dim]Edit it directly, add a note with [bold]# <note>[/bold], or run "
            "[bold]/init --force[/bold] to replace it with a fresh draft.[/dim]"
        )
        return
    try:
        content = draft_instructions(workspace)
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        repl.console.print(f"[red]Could not write {PRIMARY_FILE}:[/red] {escape(str(exc))}")
        return
    others = [n for n in ("AGENTS.md", "CLAUDE.md") if (workspace / n).exists()]
    repl.console.print(
        f"[green]{'Replaced' if force else 'Created'} {PRIMARY_FILE}[/green] "
        f"[dim]({escape(str(target))})[/dim]"
    )
    repl.console.print(
        "[dim]Velune reads it at the start of every turn. Review it, add your project's "
        "rules, and use [bold]# <note>[/bold] to append quick notes.[/dim]"
    )
    if others:
        repl.console.print(f"[dim]Also read every turn: {', '.join(others)}[/dim]")


async def add_note(repl: VeluneREPL, text: str) -> None:
    from velune.context.instructions import append_note

    note = text[2:].strip()
    try:
        path = append_note(_workspace(repl), note)
    except (OSError, ValueError) as exc:
        repl.console.print(f"[red]Could not save the note:[/red] {escape(str(exc))}")
        return
    repl.console.print(
        f"[green]Noted[/green] [dim]in {escape(path.name)} — used from the next turn on.[/dim]"
    )
