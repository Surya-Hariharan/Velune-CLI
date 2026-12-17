"""Memory and context slash command handlers: /memory /context."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.memory")


async def cmd_memory(repl: VeluneREPL, args: str) -> None:
    from velune.cli.display.memory_view import MemoryDisplayView

    sub = args.strip().lower()
    working = repl.container.get("runtime.working_memory")

    if sub == "clear":
        from velune.cli.handlers.confirm import confirm_destructive

        if not await confirm_destructive(repl, "Clear working memory? This cannot be undone."):
            repl.console.print("[dim]Cancelled.[/dim]")
            return
        working.clear()
        repl.console.print("[green]Working memory cleared.[/green]")
        return

    # MemoryLifecycleManager.health() — the same call `velune memory stats`
    # and `velune doctor` use, so all three surfaces report the same numbers
    # instead of each hand-rolling its own (previously disagreeing) view.
    # This used to hardcode "Qdrant local" for the semantic tier and "—" for
    # tiers 3-5 regardless of what was actually indexed.
    try:
        manager = repl.container.get("runtime.memory_lifecycle")
    except Exception:
        manager = None

    if manager is not None:
        try:
            health = await manager.health()
            MemoryDisplayView(repl.console).render_memory_health(health)
        except Exception as exc:
            repl.console.print(f"[yellow]Could not read memory health: {exc}[/yellow]")
    else:
        repl.console.print("[yellow]Memory lifecycle manager is not available.[/yellow]")

    recent = working.get_recent_turns(3)
    if recent:
        repl.console.print("\n[dim]Recent working memory turns:[/dim]")
        for t in recent:
            preview = t.content[:80].replace("\n", " ")
            repl.console.print(f"  [dim]{t.role}:[/dim] {preview}…")
    repl.console.print("[dim]→ /context to see token usage[/dim]")


async def cmd_todos(repl: VeluneREPL, args: str) -> None:
    """Show the model's current task checklist."""
    from rich.markup import escape

    from velune.cli.handlers.tool_chat import todo_tool
    from velune.tools.todo import MARKS, progress

    tool = todo_tool(repl)
    items = list(getattr(tool, "items", []) or [])
    if not items:
        repl.console.print(
            "[dim]No checklist yet. The model keeps one for multi-step tasks "
            "(it needs a model with tool support).[/dim]"
        )
        return
    repl.console.print(f"[cyan]Todos:[/cyan] [dim]{escape(progress(items))}[/dim]")
    for item in items:
        style = "bold" if item.status == "in_progress" else "dim"
        repl.console.print(f"  [{style}]{MARKS[item.status]} {escape(item.content)}[/{style}]")


async def cmd_context(repl: VeluneREPL, args: str) -> None:
    from pathlib import Path

    from velune.context.instructions import load_project_instructions
    from velune.context.token_counter import estimate_tokens

    try:
        workspace = Path(repl.container.get("runtime.workspace") or ".")
    except Exception:
        workspace = Path.cwd()
    instructions = load_project_instructions(workspace)
    if instructions:
        names = ", ".join(
            p.name if p.parent == workspace.resolve() else str(p) for p in instructions.sources
        )
        repl.console.print(
            f"[cyan]Instructions:[/cyan] {names} "
            f"[dim](~{estimate_tokens(instructions.text):,} tokens, sent every turn)[/dim]"
        )
    else:
        repl.console.print(
            "[dim]Instructions: none — run [bold]/init[/bold] to create VELUNE.md.[/dim]"
        )

    if not repl._conversation:
        repl.console.print("[dim]No conversation context yet.[/dim]")
        return

    used = estimate_tokens(" ".join(m["content"] for m in repl._conversation))
    limit = repl.active_model.context_length if repl.active_model else 8192
    pct = (used / limit) * 100 if limit > 0 else 0.0
    turns = len(repl._conversation)
    repl.console.print(
        f"[cyan]Context:[/cyan] {used:,} / {limit:,} tokens "
        f"[dim]({pct:.1f}% used · {turns} turns)[/dim]"
    )
    if pct > 85:
        repl.console.print(
            "[yellow]Context window nearly full. Type /compact to summarize older messages, "
            "or /new to start fresh.[/yellow]"
        )
