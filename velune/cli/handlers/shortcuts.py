"""Entry points for grouped commands and session shortcuts."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL


async def permissions(repl: VeluneREPL, args: str) -> None:
    choice = args.strip().lower()
    if choice == "sandbox":
        await repl._cmd_sandbox("")
    elif choice in {"", "status", "manual", "auto", "plan"}:
        await repl._cmd_mode(choice)
    else:
        repl.console.print("Usage: /permissions [manual|plan|auto|sandbox|status]", markup=False)


async def effort(repl: VeluneREPL, args: str) -> None:
    choice = args.strip().lower()
    if choice in {"", "status", "fast", "normal", "max"}:
        await repl._cmd_mode(choice)
    else:
        repl.console.print("Usage: /effort [fast|normal|max|status]", markup=False)


async def resume(repl: VeluneREPL, args: str) -> None:
    await repl._cmd_session(f"resume {args.strip()}" if args.strip() else "")


async def rename(repl: VeluneREPL, args: str) -> None:
    from velune.cli.handlers.session_mgmt import _save_current

    if not args.strip():
        repl.console.print("Usage: /rename <new title>")
        return
    workspace = str(repl.container.get("runtime.workspace") or "")
    model_id = repl.active_model.model_id if repl.active_model else "unknown"
    _save_current(repl, workspace, model_id, title=args.strip())
    repl.console.print(f"Renamed conversation to {args.strip()}", markup=False)


async def export(repl: VeluneREPL, args: str) -> None:
    await repl._cmd_session(f"export {args}".strip())


async def copy(repl: VeluneREPL, args: str) -> None:
    from velune.cli.clipboard import copy_to_clipboard, extract_last_code_block

    if args.strip() not in {"", "code"}:
        repl.console.print("Usage: /copy [code]", markup=False)
        return
    text = next(
        (
            m.get("content")
            for m in reversed(repl._conversation)
            if m.get("role") == "assistant" and isinstance(m.get("content"), str)
        ),
        "",
    )
    if args.strip():
        text = extract_last_code_block(text)
    if not text:
        repl.console.print("Nothing to copy.")
        return
    ui = repl._fullscreen_ui
    if ui is not None:
        app = ui._app
    else:
        app = getattr(repl._plain_session, "app", None)
    if copy_to_clipboard(app, text):
        repl.console.print("Sent to the terminal clipboard (OSC 52).")
    else:
        repl.console.print("Clipboard unavailable in this terminal.")


async def agents(repl: VeluneREPL, args: str) -> None:
    from rich.table import Table
    from rich.text import Text

    from velune.cli.handlers.skills import _flow_text, load_library

    if args.strip():
        await repl._cmd_skills(f"view {args.strip()}")
        return
    table = Table("Skill", "Agent roles in execution order", "Agent limit")
    for skill in load_library(repl).skills.values():
        table.add_row(Text(skill.slug), Text(_flow_text(skill.flow)), str(skill.max_agents))
    repl.console.print(table)
    repl.console.print(
        "Inspect a team with /agents <skill> or run it with /skills use <skill> <task>."
    )
