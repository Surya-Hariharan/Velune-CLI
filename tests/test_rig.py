"""``/rig``: hardware parsing on every system, missing hardware, and the printed report.

No test reads this computer's real hardware except where it says so.
"""

from __future__ import annotations

import io
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from velune.cli.display.rig_view import Runtime, build_rig
from velune.cli.handlers import rig as handler
from velune.hardware import rig
from velune.hardware.rig import Cpu, Disk, Gpu, Memory, Rig, System

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

GIB = 1024**3
RUNTIME = Runtime(velune="1.0", python="3.11.9 (CPython)")


def show(report: Rig, runtime: Runtime = RUNTIME, width: int = 100) -> str:
    out = io.StringIO()
    Console(file=out, width=width).print(build_rig(report, runtime))
    return out.getvalue()


# ── NVIDIA ──────────────────────────────────────────────────────────────────

SMI = "NVIDIA GeForce RTX 4060 Laptop GPU, 621.24, 8188, 6141, 31, 47.62\n"


@pytest.mark.parametrize("label", ["CUDA Version: 12.4", "CUDA UMD Version: 13.5"])
def test_nvidia_smi_output_is_read(label):
    (gpu,) = rig.parse_nvidia_smi(SMI, f"| NVIDIA-SMI 621.24   {label}     |")
    assert gpu.name == "NVIDIA GeForce RTX 4060 Laptop GPU"
    assert gpu.vram_total == 8188 * 1024**2 and gpu.vram_used == 2047 * 1024**2
    assert (gpu.driver, gpu.percent, gpu.temperature_c) == ("621.24", 31, 47.62)
    assert gpu.compute == "CUDA " + label.split()[-1]


def test_nvidia_values_the_driver_hides_are_unknown_not_zero():
    (gpu,) = rig.parse_nvidia_smi("Tesla K80, [N/A], [N/A], [N/A], [Not Supported], [N/A]")
    assert gpu.name == "Tesla K80" and gpu.compute == "CUDA"
    assert (gpu.driver, gpu.vram_total, gpu.vram_used, gpu.percent, gpu.temperature_c) == (
        None,
    ) * 5


def test_several_nvidia_gpus_and_broken_lines():
    gpus = rig.parse_nvidia_smi(SMI + "garbage\n\n" + SMI.replace("4060", "4090"))
    assert [g.name.split()[3] for g in gpus] == ["4060", "4090"]


# ── Windows ─────────────────────────────────────────────────────────────────


def test_windows_registry_gpus():
    nvidia = rig.windows_gpu(
        {"name": "NVIDIA GeForce RTX 4060", "id": r"pci\ven_10de&dev_28e0", "memory": 8 * GIB}
    )
    intel = rig.windows_gpu(
        {"name": "Intel(R) Iris(R) Xe Graphics", "id": r"PCI\VEN_8086&DEV_46A6"}
    )
    assert nvidia.vram_total == 8 * GIB and not nvidia.shared_memory
    assert intel.name == "Intel Iris Xe Graphics"
    assert intel.vram_total is None and intel.shared_memory


@pytest.mark.parametrize("values", [{}, {"name": "Remote Display", "id": r"root\basicdisplay"}])
def test_virtual_windows_displays_are_not_gpus(values):
    assert rig.windows_gpu(values) is None


def test_a_gpu_seen_twice_is_listed_once():
    measured = [Gpu("NVIDIA A", "nvidia", vram_used=1)]
    listed = [Gpu("NVIDIA A", "nvidia"), Gpu("Intel B", "intel")]
    assert [g.name for g in rig.merge_gpus(measured, listed)] == ["NVIDIA A", "Intel B"]
    assert rig.merge_gpus([], listed) == listed  # nvidia-smi missing: still shown


@pytest.mark.parametrize(
    ("build", "edition", "release", "expected"),
    [
        (26300, "Core", "10", "Windows 11 Home"),
        (19045, "Professional", "10", "Windows 10 Pro"),
        (22631, "Enterprise", "11", "Windows 11 Enterprise"),
        (20348, "ServerStandard", "2022Server", "Windows 2022Server ServerStandard"),
        (19045, None, "10", "Windows 10"),
    ],
)
def test_windows_name(build, edition, release, expected):
    assert rig.windows_name(build, edition, release) == expected


def storage_descriptor(vendor: str, product: str, bus: int) -> bytes:
    head = bytearray(40)
    body = b"\0" + vendor.encode() + b"\0" + product.encode() + b"\0"
    head[12:16] = (41 if vendor else 0).to_bytes(4, "little")
    head[16:20] = (42 + len(vendor)).to_bytes(4, "little")
    head[28:32] = bus.to_bytes(4, "little")
    return bytes(head) + body


def test_windows_disk_descriptor():
    no_seek, seeks = bytes(12), bytes(8) + b"\x01" + bytes(3)
    read = rig.parse_storage_descriptor
    assert read(storage_descriptor("", "Micron_2400", 17), no_seek) == ("Micron_2400", "NVMe SSD")
    assert read(storage_descriptor("SanDisk ", "Extreme", 7), no_seek) == (
        "SanDisk Extreme",
        "USB SSD",
    )
    assert read(storage_descriptor("", "WDC WD10", 11), seeks) == ("WDC WD10", "HDD")
    assert read(storage_descriptor("", "Stick", 7), b"") == ("Stick", "USB drive")
    assert read(b"", b"") == (None, None)


# ── Linux ───────────────────────────────────────────────────────────────────


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_linux_gpus_from_sysfs(tmp_path):
    amd = tmp_path / "card0" / "device"
    write(amd / "vendor", "0x1002\n")
    write(amd / "mem_info_vram_total", f"{16 * GIB}\n")
    write(amd / "mem_info_vram_used", f"{4 * GIB}\n")
    write(amd / "gpu_busy_percent", "42\n")
    write(tmp_path / "card1" / "device" / "vendor", "0x8086\n")
    (tmp_path / "card0-HDMI-A-1").mkdir()
    write(tmp_path / "card2" / "device" / "vendor", "0x1234\n")  # a virtual machine's display
    first, second = rig.linux_gpus(
        tmp_path, "device VGA compatible controller: AMD Radeon RX 7800 XT (rev c8)\n"
    )
    assert first.name == "AMD Radeon RX 7800 XT"
    assert (first.vram_total, first.vram_used, first.percent) == (16 * GIB, 4 * GIB, 42)
    assert second.vendor == "intel" and second.shared_memory
    assert rig.linux_gpus(tmp_path / "missing") == []


@pytest.mark.parametrize(
    ("cpuinfo", "expected"),
    [
        ("processor : 0\nmodel name\t: AMD Ryzen 7 5800X\n", "AMD Ryzen 7 5800X"),
        ("model name : Intel(R) Core(TM) i7\n", "Intel Core i7"),
        ("processor : 0\nHardware\t: BCM2711\n", "BCM2711"),
        ("processor : 0\n", None),
        ("", None),
    ],
)
def test_linux_cpu_model(cpuinfo, expected):
    assert rig.linux_cpu_model(cpuinfo) == expected


@pytest.mark.parametrize(("spins", "kind"), [("0", "SSD"), ("1", "HDD"), ("", None)])
def test_linux_disk(tmp_path, spins, kind):
    write(tmp_path / "sda" / "device" / "model", "Samsung SSD 870\n")
    write(tmp_path / "sda" / "queue" / "rotational", spins)
    assert rig.linux_disk("/dev/sda", tmp_path) == ("Samsung SSD 870", kind)


def test_a_linux_virtual_disk_is_not_called_a_hard_drive(tmp_path):
    write(tmp_path / "vda" / "queue" / "rotational", "1")
    assert rig.linux_disk("/dev/vda", tmp_path) == (None, None)


def part(device: str, mount: str, fstype: str = "ext4", opts: str = "rw") -> SimpleNamespace:
    return SimpleNamespace(device=device, mountpoint=mount, fstype=fstype, opts=opts)


def test_only_real_disks_are_listed_once():
    mounts = [
        part("/dev/sda2", "/home"),
        part("/dev/sda2", "/"),  # btrfs subvolumes share a device
        part("/dev/sda1", "/boot/efi", "vfat"),
        part("/dev/loop3", "/snap/core/1", "squashfs"),
        part("tmpfs", "/tmp", "tmpfs"),
        part("E:\\", "E:\\", "", "cdrom"),
    ]
    assert [p.mountpoint for p in rig.pick_mounts(mounts, ())] == ["/"]
    # The disk holding the project stays, whatever it is.
    assert [p.mountpoint for p in rig.pick_mounts(mounts, ["/tmp"])] == ["/", "/tmp"]


def test_mount_of_picks_the_closest(tmp_path):
    inner = tmp_path / "data"
    inner.mkdir()
    mounts = [str(tmp_path.resolve()), str(inner.resolve())]
    assert rig.mount_of(inner / "x", mounts) == mounts[1]
    assert rig.mount_of(tmp_path / "data-2", mounts) == mounts[0]
    assert rig.mount_of(tmp_path, []) is None


# ── macOS ───────────────────────────────────────────────────────────────────


def test_mac_disk():
    info = {"MediaName": "APPLE SSD AP0512Q", "SolidState": True, "BusProtocol": "Apple Fabric"}
    assert rig.mac_disk(plistlib.dumps(info)) == ("APPLE SSD AP0512Q", "Apple Fabric SSD")
    assert rig.mac_disk(plistlib.dumps({})) == (None, None)


def test_apple_silicon_shares_its_memory(monkeypatch):
    monkeypatch.setattr(rig.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(rig, "_cpu_model", lambda: "Apple M3")
    (gpu,) = rig._mac_gpus()
    assert gpu.name == "Apple M3 GPU" and gpu.shared_memory and gpu.compute == "Metal"


# ── Failure ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "outcome",
    [
        subprocess.TimeoutExpired("x", 1),
        PermissionError("no"),
        subprocess.CompletedProcess([], 9, "half an answer", ""),
    ],
)
def test_a_failing_tool_gives_nothing(monkeypatch, outcome):
    def run(argv, **kwargs):
        assert argv[0] == "/bin/tool" and "shell" not in kwargs and kwargs["timeout"] > 0
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(rig.shutil, "which", lambda name: "/bin/tool")
    monkeypatch.setattr(rig.subprocess, "run", run)
    assert rig._run("tool") == ""


def test_a_missing_tool_is_never_started(monkeypatch):
    monkeypatch.setattr(rig.shutil, "which", lambda name: None)
    monkeypatch.setattr(rig.subprocess, "run", lambda *a, **k: pytest.fail("started"))
    assert rig._run("nvidia-smi") == ""


def test_a_machine_that_answers_nothing_still_gets_a_report(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("unsupported")

    for name in ("cpu", "gpus", "memory", "disks", "system", "node"):
        monkeypatch.setattr(rig, f"read_{name}", broken)
    report = rig.read_rig([Path(".")])
    assert report == Rig()
    text = show(report)
    assert text.count("not detected") == 5
    assert "models run on the CPU" in text


def test_sensors_psutil_cannot_read_are_left_out(monkeypatch):
    import psutil

    def broken(*args, **kwargs):
        raise NotImplementedError

    for name in ("cpu_freq", "cpu_count", "cpu_percent"):
        monkeypatch.setattr(psutil, name, broken, raising=False)
    monkeypatch.setattr(rig, "_cpu_model", broken)
    cpu = rig.read_cpu()
    monkeypatch.delattr(psutil, "cpu_freq")  # some Macs have no such function at all
    assert rig.read_cpu() == cpu
    assert (cpu.model, cpu.cores, cpu.max_mhz, cpu.percent) == (None, None, None, None)


# ── The report ──────────────────────────────────────────────────────────────

FULL = Rig(
    cpu=Cpu("AMD Ryzen 7 5800X", "x86_64", 8, 16, 3600.0, 4850.0, False, 12.0),
    gpus=[
        Gpu(
            "Radeon [/x] RX",
            "amd",
            16 * GIB,
            4 * GIB,
            driver="amdgpu",
            percent=42,
            temperature_c=61,
        ),
        Gpu("Intel UHD", "intel", shared_memory=True),
    ],
    memory=Memory(32 * GIB, 20 * GIB, 12 * GIB, 37.5, 8 * GIB, 1 * GIB),
    disks=[Disk("/", "ext4", 500 * GIB, 25 * GIB, 95.0, "Samsung 980", "NVMe SSD")],
    system=System("Ubuntu 24.04 LTS", "Linux 6.8.0", "x86_64", "WSL", 7260),
    node="22.1.0",
)


def test_the_report_names_values_with_units():
    text = show(FULL, Runtime("1.0", "3.12.1", ["rag"], ["gguf"], uses={"/": ["this project"]}))
    for expected in (
        "8 cores · 16 threads · x86_64",
        "4.85 GHz max · 3.60 GHz now",
        "Radeon [/x] RX",  # names are never read as markup
        "25%  12.0 GB free of 16.0 GB",
        "42%  61 °C",
        "shares the computer's RAM",
        "12.0 GB used, 20.0 GB available of 32.0 GB",
        "1.0 GB used of 8.0 GB",
        "95%  25.0 GB free of 500.0 GB",
        "Samsung 980 · NVMe SSD · ext4 · holds this project",
        "Ubuntu 24.04 LTS · WSL",
        "2h 1m",
        "not installed: gguf",
    ):
        assert expected in text, expected


def test_the_windows_clock_is_called_base():
    cpu = Cpu("i7", max_mhz=2300.0, current_mhz=2300.0, max_is_base=True)
    text = show(Rig(cpu=cpu))
    assert "2.30 GHz base" in text and "GHz now" not in text


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_the_report_fits_the_terminal(width):
    lines = show(FULL, width=width).splitlines()
    assert max(len(line) for line in lines) <= width


# ── The command ─────────────────────────────────────────────────────────────


def test_extras_match_the_package():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert set(handler.EXTRAS) <= set(project["optional-dependencies"])


async def test_the_command_prints_the_report(monkeypatch, tmp_path):
    monkeypatch.setattr(rig, "read_rig", lambda paths: FULL)
    out = io.StringIO()
    repl = SimpleNamespace(
        console=Console(file=out, width=100),
        container=SimpleNamespace(get=lambda key: str(tmp_path)),
    )
    await handler.cmd_rig(repl, "")
    text = out.getvalue()
    assert "AMD Ryzen 7 5800X" in text and "Python" in text


def test_reading_this_computer_works_and_does_not_name_it(tmp_path):
    """The one test on real hardware: whatever runs it, nothing raises or identifies it."""
    import platform

    report = rig.read_rig([tmp_path])
    assert report.memory.total > 0 and report.memory.used <= report.memory.total
    assert report.system.name and report.disks
    host = platform.node()
    if len(host) > 6:  # a short name could be part of any word
        assert host.lower() not in repr(report).lower()
