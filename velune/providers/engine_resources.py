"""Machine-local resource policy for the private inference server."""

from __future__ import annotations

import asyncio
import importlib
import logging
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

import psutil
from pydantic import BaseModel, ConfigDict, Field, model_validator

from velune.core.errors.provider import ProviderConnectionError

MIB = 1024**2
MIN_STORE = 512 * MIB
# Percentage of total memory to leave available, before explicit overrides.
RESERVE = {"eco": 25, "balanced": 15, "performance": 10}


class ResourcePolicy(BaseModel):
    """A missing file retains the native engine defaults. Invalid policies stop startup."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    profile: Literal["eco", "balanced", "performance"] = "balanced"
    ram_limit_mib: int | None = Field(None, ge=512)
    vram_limit_mib: int | None = Field(None, ge=512)
    ram_reserve_mib: int | None = Field(None, ge=0)
    vram_reserve_mib: int | None = Field(None, ge=0)
    idle_minutes: int = Field(5, ge=1, le=65535)
    max_concurrent_requests: int | None = Field(None, ge=1)
    gpu_busy_percent: int | None = Field(None, ge=1, le=100)
    gpu_target_percent: int | None = Field(None, ge=1, le=99)
    expert_balance: bool = False
    measure_energy: bool = False
    strict: bool = True

    @model_validator(mode="after")
    def check_target(self) -> ResourcePolicy:
        if self.expert_balance and self.gpu_target_percent is None:
            raise ValueError("Expert balancing requires a GPU target.")
        if (
            self.gpu_target_percent
            and self.gpu_busy_percent
            and self.gpu_target_percent >= self.gpu_busy_percent
        ):
            raise ValueError("GPU target must be below the activity cutoff.")
        return self

    @property
    def monitor_activity(self) -> bool:
        return self.gpu_target_percent is not None or self.gpu_busy_percent is not None

    def concurrency(self, provider_limit: int) -> int:
        default = {"eco": 1, "balanced": 2, "performance": provider_limit}[self.profile]
        return min(provider_limit, self.max_concurrent_requests or default)

    @classmethod
    def read(cls, home: Path) -> ResourcePolicy | None:
        path = home / "resources.json"
        try:
            return cls.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (ValueError, OSError) as exc:
            raise ProviderConnectionError(
                f"Cannot apply {path}. Check the resource settings."
            ) from exc


@dataclass(frozen=True)
class Memory:
    total: int
    free: int


def host_memory() -> Memory:
    ram = psutil.virtual_memory()
    return Memory(ram.total, ram.available)


@dataclass(frozen=True)
class Device:
    memory: Memory
    busy: int | None
    energy_mj: int | None = None


def sample_gpus(*, require_busy: bool, energy: bool = False) -> dict[str, Device]:
    """Use the same physical UUID keys as Seismic. Shared-memory devices use the host budget."""
    try:
        nv = importlib.import_module("pynvml")
        nv.nvmlInit()
        try:
            devices = {}
            for index in range(nv.nvmlDeviceGetCount()):
                handle = nv.nvmlDeviceGetHandleByIndex(index)
                raw = nv.nvmlDeviceGetUUID(handle)
                name = raw.decode() if isinstance(raw, bytes) else raw
                identity = "uuid:" + UUID(name.removeprefix("GPU-")).hex
                mem = nv.nvmlDeviceGetMemoryInfo(handle)
                busy = nv.nvmlDeviceGetUtilizationRates(handle).gpu if require_busy else None
                if require_busy and (busy is None or not 0 <= busy <= 100):
                    raise ValueError("Invalid GPU activity reading")
                counter = nv.nvmlDeviceGetTotalEnergyConsumption(handle) if energy else None
                devices[identity] = Device(Memory(mem.total, mem.free), busy, counter)
        finally:
            nv.nvmlShutdown()
    except Exception as exc:
        if require_busy:
            raise ProviderConnectionError(
                "GPU monitoring requires nvidia-ml-py and a working NVML driver."
            ) from exc
        return {}
    if require_busy and not devices:
        raise ProviderConnectionError("GPU monitoring found no NVIDIA devices.")
    return devices


def energy_delta(
    before: dict[str, Device], after: dict[str, Device], tokens: int
) -> dict[str, float]:
    """All visible NVIDIA GPUs over the request window, including other processes."""
    if not before or before.keys() != after.keys() or type(tokens) is not int or tokens <= 0:
        return {}
    total = 0
    for key, device in before.items():
        start, end = device.energy_mj, after[key].energy_mj
        if type(start) is not int or type(end) is not int or not 0 <= start <= end < 2**64 - 1:
            return {}
        total += end - start
    if total == 0:
        return {}
    return {
        "gpu_window_joules": total / 1000,
        "gpu_window_joules_per_output_token": total / (1000 * tokens),
    }


class EnergyWindow:
    """Optional, request-local readings. An unavailable counter never fails generation."""

    def __init__(self) -> None:
        self.before: dict[str, Device] = {}
        self.started: float | None = None

    async def begin(self) -> None:
        self.before = await asyncio.to_thread(sample_gpus, require_busy=False, energy=True)
        self.started = perf_counter()

    async def finish(self, tokens: int) -> dict[str, float]:
        if self.started is None or type(tokens) is not int or tokens <= 0:
            return {}
        elapsed = perf_counter() - self.started
        after = await asyncio.to_thread(sample_gpus, require_busy=False, energy=True)
        result = energy_delta(self.before, after, tokens)
        if elapsed > 0:
            result["request_seconds"] = elapsed
            result["request_output_tokens_per_second"] = tokens / elapsed
        logging.getLogger(__name__).info("Inference request window %s", result)
        return result


def _limit(memory: Memory, percent: int, cap: int | None, reserve: int | None) -> dict[str, int]:
    keep = reserve * MIB if reserve is not None else memory.total * percent // 100
    available = min(memory.total, memory.free) - keep
    maximum = min(available, cap * MIB) if cap is not None else available
    if maximum < MIN_STORE:
        raise ProviderConnectionError("Less than 512 MiB remains after the memory reserve.")
    return {"maxBytes": maximum, "reserveBytes": keep}


def plan(policy: ResourcePolicy, ram: Memory, devices: dict[str, Device]) -> dict[str, Any]:
    if policy.monitor_activity and not devices:
        raise ProviderConnectionError("GPU activity monitoring is unavailable.")
    percent = RESERVE[policy.profile]
    limits: dict[str, Any] = {
        "host": _limit(ram, percent, policy.ram_limit_mib, policy.ram_reserve_mib)
    }
    if policy.vram_limit_mib is not None:
        limits["vram"] = {"maxBytes": policy.vram_limit_mib * MIB}
        if policy.vram_reserve_mib is not None:
            limits["vram"]["reserveBytes"] = policy.vram_reserve_mib * MIB
    if devices:
        limits["devices"] = {
            key: _limit(device.memory, percent, policy.vram_limit_mib, policy.vram_reserve_mib)
            for key, device in devices.items()
        }
    return limits


def preflight(policy: ResourcePolicy) -> PressureGuard:
    """Use exactly the same inputs and rejection rules for preview and launch."""
    ram = host_memory()
    devices = sample_gpus(require_busy=policy.monitor_activity)
    guard = PressureGuard(policy, plan(policy, ram, devices))
    guard.check(ram, devices, startup=True)
    return guard


def verify(limits: dict[str, Any], hardware: dict[str, Any], *, require_busy: bool) -> None:
    """Reject missing or relaxed limits, including startup clamps and unmatched GPUs."""

    def check(store: dict[str, Any], requested: dict[str, int]) -> None:
        actual = store.get("configured_limit") or {}
        maximum = actual.get("maxBytes")
        reserve = actual.get("reserveBytes", 0)
        if (
            type(maximum) is not int
            or not 0 < maximum <= requested["maxBytes"]
            or type(reserve) is not int
            or reserve < requested.get("reserveBytes", 0)
        ):
            raise ProviderConnectionError("The engine did not apply the requested memory limits.")

    check(hardware["host_ram"]["store"], limits["host"])
    stores = {item["physical_device_id"]: item["store"] for item in hardware["device_memory"]}
    monitored = limits.get("devices", {})
    matched = False
    if not hardware["physical_devices"]:
        raise ProviderConnectionError("The engine returned no physical devices.")
    for device in hardware["physical_devices"]:
        if device["kind"] in ("cpu", "integrated_gpu"):
            continue
        key = device["id"]
        expected = monitored.get(key, limits.get("vram"))
        if not expected or key not in stores or (require_busy and key not in monitored):
            raise ProviderConnectionError(
                "Cannot verify GPU coverage. Configure vram_limit_mib or enable NVML monitoring."
            )
        check(stores[key], expected)
        matched |= key in monitored
    if require_busy and not matched:
        raise ProviderConnectionError("No monitored GPU matched the engine hardware.")


class PressureGuard:
    """Trip on a reserve breach, missing telemetry or three consecutive busy samples."""

    def __init__(self, policy: ResourcePolicy, limits: dict[str, Any]):
        self.threshold = policy.gpu_busy_percent
        self.target = policy.gpu_target_percent
        self.duty = self.target
        self.balance = policy.expert_balance
        self.cpu_cost = 100
        self.monitor_activity = policy.monitor_activity
        self.limits = limits
        self.consecutive: dict[str, int] = {}

    @property
    def busy(self) -> bool:
        return any(self.consecutive.values())

    def feedback(self) -> bytes:
        if self.duty is None:
            return b""
        return bytes([self.duty, self.cpu_cost]) if self.balance else bytes([self.duty])

    def check(
        self,
        ram: Memory,
        devices: dict[str, Device],
        *,
        startup: bool = False,
        cpu_busy: float | None = None,
    ) -> None:
        if ram.free < self.limits["host"]["reserveBytes"]:
            raise ProviderConnectionError("Host RAM fell below its reserve.")
        peak = 0
        for key, limit in self.limits.get("devices", {}).items():
            gpu = devices.get(key)
            if gpu is None:
                raise ProviderConnectionError("GPU memory telemetry was lost.")
            if gpu.memory.free < limit["reserveBytes"]:
                raise ProviderConnectionError("GPU memory fell below its reserve.")
            if self.monitor_activity:
                if gpu.busy is None:
                    raise ProviderConnectionError("GPU activity telemetry was lost.")
                peak = max(peak, gpu.busy)
            if self.threshold is not None and gpu.busy is not None:
                previous = self.consecutive.get(key, 0)
                self.consecutive[key] = previous + 1 if gpu.busy > self.threshold else 0
                if self.consecutive[key] >= (1 if startup else 3):
                    raise ProviderConnectionError(f"GPU activity exceeded {self.threshold}%.")
        if self.target is not None and self.duty is not None and not startup:
            # Avoid increasing duty while the server is idle. Back off faster
            # than recovery, with a small dead band for noisy device samples.
            error = peak - self.target
            if self.balance:
                # Prefer CPU work only with spare host capacity. A busy host
                # withdraws the preference even if the GPU is over target.
                headroom = ram.free - self.limits["host"]["reserveBytes"]
                if cpu_busy is None or not 0 <= cpu_busy <= 100:
                    self.cpu_cost = 100
                elif cpu_busy >= 85 or headroom < MIN_STORE:
                    self.cpu_cost = 150
                elif cpu_busy >= 65:
                    self.cpu_cost = 100
                elif error > 2:
                    self.cpu_cost = max(85, self.cpu_cost - 5)
                else:
                    self.cpu_cost += max(-5, min(5, 100 - self.cpu_cost))
            if error > 2:
                self.duty = max(1, self.duty - min(20, (error + 1) // 2))
            elif error < -2 and peak > 0:
                self.duty = min(100, self.duty + min(5, -error // 2))
