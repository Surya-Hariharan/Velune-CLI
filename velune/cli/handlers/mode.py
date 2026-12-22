"""``/mode``: show or switch the session mode (fast | max | normal) and Manual/Plan/Auto."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from velune.models.identity import shown_name

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.mode")


async def _set_session_mode(repl: VeluneREPL, mode_enum, label: str, color: str) -> None:
    """Switch to *mode_enum* and pick a model that suits it."""
    from velune.cli.handlers.model import activate_model
    from velune.cli.model_selector import ModeAwareModelSelector

    config = repl._mode_manager.set_mode(mode_enum)
    model_registry = repl.container.get_optional("runtime.model_registry")
    provider_registry = repl.container.get_optional("runtime.provider_registry")
    if model_registry is not None and provider_registry is not None:
        selector = ModeAwareModelSelector(
            model_registry, provider_registry, runtime_profile=repl._runtime_profile
        )
        auto_model = selector.select_for_mode(config, repl.active_model)
        if auto_model is not None and auto_model is not repl.active_model:
            # The same path as /model use: saved for next launch and added to recents.
            await activate_model(repl, auto_model)

    repl.console.print(
        f"[{color}]{label}[/{color}] — {config.description}\n"
        f"[dim]Model: {shown_name(repl.active_model) if repl.active_model else 'none'} · "
        f"Context: {_context_label(repl)} · "
        f"Retrieval depth: {config.retrieval_depth}[/dim]"
    )


def _context_label(repl: VeluneREPL) -> str:
    """How much of the active model's window a turn in this mode uses."""
    from velune.context.budget import ContextBudget

    model = repl.active_model
    if model is None:
        return "no model selected"
    window = int(model.context_length or 0)
    budget = ContextBudget.for_chat(repl._mode_manager.current, window, local=bool(model.is_local))
    return f"up to {budget.total_tokens:,} of the model's {window:,} tokens"


async def _fast(repl: VeluneREPL) -> None:
    from velune.cli.modes import SessionMode

    await _set_session_mode(repl, SessionMode.OPTIMUS, "OPTIMUS MODE", "yellow")


async def _max(repl: VeluneREPL) -> None:
    from velune.cli.modes import SessionMode

    await _set_session_mode(repl, SessionMode.GODLY, "GODLY MODE", "magenta")


async def _normal(repl: VeluneREPL) -> None:
    from velune.cli.modes import SessionMode

    config = repl._mode_manager.set_mode(SessionMode.NORMAL)
    repl.console.print(f"[cyan]NORMAL MODE[/cyan] — {config.description}")


async def cmd_mode(repl: VeluneREPL, args: str) -> None:
    """``/mode <name>`` switches a mode of either kind; bare ``/mode`` shows both."""
    from velune.cli.execution_modes import MODE_HINTS, set_execution_mode
    from velune.permissions import ExecutionMode

    sub = args.strip().lower()
    if sub in {mode.value for mode in ExecutionMode}:
        return set_execution_mode(repl, ExecutionMode(sub))
    if sub in ("fast", "optimus", "speed"):
        return await _fast(repl)
    if sub in ("max", "godly", "full"):
        return await _max(repl)
    if sub in ("normal", "balanced"):
        return await _normal(repl)
    if sub not in ("", "status", "show"):
        repl.console.print(
            f"[yellow]Unknown /mode subcommand: {sub}[/yellow]  "
            "[dim]manual | plan | auto | fast | max | normal | status[/dim]"
        )
        return

    from rich.table import Table

    config = repl._mode_manager.config
    table = Table(border_style="dim", padding=(0, 1), show_header=False)
    table.add_column("Setting", style="dim", width=22)
    table.add_column("Value", style="white")
    execution = repl._execution_mode
    table.add_row(
        "Permission mode", f"[bold]{execution.label}[/bold] [dim]— {MODE_HINTS[execution]}[/dim]"
    )
    speed = {"optimus": "FAST", "godly": "MAX"}.get(config.mode.value, "NORMAL")
    table.add_row("Speed mode", f"[bold]{speed}[/bold]")
    if repl._runtime_profile:
        table.add_row(
            "Runtime profile",
            f"{repl._runtime_profile.label} [dim]— {repl._runtime_profile.description}[/dim]",
        )
    table.add_row("Description", config.description)
    table.add_row("Context per request", _context_label(repl))
    table.add_row("Compression", "on" if config.context_compression else "off")
    table.add_row("Retrieval depth", str(config.retrieval_depth))
    table.add_row("Current model", shown_name(repl.active_model) if repl.active_model else "none")
    repl.console.print(table)
