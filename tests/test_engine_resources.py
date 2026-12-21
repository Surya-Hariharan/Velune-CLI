"""Synthetic hardware only. No driver, native engine or Ollama daemon required."""

from types import SimpleNamespace

import pytest

from velune.core.errors.provider import ProviderConnectionError
from velune.providers import engine_resources as r

GIB = 1024**3
RAM = r.Memory(16 * GIB, 8 * GIB)


def gpu(busy=5, total=8, free=7):
    return r.Device(r.Memory(total * GIB, free * GIB), busy)


def test_budgets_scale_with_current_headroom_and_physical_device():
    policy = r.ResourcePolicy(profile="eco")
    small = r.plan(policy, RAM, {"a": gpu()})
    large = r.plan(
        policy,
        r.Memory(128 * GIB, 112 * GIB),
        {"a": gpu(total=24, free=21), "b": gpu(total=48, free=44)},
    )
    assert small["host"]["maxBytes"] == 4 * GIB
    assert small["devices"]["a"]["maxBytes"] == 5 * GIB
    assert large["host"]["maxBytes"] == 80 * GIB
    assert large["devices"]["a"]["maxBytes"] == 15 * GIB
    assert large["devices"]["b"]["maxBytes"] == 32 * GIB


def test_manual_caps_only_tighten_current_headroom():
    policy = r.ResourcePolicy(ram_limit_mib=3072, vram_limit_mib=4608, vram_reserve_mib=2048)
    limits = r.plan(policy, RAM, {"a": gpu(), "b": gpu(free=3)})
    assert limits["host"]["maxBytes"] == 3 * GIB
    assert limits["devices"]["a"]["maxBytes"] == 4608 * r.MIB
    assert limits["devices"]["b"]["maxBytes"] == GIB
    with pytest.raises(ProviderConnectionError, match="512 MiB"):
        r.plan(policy, RAM, {"a": gpu(free=2)})


@pytest.mark.parametrize("kind", ["integrated_gpu", "cpu"])
def test_shared_memory_uses_one_budget(kind):
    limits = r.plan(r.ResourcePolicy(), RAM, {})
    assert set(limits) == {"host"}
    hw = {
        "host_ram": {"store": {"configured_limit": limits["host"]}},
        "device_memory": [],
        "physical_devices": [{"id": "a", "kind": kind}],
    }
    r.verify(limits, hw, require_busy=False)
    with pytest.raises(ProviderConnectionError):
        r.verify(limits, hw, require_busy=True)


def test_manual_discrete_limit_and_relaxed_reserve():
    limits = r.plan(r.ResourcePolicy(vram_limit_mib=4096, vram_reserve_mib=512), RAM, {})
    store = {"configured_limit": dict(limits["vram"])}
    hw = {
        "host_ram": {"store": {"configured_limit": limits["host"]}},
        "device_memory": [{"physical_device_id": "a", "store": store}],
        "physical_devices": [{"id": "a", "kind": "gpu"}],
    }
    r.verify(limits, hw, require_busy=False)
    store["configured_limit"]["reserveBytes"] = 0
    with pytest.raises(ProviderConnectionError):
        r.verify(limits, hw, require_busy=False)


def test_guard_counts_per_gpu_and_resets_after_a_spike():
    policy = r.ResourcePolicy(gpu_busy_percent=50)
    guard = r.PressureGuard(policy, r.plan(policy, RAM, {"a": gpu(), "b": gpu()}))
    for a, b in [(80, 10), (80, 10), (10, 80), (80, 10), (80, 10)]:
        guard.check(RAM, {"a": gpu(a), "b": gpu(b)})
    with pytest.raises(ProviderConnectionError, match="50%"):
        guard.check(RAM, {"a": gpu(80), "b": gpu()})


def test_guard_refuses_busy_startup_and_missing_or_low_memory():
    policy = r.ResourcePolicy(gpu_busy_percent=50)
    guard = r.PressureGuard(policy, r.plan(policy, RAM, {"a": gpu()}))
    for ram, devices in [
        (RAM, {"a": gpu(51)}),
        (RAM, {}),
        (RAM, {"a": gpu(free=1)}),
        (r.Memory(RAM.total, 0), {"a": gpu()}),
    ]:
        with pytest.raises(ProviderConnectionError):
            guard.check(ram, devices, startup=True)


def test_nvml_uuid_mapping_and_shutdown(monkeypatch):
    closed = []
    fake = SimpleNamespace(
        nvmlInit=lambda: None,
        nvmlShutdown=lambda: closed.append(True),
        nvmlDeviceGetCount=lambda: 1,
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetUUID=lambda _: b"GPU-00000000-1111-2222-3333-444444444444",
        nvmlDeviceGetMemoryInfo=lambda _: r.Memory(8 * GIB, 7 * GIB),
        nvmlDeviceGetUtilizationRates=lambda _: SimpleNamespace(gpu=13),
    )
    monkeypatch.setattr(r.importlib, "import_module", lambda _: fake)
    assert r.sample_gpus(require_busy=True) == {"uuid:00000000111122223333444444444444": gpu(13)}
    assert closed == [True]
    fake.nvmlDeviceGetCount = lambda: 0
    with pytest.raises(ProviderConnectionError):
        r.sample_gpus(require_busy=True)
    assert closed == [True, True]


def test_profile_only_tightens_provider_concurrency():
    assert r.ResourcePolicy(profile="eco").concurrency(16) == 1
    assert r.ResourcePolicy().concurrency(16) == 2
    assert r.ResourcePolicy(profile="performance").concurrency(16) == 16
    assert r.ResourcePolicy(max_concurrent_requests=10).concurrency(3) == 3


def test_feedback_backs_off_and_recovers_without_relaxing_cutoff():
    policy = r.ResourcePolicy(gpu_target_percent=40, gpu_busy_percent=60)
    guard = r.PressureGuard(policy, r.plan(policy, RAM, {"a": gpu(), "b": gpu()}))
    for activity, duty in [(0, 40), (41, 40), (70, 25), (35, 27), (1, 32), (0, 32)]:
        guard.check(RAM, {"a": gpu(0), "b": gpu(activity)})
        assert guard.duty == duty
    for _ in range(2):
        guard.check(RAM, {"a": gpu(100), "b": gpu(0)})
    assert guard.duty == 1
    with pytest.raises(ProviderConnectionError, match="60%"):
        guard.check(RAM, {"a": gpu(100), "b": gpu(0)})


def test_target_requires_monitoring_and_room_below_cutoff():
    with pytest.raises(ValueError, match="below"):
        r.ResourcePolicy(gpu_target_percent=50, gpu_busy_percent=50)
    with pytest.raises(ProviderConnectionError, match="unavailable"):
        r.plan(r.ResourcePolicy(gpu_target_percent=40), RAM, {})


def test_expert_price_responds_to_gpu_cpu_and_ram_pressure():
    policy = r.ResourcePolicy(gpu_target_percent=40, expert_balance=True)
    guard = r.PressureGuard(policy, r.plan(policy, RAM, {"a": gpu()}))
    assert guard.feedback() == bytes([40, 100])
    for _ in range(6):
        guard.check(RAM, {"a": gpu(60)}, cpu_busy=30)
    assert guard.feedback()[1] == 85
    guard.check(RAM, {"a": gpu(40)}, cpu_busy=25)
    assert guard.feedback()[1] == 90
    guard.check(RAM, {"a": gpu(95)}, cpu_busy=90)
    assert guard.feedback()[1] == 150
    guard.check(RAM, {"a": gpu(95)}, cpu_busy=None)
    assert guard.feedback()[1] == 100
    low = r.Memory(RAM.total, guard.limits["host"]["reserveBytes"] + r.MIB)
    guard.check(low, {"a": gpu(75)}, cpu_busy=10)
    assert guard.feedback()[1] == 150


def test_balancing_requires_target_and_preserves_legacy_duty():
    with pytest.raises(ValueError, match="GPU target"):
        r.ResourcePolicy(expert_balance=True)
    guard = r.PressureGuard(r.ResourcePolicy(gpu_target_percent=40), {})
    assert guard.feedback() == bytes([40])
    assert r.PressureGuard(r.ResourcePolicy(), {}).feedback() == b""


def test_energy_counter_requires_consistent_devices_and_valid_tokens():
    def devices(a, b):
        return {"a": r.Device(RAM, None, a), "b": r.Device(RAM, None, b)}

    start = devices(1000, 2000)
    end = devices(3000, 4000)
    assert r.energy_delta(start, end, 8) == {
        "gpu_window_joules": 4.0,
        "gpu_window_joules_per_output_token": 0.5,
    }
    for incorrect in [devices(None, 4000), devices(900, 4000), {}, start]:
        assert not r.energy_delta(start, incorrect, 8)
    assert not r.energy_delta(start, end, 0)


def test_feedback_stays_within_bounds_under_persistent_load():
    policy = r.ResourcePolicy(gpu_target_percent=40)
    guard = r.PressureGuard(policy, r.plan(policy, RAM, {"a": gpu()}))
    for _ in range(30):
        guard.check(RAM, {"a": gpu(10)})
    assert guard.duty == 100
    for _ in range(30):
        guard.check(RAM, {"a": gpu(100)})
    assert guard.duty == 1
    assert not guard.busy


@pytest.mark.parametrize(
    "content",
    [
        '{"gpu_busy_percent":101}',
        '{"ram_limit_mib":511}',
        '{"vram_limit_mb":4096}',
        '{"strict":"false"}',
    ],
)
def test_malformed_policy_never_reverts_to_defaults(tmp_path, content):
    (tmp_path / "resources.json").write_text(content)
    with pytest.raises(ProviderConnectionError):
        r.ResourcePolicy.read(tmp_path)


def test_resources_preview_and_save_without_launching(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from velune.cli.commands.models import models_cmd
    from velune.providers import engine_manager

    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(r, "host_memory", lambda: RAM)
    monkeypatch.setattr(r, "sample_gpus", lambda **_: {"a": gpu()})
    monkeypatch.setattr(engine_manager, "_start", lambda *_: pytest.fail("engine launched"))
    runner = CliRunner()
    args = ["resources", "--profile", "eco", "--gpu-busy-percent", "50", "--ram-limit-mib", "3072"]
    preview = runner.invoke(models_cmd, args)
    assert preview.exit_code == 0, preview.output
    assert "3,072 MiB" in preview.output
    assert not (tmp_path / "resources.json").exists()
    saved = runner.invoke(models_cmd, [*args, "--save"])
    assert saved.exit_code == 0, saved.output
    assert r.ResourcePolicy.read(tmp_path) == r.ResourcePolicy(
        profile="eco", gpu_busy_percent=50, ram_limit_mib=3072
    )
    assert runner.invoke(models_cmd, ["resources", "--idle-minutes", "1", "--save"]).exit_code == 0
    assert r.ResourcePolicy.read(tmp_path).ram_limit_mib == 3072
    flags = ["--gpu-target-percent", "40", "--expert-balance", "--measure-energy"]
    saved = runner.invoke(models_cmd, ["resources", *flags, "--save"])
    assert saved.exit_code == 0, saved.output
    policy = r.ResourcePolicy.read(tmp_path)
    assert policy.expert_balance and policy.measure_energy
    assert policy.gpu_target_percent == 40
