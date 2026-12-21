"""How ``/rig`` looks. The measurements come from :mod:`velune.hardware.rig`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rich.console import Group
from rich.text import Text

from velune.cli import design, ui
from velune.cli.display.spec import Row, bar, note, section
from velune.cli.display.stats_view import count, duration
from velune.hardware.rig import Cpu, Disk, Gpu, Memory, Rig, System
from velune.observability.format import human_bytes

NOT_DETECTED = "not detected"


@dataclass(frozen=True)
class Runtime:
    """The software side: what Velune runs on and which of its options are there."""

    velune: str
    python: str
    extras: list[str] = field(default_factory=list)
    missing_extras: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    missing_tools: list[str] = field(default_factory=list)
    #: Velune's own memory use in bytes.
    rss: int | None = None
    #: What size of local model this machine suits, e.g. "7B"; "none" when it suits none.
    local_model_size: str | None = None
    #: mount -> what Velune keeps there ("project", "Velune data", ...).
    uses: dict[str, list[str]] = field(default_factory=dict)


def _ghz(mhz: float) -> str:
    return f"{mhz / 1000:.2f} GHz"


def _join(*parts: Any) -> str:
    return " · ".join(str(part) for part in parts if part)


def _with_bar(percent: float, text: str) -> Text:
    return bar(percent).append(f"  {text}")


def _cpu_rows(cpu: Cpu | None) -> list[Row]:
    if cpu is None:
        return [("Processor", NOT_DETECTED)]
    rows: list[Row] = [("Model", cpu.model or NOT_DETECTED)]
    cores = _join(
        cpu.cores and count(cpu.cores, "core"),
        cpu.threads and count(cpu.threads, "thread"),
        cpu.arch,
    )
    if cores:
        rows.append(("Cores", cores))
    clock = []
    if cpu.max_mhz:
        clock.append(f"{_ghz(cpu.max_mhz)} {'base' if cpu.max_is_base else 'max'}")
    # Windows mostly repeats the base clock as the current one: say it once.
    if cpu.current_mhz and cpu.current_mhz != cpu.max_mhz:
        clock.append(f"{_ghz(cpu.current_mhz)} now")
    if clock:
        rows.append(("Clock", _join(*clock)))
    if cpu.percent is not None:
        rows.append(("Load", bar(cpu.percent)))
    return rows


def _gpu_rows(gpu: Gpu) -> list[Row]:
    rows: list[Row] = [("Model", gpu.name)]
    if gpu.vram_total and gpu.vram_used is not None:
        free = human_bytes(max(0, gpu.vram_total - gpu.vram_used))
        rows.append(
            (
                "VRAM",
                _with_bar(
                    gpu.vram_used / gpu.vram_total * 100,
                    f"{free} free of {human_bytes(gpu.vram_total)}",
                ),
            )
        )
    elif gpu.vram_total:
        rows.append(("VRAM", human_bytes(gpu.vram_total)))
    elif gpu.shared_memory:
        rows.append(("VRAM", "none of its own; shares the computer's RAM"))
    else:
        rows.append(("VRAM", NOT_DETECTED))
    if gpu.percent is not None:
        heat = f"  {gpu.temperature_c:.0f} °C" if gpu.temperature_c is not None else ""
        rows.append(("Load", bar(gpu.percent).append(heat)))
    driver = _join(gpu.driver and f"driver {gpu.driver}", gpu.compute)
    if driver:
        rows.append(("Software", driver))
    return rows


def _memory_rows(memory: Memory | None) -> list[Row]:
    if memory is None:
        return [("RAM", NOT_DETECTED)]
    rows: list[Row] = [
        (
            "RAM",
            _with_bar(
                memory.percent,
                f"{human_bytes(memory.used)} used, {human_bytes(memory.available)} available "
                f"of {human_bytes(memory.total)}",
            ),
        )
    ]
    if memory.swap_total:
        used, total = human_bytes(memory.swap_used), human_bytes(memory.swap_total)
        rows.append(("Swap", f"{used} used of {total}"))
    return rows


def _disk_rows(disk: Disk, uses: list[str]) -> list[Row]:
    first = _with_bar(disk.percent, f"{human_bytes(disk.free)} free of {human_bytes(disk.total)}")
    rows: list[Row] = [(disk.mount, first)]
    detail = _join(disk.model, disk.kind, disk.filesystem)
    if uses:
        detail = _join(detail, "holds " + ", ".join(uses))
    if detail:
        rows.append(("", Text(detail, style=design.MUTED)))
    return rows


def _system_rows(system: System | None) -> list[Row]:
    if system is None:
        return [("System", NOT_DETECTED)]
    rows: list[Row] = [
        ("OS", _join(system.name, system.environment)),
        ("Kernel", _join(system.kernel, system.arch)),
    ]
    if system.uptime_s is not None and system.uptime_s > 0:
        rows.append(("Up for", duration(system.uptime_s)))
    return rows


def _found(have: list[str], missing: list[str]) -> Text:
    text = Text(", ".join(have) or "none")
    if missing:
        text.append(f"  not installed: {', '.join(missing)}", style=design.MUTED)
    return text


def _runtime_rows(runtime: Runtime, node: str | None) -> list[Row]:
    rows: list[Row] = [
        ("Velune", _join(runtime.velune, runtime.rss and f"using {human_bytes(runtime.rss)} RAM")),
        ("Python", runtime.python),
        ("Node", node or "not installed; some MCP servers need it"),
        ("Extras", _found(runtime.extras, runtime.missing_extras)),
        ("Tools", _found(runtime.tools, runtime.missing_tools)),
    ]
    if runtime.local_model_size == "none":
        rows.append(("Local models", "not enough memory; use a cloud model"))
    elif runtime.local_model_size:
        rows.append(("Local models", f"suited to about {runtime.local_model_size} parameters"))
    return rows


def build_rig(rig: Rig, runtime: Runtime) -> Group:
    """The whole report. A part that could not be measured says so."""
    parts: list[Any] = [ui.header("Rig", "hardware and system"), Text()]
    parts += section("CPU", _cpu_rows(rig.cpu))
    for index, gpu in enumerate(rig.gpus, 1):
        title = f"GPU {index}" if len(rig.gpus) > 1 else "GPU"
        parts += section(title, _gpu_rows(gpu))
    if not rig.gpus:
        parts += section("GPU", [("Model", f"{NOT_DETECTED}; models run on the CPU")])
    parts += section("Memory", _memory_rows(rig.memory))
    storage = [
        row for disk in rig.disks for row in _disk_rows(disk, runtime.uses.get(disk.mount, []))
    ]
    parts += section("Storage", storage or [("Disks", NOT_DETECTED)])
    parts += section("System", _system_rows(rig.system))
    parts += section("Runtime", _runtime_rows(runtime, rig.node))
    parts.append(note("Measured just now, on this computer only. For problems: /doctor"))
    return Group(*parts)
