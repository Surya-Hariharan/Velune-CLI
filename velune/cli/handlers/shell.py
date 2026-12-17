"""``!command`` passthrough and ``/vim``.

``!pytest -q`` runs the command in the workspace through the same
``execute_command`` tool the model uses, so the permission layer still applies:
typing it is the approval for ordinary commands, high-risk ones still ask, and
blocked ones are refused. The output is shown and kept in the conversation so
the next prompt can refer to it ("why did that test fail?").
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.markup import escape

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.shell")

_MAX_SHOWN_CHARS = 12_000
_MAX_CONTEXT_CHARS = 6_000
_SHELL_SYNTAX = re.compile(r"(\|\||&&|[|<>;]|^\s*(cd|set|export)\b)")


def is_bang_input(text: str) -> bool:
    return text.startswith("!")


def _tail(text: str, limit: int) -> str:
    text = text.rstrip()
    if len(text) <= limit:
        return text
    return f"[... {len(text) - limit:,} characters omitted ...]\n" + text[-limit:]


def _command_tool(repl: VeluneREPL) -> Any:
    try:
        registry = repl.container.get("runtime.tool_registry")
        tool = registry.get("execute_command") if registry is not None else None
        if tool is not None:
            return tool
    except Exception:
        pass
    # Registry still warming: a plain instance (no shared sandbox) is equivalent here.
    from velune.tools.terminal.execute import ExecuteCommand

    try:
        workspace = str(repl.container.get("runtime.workspace") or Path.cwd())
    except Exception:
        workspace = str(Path.cwd())
    return ExecuteCommand(workspace_path=workspace)


async def run_bang(repl: VeluneREPL, text: str) -> None:
    command = text[1:].strip()
    if not command:
        repl.console.print(
            "[dim]Usage: [bold]!<command>[/bold] — runs it in the workspace, e.g. "
            "[bold]!git status[/bold] or [bold]!pytest -q[/bold]. The output is shared with "
            "the model on your next message.[/dim]"
        )
        return
    if "\n" in command:
        repl.console.print("[yellow]! runs one command per line; send them one at a time.[/yellow]")
        return
    if _SHELL_SYNTAX.search(command):
        repl.console.print(
            "[dim]Note: commands run without a shell, so pipes, redirects, && and builtins "
            "like cd are not interpreted.[/dim]"
        )

    from velune.cli.handlers.tool_chat import run_user_command_tool

    tool = _command_tool(repl)
    repl.console.print(f"[cyan]$[/cyan] [bold]{escape(command)}[/bold]")
    try:
        interrupts = getattr(repl, "_interrupts", None)
        if interrupts is not None and hasattr(interrupts, "foreground"):
            async with interrupts.foreground():
                result = await run_user_command_tool(repl, tool, command=command)
        else:
            result = await run_user_command_tool(repl, tool, command=command)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # denied, blocked, not found, timed out
        repl.console.print(f"[red]Not run:[/red] {escape(str(exc))}")
        return

    if not isinstance(result, dict):
        repl.console.print(escape(str(result)))
        return
    exit_code = result.get("exit_code")
    stdout = str(result.get("stdout") or "")
    stderr = str(result.get("stderr") or "")
    combined = "\n".join(part for part in (stdout.rstrip(), stderr.rstrip()) if part)
    if combined:
        repl.console.print(escape(_tail(combined, _MAX_SHOWN_CHARS)), highlight=False)
    style = "green" if exit_code == 0 else "red"
    repl.console.print(f"[{style}]exit {exit_code}[/{style}]")

    repl._conversation.append(
        {
            "role": "tool",
            "content": (
                f"The user ran `{command}` in the terminal (exit code {exit_code}). Output:\n"
                f"{_tail(combined, _MAX_CONTEXT_CHARS) or '(no output)'}"
            ),
        }
    )
    try:
        repl._autosave()
    except Exception as exc:
        _log.debug("autosave after ! failed: %s", exc)


def apply_vim_mode(repl: VeluneREPL, enabled: bool) -> None:
    """Switch the live input between vi and emacs bindings. Never raises."""
    from prompt_toolkit.enums import EditingMode

    ui = getattr(repl, "_fullscreen_ui", None)
    try:
        if ui is not None and hasattr(ui, "set_vim_mode"):
            ui.set_vim_mode(enabled)
        session = getattr(repl, "_plain_session", None)
        if session is not None:
            session.app.editing_mode = EditingMode.VI if enabled else EditingMode.EMACS
    except Exception as exc:
        _log.debug("Could not switch editing mode: %s", exc)


def vim_enabled(repl: VeluneREPL) -> bool:
    try:
        config = repl.container.get("runtime.config")
    except Exception:
        config = getattr(getattr(repl, "runtime", None), "config", None)
    return bool(getattr(getattr(config, "display", None), "vim_mode", False))


async def cmd_vim(repl: VeluneREPL, args: str) -> None:
    from velune.cli.handlers.settings import _update_runtime_config, save_setting_to_toml

    sub = args.strip().lower()
    current = vim_enabled(repl)
    if sub in ("status",):
        repl.console.print(f"[cyan]Vim mode:[/cyan] [bold]{'on' if current else 'off'}[/bold]")
        return
    if sub in ("", "toggle"):
        new = not current
    elif sub in ("on", "true", "1", "enable"):
        new = True
    elif sub in ("off", "false", "0", "disable"):
        new = False
    else:
        repl.console.print(f"[red]Unknown value: {sub!r}[/red]  [dim]Use /vim [on|off][/dim]")
        return
    apply_vim_mode(repl, new)
    try:
        save_setting_to_toml(repl, "display", "vim_mode", new)
    except Exception as exc:
        _log.debug("Could not save vim_mode: %s", exc)
    _update_runtime_config(repl, "display", "vim_mode", new)
    hint = " Esc for normal mode, i to insert." if new else ""
    repl.console.print(
        f"[cyan]Vim mode {'on' if new else 'off'}.[/cyan][dim]{hint} Saved for future sessions.[/dim]"
    )
