"""``/rig``: this computer's hardware, system and runtime."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.display.rig_view import Runtime
    from velune.cli.repl import VeluneREPL
    from velune.hardware.rig import Rig

_log = logging.getLogger("velune.cli.handlers.rig")

#: Optional extra -> a module only that extra installs.
EXTRAS = {
    "rag": "lancedb",
    "parsing": "tree_sitter",
    "nvml": "pynvml",
    "gguf": "gguf",
    "docker": "docker",
    "postgres": "psycopg",
    "mysql": "pymysql",
}
TOOLS = ("git", "ollama", "docker")


def _places(workspace: Path) -> list[tuple[str, Path]]:
    """The folders whose free space matters to Velune."""
    from velune.core.paths import app_data_root

    places = [("this project", workspace), ("Velune data", app_data_root())]
    try:
        from velune.providers.ollama_locations import OllamaLocationRegistry

        roots = OllamaLocationRegistry().resolve_roots()
        places += [("Ollama models", root.path) for root in roots if root.exists]
    except Exception as exc:
        _log.debug("Ollama model folders unknown: %s", exc)
    return places


def _runtime(places: list[tuple[str, Path]], mounts: list[str]) -> Runtime:
    import importlib.util
    import platform
    import shutil

    import psutil

    from velune import __version__
    from velune.cli.display.rig_view import Runtime
    from velune.hardware.rig import mount_of

    uses: dict[str, list[str]] = {}
    for label, path in places:
        mount = mount_of(path, mounts)
        if mount and label not in uses.setdefault(mount, []):
            uses[mount].append(label)
    installed = {
        extra: importlib.util.find_spec(module) is not None for extra, module in EXTRAS.items()
    }
    found = {tool: shutil.which(tool) is not None for tool in TOOLS}
    try:
        rss = psutil.Process().memory_info().rss
    except (psutil.Error, OSError):
        rss = None
    try:
        from velune.hardware.detector import HardwareDetector

        size = HardwareDetector().detect().recommended_model_size
    except Exception as exc:
        _log.debug("Local model size unknown: %s", exc)
        size = None
    return Runtime(
        velune=__version__,
        python=f"{platform.python_version()} ({platform.python_implementation()})",
        extras=[extra for extra, here in installed.items() if here],
        missing_extras=[extra for extra, here in installed.items() if not here],
        tools=[tool for tool, here in found.items() if here],
        missing_tools=[tool for tool, here in found.items() if not here],
        rss=rss,
        local_model_size=size,
        uses=uses,
    )


def measure(workspace: Path) -> tuple[Rig, Runtime]:
    """Everything ``/rig`` shows. Blocking."""
    from velune.hardware.rig import read_rig

    places = _places(workspace)
    rig = read_rig([path for _, path in places])
    return rig, _runtime(places, [disk.mount for disk in rig.disks])


async def cmd_rig(repl: VeluneREPL, args: str) -> None:
    """Show the CPU, GPUs, memory, disks, system and runtime Velune is using."""
    from velune.cli.display.rig_view import build_rig

    workspace = Path(repl.container.get("runtime.workspace") or ".")
    # Probes wait on drivers and system tools: keep them off the event loop so the
    # full-screen UI stays alive.
    with repl.console.status("[dim]Reading hardware…[/dim]"):
        rig, runtime = await asyncio.to_thread(measure, workspace)
    repl.console.print(build_rig(rig, runtime))
    repl.console.print()
