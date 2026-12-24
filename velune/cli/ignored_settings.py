"""Tell the user which project settings were ignored because the folder is not trusted."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.markup import escape

from velune.kernel.config import ConfigLoader, IgnoredSettings

#: Read by their own loaders right after the trust question, so they need no restart.
_LOADED_AT_ONCE = {"hooks", "mcp.servers"}

# The command never includes the folder: its name could hold shell syntax, and people paste it.
_HOW_TO_TRUST = "If you trust the folder, run [bold]velune trust add[/bold] in it"


def ignored_in(config: Any) -> tuple[IgnoredSettings, ...]:
    items = getattr(config, "ignored_settings", ())
    return items if isinstance(items, tuple) else ()


def notice(config: Any) -> list[str]:
    """Rich markup for each file whose settings were ignored."""
    from velune.core import trust

    lines = []
    for item in ignored_in(config):
        file = escape(str(item.file))
        if trust.is_trusted(item.file.absolute().parent):  # trusted since the settings were read
            waiting = [name for name in item.settings if name not in _LOADED_AT_ONCE]
            if waiting:
                names = ", ".join(waiting)
                lines.append(
                    f"[yellow]Restart Velune to apply {names}[/yellow] [dim]({file})[/dim]"
                )
            continue
        lines.append(
            f"[yellow]Ignored {', '.join(item.settings)}[/yellow] "
            f"[dim]({file}): its folder is not trusted. {_HOW_TO_TRUST}, then restart Velune.[/dim]"
        )
    return lines


def saved_but_ignored(path: Path, name: str, *, chosen: bool = False) -> str | None:
    """A note when *name*, just saved to *path*, will be ignored when Velune starts."""
    for item in ignored_in(ConfigLoader(path, chosen=chosen).load()):
        if item.file == path and any(f"{name}.".startswith(f"{s}.") for s in item.settings):
            return (
                f"[yellow]Saved, but Velune will ignore {escape(name)} at startup because this "
                f"folder is not trusted.[/yellow] [dim]{_HOW_TO_TRUST}.[/dim]"
            )
    return None
