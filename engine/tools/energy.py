"""Optional short-run CPU package + discrete GPU energy measurement."""

import csv
import hashlib
import math
import os
import subprocess
import threading
import time
from pathlib import Path
from statistics import median


class Meter:
    """Windows package 0 and a single NVIDIA GPU. Missing data stays unknown."""

    def __init__(self):
        self.proc = None
        self.nv = None
        self.device = None
        self.samples = []

    def _read(self):
        for row in csv.reader(self.proc.stdout):
            try:
                watts = float(row[1]) / 1000
            except (ValueError, IndexError):
                continue
            if 0 < watts < 2000:
                self.samples.append((time.monotonic() - 0.5, watts))

    def _gpu(self):
        if self.device is None:
            return None
        try:
            return self.nv.nvmlDeviceGetTotalEnergyConsumption(self.device) / 1000
        except (self.nv.NVMLError, OSError, AttributeError):
            return None

    def start(self):
        try:
            import pynvml as nv
        except ImportError:
            return
        if os.name != "nt":
            return
        try:
            nv.nvmlInit()
            self.nv = nv
            if nv.nvmlDeviceGetCount() != 1:
                return
            self.device = nv.nvmlDeviceGetHandleByIndex(0)
            tool = Path(os.environ["SystemRoot"]) / "System32" / "typeperf.exe"
            self.proc = subprocess.Popen(
                [str(tool), r"\Energy Meter(RAPL_Package0_PKG)\Power", "-si", "1"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            time.sleep(1.5)
        except (nv.NVMLError, OSError, KeyError):
            return
        self.initial = self._gpu()
        self.begin = time.monotonic()

    def finish(self):
        try:
            if self.proc is None:
                return {}
            end = time.monotonic()
            final = self._gpu()
            time.sleep(1.1)
            self.proc.kill()
            self.proc.wait()
            self.reader.join()
            self.proc.stdout.close()
            watts = [w for t, w in self.samples if self.begin <= t <= end]
            elapsed = end - self.begin
            if (
                self.initial is None
                or final is None
                or final <= self.initial
                or elapsed < 3
                or abs(len(watts) - elapsed) > 1.5
                or not watts
            ):
                return {}
            cpu = sum(watts) / len(watts) * elapsed
            gpu = final - self.initial
            return {"cpu_package_j": cpu, "gpu_j": gpu, "energy_j": cpu + gpu}
        finally:
            if self.nv is not None:
                self.nv.nvmlShutdown()


def choose(rows, rounds):
    """Choose the least energy within 10% of the fastest complete median."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row["setting"], []).append(row)
    reference = next((r["ids"] for r in rows if r["setting"] == "default" and r.get("ids")), None)
    if rounds < 3 or not reference:
        return None
    valid = []
    for setting, records in grouped.items():
        if len(records) != rounds or {r["round"] for r in records} != set(range(1, rounds + 1)):
            continue
        if any(
            r.get("error")
            or r.get("skipped")
            or r.get("ids") != reference
            or r.get("experts", {}).get("device_fallbacks")
            or not all(
                math.isfinite(r.get(k, 0)) and r.get(k, 0) > 0 for k in ("total", "energy_j")
            )
            for r in records
        ):
            continue
        valid.append(
            {
                "setting": setting,
                "total": median(r["total"] for r in records),
                "energy_j": median(r["energy_j"] for r in records),
            }
        )
    if len(valid) < 2 or not any(x["setting"] == "default" for x in valid):
        return None
    limit = min(r["total"] for r in valid) * 1.1
    return min((r for r in valid if r["total"] <= limit), key=lambda r: (r["energy_j"], r["total"]))


def configuration(args, memory):
    model = Path(args.model).resolve(strict=True)
    stat = model.stat()
    return {
        "engine": hashlib.sha256(Path(args.engine).read_bytes()).hexdigest(),
        "model": [model.name, stat.st_size, stat.st_mtime_ns],
        "cpu_count": os.cpu_count(),
        "memory_mib": str(memory),
        "gpu_mib": args.gpu_mib,
        "shared": args.gpu_shared,
        "placement": args.gpu_placement or "first",
        "threads": args.threads,
        "prefetch": args.prefetch or "on",
    }


def apply_selection(args, selected):
    """Apply only a known worker option on a matching local configuration."""
    if selected is None:
        return
    if not isinstance(selected, dict) or selected.get("configuration") != configuration(
        args, args.memory_mib
    ):
        raise ValueError("Tuning data does not match the engine, model or worker settings")
    value = selected.get("setting")
    if value == "default":
        return
    if selected.get("parameter") == "prefetch" and value in ("off", "2", "3", "4"):
        args.prefetch = value
    elif (
        selected.get("parameter") == "threads"
        and isinstance(value, str)
        and value.isdecimal()
        and 1 <= int(value) <= (os.cpu_count() or 1)
    ):
        args.threads = int(value)
    else:
        raise ValueError("Invalid worker selection")
