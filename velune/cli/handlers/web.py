"""``/websearch``: turn the model's web search on or off, and pick a backend."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rich.markup import escape

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.web")

_USAGE = r"/websearch \[on|off|status|duckduckgo|mdn|brave|searxng]"


def _config(repl: VeluneREPL):
    try:
        return repl.container.get("runtime.config")
    except Exception:
        return getattr(getattr(repl, "runtime", None), "config", None)


def current_backend(repl: VeluneREPL) -> str:
    web = getattr(_config(repl), "web", None)
    return str(getattr(web, "search", "off") or "off").lower()


def apply_to_registry(repl: VeluneREPL) -> bool:
    """Register or remove ``web_search`` to match the config. True when it is offered."""
    from velune.tools.web.search import build_web_search

    try:
        registry = repl.container.get("runtime.tool_registry")
    except Exception:
        registry = None
    if registry is None:
        return False  # registry still warming: it reads the config when it is built
    tool = build_web_search(_config(repl))
    if tool is None:
        if registry.has("web_search"):
            registry.unregister("web_search")
        return False
    registry.register(tool, replace=True)
    return True


async def cmd_websearch(repl: VeluneREPL, args: str) -> None:
    from velune.cli.handlers.settings import _update_runtime_config, save_setting_to_toml
    from velune.tools.web.search import BACKENDS

    sub = args.strip().lower()
    backend = current_backend(repl)
    if sub in ("", "status"):
        state = "off" if backend not in BACKENDS else backend
        repl.console.print(f"[cyan]Web search:[/cyan] [bold]{state}[/bold]")
        repl.console.print(
            "[dim]Off by default: nothing leaves your machine until you turn it on. "
            f"Usage: {_USAGE}[/dim]"
        )
        return
    if sub in ("on", "enable"):
        new = backend if backend in BACKENDS else "duckduckgo"
    elif sub in ("off", "disable"):
        new = "off"
    elif sub in BACKENDS:
        new = sub
    else:
        repl.console.print(f"[red]Unknown option: {escape(sub)!r}[/red]  [dim]{_USAGE}[/dim]")
        return

    _update_runtime_config(repl, "web", "search", new)
    try:
        save_setting_to_toml(repl, "web", "search", new)
    except Exception as exc:
        _log.debug("Could not save web.search: %s", exc)
    offered = apply_to_registry(repl)

    if new == "off":
        repl.console.print(
            "[cyan]Web search off.[/cyan] [dim]The model can no longer search.[/dim]"
        )
        return
    repl.console.print(
        f"[cyan]Web search on ({new}).[/cyan] [dim]In MANUAL mode Velune asks before each "
        "query leaves your machine.[/dim]"
    )
    if new == "brave":
        import os

        if not os.environ.get("BRAVE_API_KEY"):
            repl.console.print("[yellow]Set BRAVE_API_KEY in your environment first.[/yellow]")
    if new == "searxng":
        web = getattr(_config(repl), "web", None)
        if not getattr(web, "searxng_url", ""):
            repl.console.print(
                '[yellow]Set [web] searxng_url in velune.toml, e.g. "http://localhost:8888".[/yellow]'
            )
    if not offered:
        repl.console.print("[dim]It becomes available once tools finish loading.[/dim]")
