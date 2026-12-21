"""What this computer is made of, for ``/rig``.

Each ``read_*`` function measures one part and never raises: a value that cannot
be read is None (or its row is missing), so an unusual machine gives a shorter
report instead of an error. Nothing here identifies the machine or its owner: no
host name, serial number or device id is read.

Unlike :class:`~velune.providers.discovery.gpu.GPUDetector`, which answers "how
much fits on the main GPU?" from a day-old cache at startup, this reads every GPU
and disk, live.
"""

from __future__ import annotations

import contextlib
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

_T = TypeVar("_T")
_MIB = 1024**2
_PROBE_TIMEOUT_S = 4.0
_CPU_SAMPLE_S = 0.25


@dataclass(frozen=True)
class Cpu:
    model: str | None = None
    arch: str = ""
    cores: int | None = None
    threads: int | None = None
    current_mhz: float | None = None
    max_mhz: float | None = None
    #: What ``max_mhz`` means here: Windows reports the base clock, others the top one.
    max_is_base: bool = False
    percent: float | None = None


@dataclass(frozen=True)
class Gpu:
    name: str
    vendor: str = ""
    #: Dedicated memory in bytes; None when the GPU has none of its own or hides it.
    vram_total: int | None = None
    vram_used: int | None = None
    #: Uses the computer's RAM instead of its own memory.
    shared_memory: bool = False
    driver: str | None = None
    #: e.g. "CUDA 13.5" or "Metal".
    compute: str | None = None
    percent: float | None = None
    temperature_c: float | None = None


@dataclass(frozen=True)
class Memory:
    total: int
    available: int
    used: int
    percent: float
    swap_total: int = 0
    swap_used: int = 0


@dataclass(frozen=True)
class Disk:
    mount: str
    filesystem: str
    total: int
    free: int
    percent: float
    model: str | None = None
    #: "NVMe SSD", "SSD", "HDD", "USB SSD"..., or None.
    kind: str | None = None


@dataclass(frozen=True)
class System:
    name: str
    kernel: str
    arch: str
    #: "WSL", "container" or "".
    environment: str = ""
    uptime_s: float | None = None


@dataclass(frozen=True)
class Rig:
    cpu: Cpu | None = None
    gpus: list[Gpu] = field(default_factory=list)
    memory: Memory | None = None
    disks: list[Disk] = field(default_factory=list)
    system: System | None = None
    node: str | None = None


# ── Small helpers ───────────────────────────────────────────────────────────


def _safe(read: Callable[[], _T], default: _T) -> _T:
    """*read*'s result, or *default* when this machine does not support it."""
    try:
        return read()
    except Exception:
        return default


def _run(name: str, *args: str) -> str:
    """Output of a system tool, or "" when it is missing, fails or hangs."""
    executable = shutil.which(name)
    if not executable:
        return ""
    try:
        done = subprocess.run(  # nosec B603 - fixed tool, fixed arguments, no shell
            [executable, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_PROBE_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _read(path: Path | str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _number(text: str) -> float | None:
    """A number, or None for ``[N/A]``, ``[Not Supported]`` and the like."""
    try:
        return float(text.strip())
    except ValueError:
        return None


def _tidy(name: str) -> str:
    """A device name without trademark marks and doubled spaces."""
    return " ".join(re.sub(r"\((?:R|TM|C)\)|[®™]", "", name, flags=re.IGNORECASE).split())


# ── CPU ─────────────────────────────────────────────────────────────────────


def _cpu_model() -> str | None:
    if sys.platform == "win32":
        import winreg

        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
            return _tidy(winreg.QueryValueEx(handle, "ProcessorNameString")[0]) or None
    if sys.platform == "darwin":
        return _tidy(_run("sysctl", "-n", "machdep.cpu.brand_string")) or None
    return linux_cpu_model(_read("/proc/cpuinfo")) or _tidy(
        _read("/proc/device-tree/model").replace("\0", "")
    )


def linux_cpu_model(cpuinfo: str) -> str | None:
    """The processor named in ``/proc/cpuinfo``. ARM kernels often name none."""
    for key in ("model name", "Hardware", "cpu model", "cpu"):
        match = re.search(rf"^{key}\s*:\s*(.+)$", cpuinfo, flags=re.MULTILINE)
        if match:
            return _tidy(match.group(1))
    return None


def read_cpu() -> Cpu:
    import psutil

    freq = _safe(lambda: psutil.cpu_freq(), None)  # psutil lacks it on some systems
    return Cpu(
        model=_safe(_cpu_model, None) or None,
        arch=platform.machine(),
        cores=_safe(lambda: psutil.cpu_count(logical=False), None),
        threads=_safe(lambda: psutil.cpu_count(logical=True), None),
        current_mhz=(freq.current or None) if freq else None,
        max_mhz=(freq.max or None) if freq else None,
        max_is_base=sys.platform == "win32",
        # The first instant reading is always 0, so measure over a short window.
        percent=_safe(lambda: psutil.cpu_percent(interval=_CPU_SAMPLE_S), None),
    )


# ── GPU ─────────────────────────────────────────────────────────────────────

_SMI_FIELDS = "name,driver_version,memory.total,memory.free,utilization.gpu,temperature.gpu"


def parse_nvidia_smi(rows: str, banner: str = "") -> list[Gpu]:
    """GPUs from ``nvidia-smi --query-gpu`` rows; *banner* is its plain output."""
    cuda = re.search(r"CUDA(?: UMD)? Version:\s*([\d.]+)", banner)
    gpus = []
    for line in rows.splitlines():
        # From the right: a name could hold a comma, the numbers cannot.
        parts = [part.strip() for part in line.rsplit(",", 5)]
        if len(parts) != 6 or not parts[0]:
            continue
        name, driver, total, free, busy, heat = parts
        total_mib, free_mib = _number(total), _number(free)
        gpus.append(
            Gpu(
                name=_tidy(name),
                vendor="nvidia",
                vram_total=int(total_mib * _MIB) if total_mib else None,
                # Not nvidia-smi's own "used": that leaves out what the driver reserves.
                vram_used=int((total_mib - free_mib) * _MIB)
                if total_mib and free_mib is not None
                else None,
                driver=driver if _number(driver.split(".")[0]) is not None else None,
                compute=f"CUDA {cuda.group(1)}" if cuda else "CUDA",
                percent=_number(busy),
                temperature_c=_number(heat),
            )
        )
    return gpus


def _nvidia_gpus() -> list[Gpu]:
    rows = _run("nvidia-smi", f"--query-gpu={_SMI_FIELDS}", "--format=csv,noheader,nounits")
    return parse_nvidia_smi(rows, _run("nvidia-smi")) if rows.strip() else []


_VENDORS = {"10de": "nvidia", "1002": "amd", "1022": "amd", "8086": "intel", "5143": "qualcomm"}


def windows_gpu(values: dict[str, Any]) -> Gpu | None:
    """A GPU from its registry values, or None for a virtual or remote display."""
    vendor = re.match(r"(?:pci|acpi)\\ven_([0-9a-z]{4})", str(values.get("id", "")).lower())
    if not values.get("name") or not vendor:
        return None
    name = _VENDORS.get(vendor.group(1), "qualcomm" if vendor.group(1) == "qcom" else "")
    memory = values.get("memory")
    memory = memory if isinstance(memory, int) and memory > 0 else None
    return Gpu(
        name=_tidy(str(values["name"])),
        vendor=name,
        vram_total=memory,
        # Drivers leave the 64-bit size out for a GPU that borrows system memory.
        shared_memory=memory is None and name in ("intel", "amd", "qualcomm"),
        driver=str(values["driver"]) if values.get("driver") else None,
    )


def _windows_gpus() -> list[Gpu]:
    """Display adapters from the registry.

    Not from WMI: it takes seconds, and its memory size stops at 4 GB.
    """
    if sys.platform != "win32":
        return []
    import ctypes
    import winreg
    from ctypes import wintypes

    class DisplayDevice(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("name", wintypes.WCHAR * 32),
            ("description", wintypes.WCHAR * 128),
            ("flags", wintypes.DWORD),
            ("device_id", wintypes.WCHAR * 128),
            ("key", wintypes.WCHAR * 128),
        ]

    # The registry also remembers GPUs that were taken out: keep the ones Windows lists now.
    present: set[str] = set()
    for index in range(64):
        device = DisplayDevice()
        device.cb = ctypes.sizeof(device)
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        present.add(device.description)

    names = {
        "name": "DriverDesc",
        "driver": "DriverVersion",
        "id": "MatchingDeviceId",
        "memory": "HardwareInformation.qwMemorySize",
    }
    root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    gpus = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as adapters:
        for index in range(winreg.QueryInfoKey(adapters)[0]):
            key = winreg.EnumKey(adapters, index)
            if not key.isdigit():
                continue
            values: dict[str, Any] = {}
            with contextlib.suppress(OSError), winreg.OpenKey(adapters, key) as adapter:
                for field_name, value_name in names.items():
                    with contextlib.suppress(OSError):
                        values[field_name] = winreg.QueryValueEx(adapter, value_name)[0]
            gpu = windows_gpu(values)
            if gpu and (not present or values["name"] in present):
                gpus.append(gpu)
    return gpus


def linux_gpus(drm: Path = Path("/sys/class/drm"), lspci: str = "") -> list[Gpu]:
    """Graphics cards the kernel knows, named by *lspci* output when there is any."""
    gpus = []
    for card in sorted(drm.glob("card*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue  # card0-HDMI-A-1 is a connector
        device = card / "device"
        vendor = _VENDORS.get(_read(device / "vendor").removeprefix("0x"), "")
        if not vendor:
            continue
        slot = os.path.basename(os.path.realpath(device))
        named = re.search(rf"^{re.escape(slot)} .*?: (.+?)(?: \(rev \w+\))?$", lspci, re.MULTILINE)
        total = _number(_read(device / "mem_info_vram_total"))
        used = _number(_read(device / "mem_info_vram_used"))
        driver = os.path.basename(os.path.realpath(device / "driver"))
        gpus.append(
            Gpu(
                name=_tidy(named.group(1)) if named else f"{vendor.upper()} graphics",
                vendor=vendor,
                vram_total=int(total) if total else None,
                vram_used=int(used) if used is not None else None,
                shared_memory=vendor == "intel" and not total,
                driver=driver if driver != "driver" else None,
                percent=_number(_read(device / "gpu_busy_percent")),
            )
        )
    return gpus


def _mac_gpus() -> list[Gpu]:
    if platform.machine() == "arm64":
        chip = _cpu_model() or "Apple Silicon"
        return [Gpu(name=f"{chip} GPU", vendor="apple", shared_memory=True, compute="Metal")]
    text = _run("system_profiler", "SPDisplaysDataType")
    return [
        Gpu(name=_tidy(name), compute="Metal")
        for name in re.findall(r"^\s*Chipset Model:\s*(.+)$", text, flags=re.MULTILINE)
    ]


def merge_gpus(measured: list[Gpu], listed: list[Gpu]) -> list[Gpu]:
    """*measured* NVIDIA GPUs, then whatever else the system lists."""
    if measured:
        listed = [gpu for gpu in listed if gpu.vendor != "nvidia"]
    return measured + listed


def read_gpus() -> list[Gpu]:
    if sys.platform == "darwin":
        return _safe(_mac_gpus, [])
    if sys.platform == "win32":
        listed = _safe(_windows_gpus, [])
    else:
        listed = _safe(lambda: linux_gpus(lspci=_run("lspci", "-D")), [])
    return merge_gpus(_safe(_nvidia_gpus, []), listed)


# ── Memory ──────────────────────────────────────────────────────────────────


def read_memory() -> Memory:
    import psutil

    ram = psutil.virtual_memory()
    swap = _safe(psutil.swap_memory, None)
    return Memory(
        total=ram.total,
        available=ram.available,
        # Not psutil's "used", which means something different on each system.
        used=ram.total - ram.available,
        percent=ram.percent,
        swap_total=swap.total if swap else 0,
        swap_used=swap.used if swap else 0,
    )


# ── Storage ─────────────────────────────────────────────────────────────────

#: Mounts that hold no user files or repeat another disk.
_NOT_DISKS = {
    "autofs", "devfs", "devtmpfs", "efivarfs", "iso9660", "nullfs", "overlay", "proc",
    "ramfs", "squashfs", "sysfs", "tmpfs", "udf",
}  # fmt: skip


def _windows_disk(mount: str) -> tuple[str | None, str | None]:
    """Model and kind of the disk behind a drive letter, asked of its driver.

    The handle is opened without read or write access, so this needs no
    administrator rights and cannot touch the data.
    """
    if sys.platform != "win32" or not re.match(r"[A-Za-z]:", mount):
        return None, None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]  # fmt: skip
    kernel.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]  # fmt: skip
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    share_all, open_existing, query_property = 3, 3, 0x2D1400
    handle = kernel.CreateFileW(rf"\\.\{mount[:2]}", 0, share_all, None, open_existing, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None, None

    def ask(prop: int) -> bytes:
        query = prop.to_bytes(4, "little") + bytes(8)
        answer, size = ctypes.create_string_buffer(1024), wintypes.DWORD()
        ok = kernel.DeviceIoControl(
            handle, query_property, query, len(query), answer, 1024, ctypes.byref(size), None
        )
        return answer.raw[: size.value] if ok else b""

    try:
        device_property, seek_penalty = 0, 7
        return parse_storage_descriptor(ask(device_property), ask(seek_penalty))
    finally:
        kernel.CloseHandle(handle)


def parse_storage_descriptor(device: bytes, seek: bytes) -> tuple[str | None, str | None]:
    """Model and kind from Windows' ``STORAGE_DEVICE_DESCRIPTOR`` and seek-penalty answers."""
    if len(device) < 32:
        return None, None

    def at(offset: int) -> int:
        return int.from_bytes(device[offset : offset + 4], "little")

    def text(offset: int) -> str:
        return device[offset:].split(b"\0")[0].decode("ascii", "replace").strip() if offset else ""

    model = _tidy(f"{text(at(12))} {text(at(16))}") or None
    bus = {7: "USB", 17: "NVMe"}.get(at(28), "")
    if bus == "NVMe":
        return model, "NVMe SSD"
    kind = ("HDD" if seek[8] else "SSD") if len(seek) >= 9 else "drive" if bus else ""
    return model, f"{bus} {kind}".strip() or None


def linux_disk(
    device: str, block: Path = Path("/sys/class/block")
) -> tuple[str | None, str | None]:
    """Model and kind of the disk that holds the partition *device*."""
    node = Path(os.path.realpath(block / os.path.basename(os.path.realpath(device))))
    for _ in range(4):  # encrypted and LVM volumes sit on top of the real disk
        below = sorted(node.glob("slaves/*"))
        if not below:
            break
        node = Path(os.path.realpath(below[0]))
    disk = node.parent if (node / "partition").exists() else node
    model = _tidy(_read(disk / "device" / "model")) or None
    spins = _read(disk / "queue" / "rotational")
    if disk.name.startswith("nvme"):
        return model, "NVMe SSD"
    if disk.name.startswith("mmcblk"):
        return model or _read(disk / "device" / "name") or None, "flash storage"
    if model is None:
        return None, None  # a virtual disk: its "rotational" flag says nothing
    kind = {"0": "SSD", "1": "HDD"}.get(spins)
    return model, f"USB {kind or 'drive'}" if "/usb" in str(disk) else kind


def mac_disk(plist: bytes) -> tuple[str | None, str | None]:
    """Model and kind from ``diskutil info -plist``."""
    info = plistlib.loads(plist)
    solid, bus = info.get("SolidState"), str(info.get("BusProtocol") or "")
    kind = {True: "SSD", False: "HDD"}.get(solid) if isinstance(solid, bool) else None
    return _tidy(str(info.get("MediaName") or "")) or None, f"{bus} {kind or ''}".strip() or None


def _disk_hardware(mount: str, device: str) -> tuple[str | None, str | None]:
    if sys.platform == "win32":
        return _windows_disk(mount)
    if sys.platform == "darwin":
        return mac_disk(_run("diskutil", "info", "-plist", mount).encode())
    return linux_disk(device)


def pick_mounts(partitions: Iterable[Any], must_have: Iterable[str]) -> list[Any]:
    """One mount per device, skipping system ones; *must_have* mounts always stay."""
    keep = set(must_have)
    chosen: dict[str, Any] = {}
    for part in sorted(partitions, key=lambda p: (p.mountpoint not in keep, len(p.mountpoint))):
        if part.mountpoint not in keep and (
            not part.fstype
            or part.fstype.lower() in _NOT_DISKS
            or "cdrom" in part.opts
            or part.mountpoint.startswith(("/boot", "/snap", "/System/Volumes", "/var/lib/docker"))
        ):
            continue
        chosen.setdefault(part.device, part)
    return sorted(chosen.values(), key=lambda p: p.mountpoint)


def mount_of(path: Path, mounts: Iterable[str]) -> str | None:
    """The mount in *mounts* that holds *path*."""
    target = os.path.normcase(os.path.realpath(path))
    holding = [
        mount
        for mount in mounts
        if target == os.path.normcase(mount)
        or target.startswith(os.path.normcase(mount).rstrip("\\/") + os.sep)
    ]
    return max(holding, key=len, default=None)


def read_disks(paths: Iterable[Path] = ()) -> list[Disk]:
    """Mounted disks. The ones holding *paths* are always included."""
    import psutil

    partitions = psutil.disk_partitions(all=False)
    if sys.platform != "win32" and not any(p.mountpoint == "/" for p in partitions):
        # A container's root is an overlay, which only the full list has.
        partitions += [p for p in psutil.disk_partitions(all=True) if p.mountpoint == "/"]
    names = [p.mountpoint for p in partitions]
    needed = {mount for path in paths if (mount := mount_of(path, names))}
    disks = []
    for part in pick_mounts(partitions, needed):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue  # an empty card reader, or a drive that is not ready
        model, kind = _safe(
            lambda part=part: _disk_hardware(part.mountpoint, part.device), (None, None)
        )
        disks.append(
            Disk(
                mount=part.mountpoint,
                filesystem=part.fstype,
                total=usage.total,
                free=usage.free,
                percent=usage.percent,
                model=model,
                kind=kind,
            )
        )
    return disks


# ── System ──────────────────────────────────────────────────────────────────


def windows_name(build: int, edition: str | None, release: str) -> str:
    """The name on the box. Windows 11 still calls itself 10 in its version number."""
    if release.isdigit() and build >= 22000:
        release = "11"
    editions = {"Core": "Home", "CoreSingleLanguage": "Home", "Professional": "Pro"}
    label = editions.get(edition or "", edition or "")
    return f"Windows {release} {label}".strip()


def _system_name() -> tuple[str, str]:
    """(operating system, kernel)."""
    if sys.platform == "win32":
        version = sys.getwindowsversion()
        update = ""
        with contextlib.suppress(OSError):
            import winreg

            key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                update = str(winreg.QueryValueEx(handle, "DisplayVersion")[0])
        name = windows_name(version.build, platform.win32_edition(), platform.release())
        return f"{name} {update}".strip(), f"NT {platform.version()}"
    kernel = f"{platform.system()} {platform.release()}"
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}".strip(), kernel
    release = _safe(platform.freedesktop_os_release, {})
    return release.get("PRETTY_NAME") or platform.system(), kernel


def _environment() -> str:
    if sys.platform in ("win32", "darwin"):
        return ""
    if "microsoft" in platform.release().lower():
        return "WSL"
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return "container"
    return ""


def read_system() -> System:
    import time

    import psutil

    name, kernel = _safe(_system_name, (platform.system(), platform.release()))
    return System(
        name=name,
        kernel=kernel,
        arch=platform.machine(),
        environment=_safe(_environment, ""),
        uptime_s=_safe(lambda: time.time() - psutil.boot_time(), None),
    )


def read_node() -> str | None:
    """Node's version. Many MCP servers need it; Velune itself does not."""
    return _run("node", "--version").strip().removeprefix("v") or None


# ── Everything ──────────────────────────────────────────────────────────────


def read_rig(paths: Iterable[Path] = ()) -> Rig:
    """Measure the machine. Blocks for up to a few seconds; run it off the event loop.

    *paths* are folders whose disks must be listed even if they would be skipped.
    """
    paths = list(paths)
    cpu = _safe(read_cpu, None)  # alone first: the other probes would add to the load it measures
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix="rig") as pool:
        gpus = pool.submit(_safe, read_gpus, [])
        memory = pool.submit(_safe, read_memory, None)
        disks = pool.submit(_safe, lambda: read_disks(paths), [])
        system = pool.submit(_safe, read_system, None)
        node = pool.submit(_safe, read_node, None)
        return Rig(
            cpu=cpu,
            gpus=gpus.result(),
            memory=memory.result(),
            disks=disks.result(),
            system=system.result(),
            node=node.result(),
        )
