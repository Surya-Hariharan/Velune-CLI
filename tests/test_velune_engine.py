"""The engine must stay private to Velune and never outlive it."""

from __future__ import annotations

import json
import sys

import httpx
import psutil
import pytest

from velune.core.errors.provider import ProviderConnectionError
from velune.providers import engine_manager
from velune.providers.adapters.velune_engine import VeluneEngineProvider
from velune.providers.discovery.velune_engine import VeluneEngineDiscovery
from velune.providers.retrying import RetryingProvider

# Stands in for the engine: same ready line, token check and shutdown command.
FAKE_ENGINE = """
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer

limits = {}
for arg in sys.argv[2:]:
    if arg.startswith("--memory-limits-config="):
        with open(arg.split("=", 1)[1]) as f:
            limits = json.load(f)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        allowed = self.headers.get("Authorization") == "Bearer " + os.environ["VELUNE_ENGINE_TOKEN"]
        moe = {"architecture": "mixtureOfExperts"}
        models = {
            "/api/v1/hardware": {
                "host_ram": {"store": {"configured_limit": limits.get("host")}},
                "physical_devices": [{"kind": "gpu", "id": "test-gpu"}],
                "device_memory": [{"physical_device_id": "test-gpu", "store": {
                    "configured_limit": limits.get("devices", {}).get("test-gpu")
                }}],
                "args": sys.argv[2:],
            },
            "/v1/models": {"data": [
                {"id": "hf:a/b", "name": "B", "context_length": 65536},
                {"id": "hf:a/dense", "name": "Dense", "context_length": 65536},
            ]},
            "/api/v1/explore": {"models": [{"id": "hf:a/b", "parameterization": moe}]},
            "/api/v1/local-models": {"models": []},
        }
        body = models.get(self.path, {}) if allowed else {}
        data = json.dumps(body).encode()
        self.send_response(200 if allowed else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *args):
        pass

# HTTPServer resolves its FQDN at bind time. The fixture only needs a numeric
# loopback address and a port, even on workers with slow DNS.
server = TCPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
with open(sys.argv[1], "w") as handle:
    json.dump(dict(os.environ), handle)
print("starting up")
print("VELUNE_ENGINE_READY " + json.dumps({"origin": ORIGIN % server.server_address[1]}), flush=True)
sys.stdin.readline()
"""


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """Install the stand-in engine; returns a function that sets the address it reports."""
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(engine_manager, "installation_issue", lambda: None)
    script = tmp_path / "fake_engine.py"

    def install(origin: str = "http://127.0.0.1:%d") -> None:
        script.write_text(FAKE_ENGINE.replace("ORIGIN", repr(origin)), encoding="utf-8")

    install()
    monkeypatch.setattr(
        engine_manager,
        "_command",
        lambda home: [sys.executable, str(script), str(home / "env.json")],
    )
    yield install
    engine_manager.stop()


async def test_engine_needs_its_token_and_stops_on_request(engine):
    connection = await engine_manager.ensure_running()
    assert connection.origin.startswith("http://127.0.0.1:")
    assert await engine_manager.ensure_running() is connection
    assert httpx.get(connection.origin, trust_env=False).status_code == 401
    assert (
        httpx.get(connection.origin, headers=connection.headers, trust_env=False).status_code == 200
    )

    pid = engine_manager._running.process.pid
    assert engine_manager.stop() is True
    assert not psutil.pid_exists(pid)
    assert engine_manager.stop() is False


async def test_resource_policy_reaches_server_before_startup(engine, tmp_path, monkeypatch):
    from velune.providers import engine_resources as r

    ram = r.Memory(16 << 30, 8 << 30)
    gpu = r.Device(r.Memory(8 << 30, 7 << 30), 10)
    monkeypatch.setattr(r, "host_memory", lambda: ram)
    monkeypatch.setattr(r, "sample_gpus", lambda **_: {"test-gpu": gpu})
    policy = tmp_path / "resources.json"
    policy.write_text('{"profile":"eco","idle_minutes":1,"gpu_busy_percent":50}')
    connection = await engine_manager.ensure_running()
    data = httpx.get(
        connection.origin + "/api/v1/hardware", headers=connection.headers, trust_env=False
    ).json()
    assert "--model-idle-timeout-minutes=1" in data["args"]
    assert data["host_ram"]["store"]["configured_limit"]["maxBytes"] == 4 << 30
    assert data["device_memory"][0]["store"]["configured_limit"]["maxBytes"] == 5 << 30
    assert list(tmp_path.glob("tmp*.json")) == []
    policy.write_text('{"profile":"performance"}')
    with pytest.raises(ProviderConnectionError, match="settings changed"):
        await engine_manager.ensure_running()


async def test_missing_gpu_budget_stops_unverified_server(engine, tmp_path, monkeypatch):
    from velune.providers import engine_resources as r

    monkeypatch.setattr(r, "host_memory", lambda: r.Memory(16 << 30, 9 << 30))
    monkeypatch.setattr(r, "sample_gpus", lambda **_: {})
    (tmp_path / "resources.json").write_text("{}")
    with pytest.raises(ProviderConnectionError, match="GPU coverage"):
        await engine_manager.ensure_running()
    assert not engine_manager.is_running()


async def test_guard_stops_only_owned_child_and_blocks_retry(engine, tmp_path, monkeypatch):
    import asyncio

    from velune.providers import engine_resources as r

    monkeypatch.setattr(engine_manager, "_resource_failure", None)
    monkeypatch.setattr(r, "host_memory", lambda: r.Memory(16 << 30, 9 << 30))
    devices = {"test-gpu": r.Device(r.Memory(8 << 30, 7 << 30), 10)}
    monkeypatch.setattr(r, "sample_gpus", lambda **_: devices)
    (tmp_path / "resources.json").write_text('{"gpu_busy_percent":50}')
    await engine_manager.ensure_running()
    process = engine_manager._running.process
    devices.clear()
    await asyncio.to_thread(process.wait, timeout=6)
    assert not engine_manager.is_running()
    with pytest.raises(ProviderConnectionError, match="telemetry was lost"):
        await engine_manager.ensure_running()


async def test_new_work_waits_for_activity_to_subside(engine):
    import asyncio

    connection = await engine_manager.ensure_running()
    running = engine_manager._running
    running.busy.set()
    task = asyncio.create_task(engine_manager.ensure_running())
    await asyncio.sleep(0.15)
    assert not task.done()
    running.busy.clear()
    assert await asyncio.wait_for(task, timeout=2) == connection


@pytest.mark.parametrize("balance", [False, True])
async def test_pacing_changes_duty_in_running_child(engine, tmp_path, monkeypatch, balance):
    import asyncio
    from pathlib import Path

    from velune.providers import engine_resources as r

    monkeypatch.setattr("psutil.cpu_percent", lambda interval: 10)
    monkeypatch.setattr(engine_manager, "_require_pacing", lambda **_: None)
    monkeypatch.setattr(r, "host_memory", lambda: r.Memory(16 << 30, 9 << 30))
    devices = {"test-gpu": r.Device(r.Memory(8 << 30, 7 << 30), 0)}
    monkeypatch.setattr(r, "sample_gpus", lambda **_: devices)
    (tmp_path / "resources.json").write_text(
        json.dumps({"gpu_target_percent": 40, "expert_balance": balance})
    )
    await engine_manager.ensure_running()
    path = Path(json.loads((tmp_path / "env.json").read_text())["VELUNE_ROUND_DUTY_FILE"])
    assert path.read_bytes() == (bytes([40, 100]) if balance else bytes([40]))
    devices["test-gpu"] = r.Device(r.Memory(8 << 30, 7 << 30), 80)
    for _ in range(80):
        feedback = path.read_bytes()
        if feedback[0] < 40 and (not balance or feedback[1] < 100):
            break
        await asyncio.sleep(0.05)
    assert feedback[0] < 40
    if balance:
        assert 85 <= feedback[1] < 100
    assert engine_manager.stop()
    for _ in range(30):
        if not path.exists():
            break
        await asyncio.sleep(0.05)
    assert not path.exists()


async def test_old_engine_refuses_target_before_startup(engine, tmp_path, monkeypatch):
    from types import SimpleNamespace

    (tmp_path / "resources.json").write_text('{"gpu_target_percent":40}')
    monkeypatch.setattr(
        engine_manager.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout='{"capabilities":[]}'),
    )
    with pytest.raises(ProviderConnectionError, match="predates GPU pacing"):
        await engine_manager.ensure_running()
    assert not engine_manager.is_running()


def test_pacing_only_binary_rejects_balancing(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        engine_manager.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout='{"capabilities":["round_pacing_v1"]}'),
    )
    with pytest.raises(ProviderConnectionError, match="lacks expert balancing"):
        engine_manager._require_pacing(balance=True)


@pytest.mark.parametrize("streaming", [True, False])
async def test_energy_window_uses_reported_completion_tokens(monkeypatch, streaming):
    from velune.core.types.inference import InferenceRequest
    from velune.providers import engine_resources as r

    readings = iter([1100, 3600])
    times = iter([10.0, 12.0])
    monkeypatch.setattr(r, "perf_counter", lambda: next(times))

    def sample(**kwargs):
        assert kwargs["energy"]
        return {"gpu": r.Device(r.Memory(100, 80), None, next(readings))}

    def reply(request):
        usage = {"total_tokens": 10, "completion_tokens": 5, "prompt_tokens": 5}
        if streaming:
            assert json.loads(request.content)["stream_options"]["include_usage"]
            return httpx.Response(
                200,
                text=(
                    'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
                    + "data: "
                    + json.dumps({"usage": usage, "choices": []})
                    + "\n\ndata: [DONE]\n\n"
                ),
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": usage,
            },
        )

    async def initialized():
        pass

    provider = VeluneEngineProvider()
    monkeypatch.setattr(provider, "initialize", initialized)
    monkeypatch.setattr(engine_manager, "energy_window", r.EnergyWindow)
    monkeypatch.setattr(r, "sample_gpus", sample)
    req = InferenceRequest(model_id="fake", messages=[{"role": "user", "content": "test"}])
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1", transport=httpx.MockTransport(reply)
    ) as client:
        provider.client = client
        if streaming:
            chunks = [chunk async for chunk in provider.stream(req)]
            assert "".join(c.content for c in chunks) == "ok"
            metadata = chunks[-1].metadata
        else:
            response = await provider.infer(req)
            assert response.content == "ok"
            metadata = response.metadata
    assert metadata["gpu_window_joules_per_output_token"] == 0.5
    assert metadata["request_seconds"] == 2.0
    assert metadata["request_output_tokens_per_second"] == 2.5


async def test_engine_never_sees_api_keys_or_trace_settings(engine, tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "NGC_API_KEY", "HF_TOKEN", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        monkeypatch.setenv(name, "private")
    await engine_manager.ensure_running()
    seen = json.loads((tmp_path / "env.json").read_text())
    assert "private" not in seen.values()


async def test_engine_on_another_address_is_refused(engine):
    engine("http://0.0.0.0:%d")
    with pytest.raises(ProviderConnectionError):
        await engine_manager.ensure_running()
    assert not engine_manager.is_running()


async def test_missing_engine_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    with pytest.raises(ProviderConnectionError, match="not installed"):
        await engine_manager.ensure_running()


def test_installation_requires_complete_native_layout(tmp_path, monkeypatch):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    root = tmp_path / "installation"
    for folder in ("bin", "catalog", "runtime"):
        (root / folder).mkdir(parents=True)
    engine_manager._binary().write_bytes(b"binary")
    manifest = root / "installation.json"
    manifest.write_text('{"schemaVersion":1,"nativeBuild":"test"}')
    bundle = root / "catalog" / "model-planner-inputs.bundle"
    assert bundle.name in engine_manager.installation_issue()
    bundle.write_bytes(b"bundle")
    if sys.platform == "win32":
        for name in ("nvrtc64_120_0.dll", "nvrtc-builtins64_129.dll"):
            assert name in engine_manager.installation_issue()
            (root / "runtime" / name).write_bytes(b"runtime")
    assert engine_manager.is_installed()
    for malformed in ("{", "[]", '{"schemaVersion":1,"nativeBuild":" "}'):
        manifest.write_text(malformed)
        assert "installation.json" in engine_manager.installation_issue()


async def test_models_use_the_context_the_engine_serves(engine):
    provider = VeluneEngineProvider()
    models = await provider.list_models()
    assert [(m.model_id, m.context_length, m.is_local) for m in models] == [("hf:a/b", 65536, True)]

    engine_manager.stop()  # a restarted engine has a new port and token
    assert len(await provider.list_models()) == 1
    await provider.shutdown()


async def test_discovery_uses_the_last_list_without_starting_the_engine(engine):
    discovery = VeluneEngineDiscovery()
    assert await discovery.discover() == []

    provider = VeluneEngineProvider()
    await provider.list_models()
    await provider.shutdown()
    engine_manager.stop()
    assert [m.model_id for m in await discovery.discover()] == ["hf:a/b"]
    assert discovery.last_error is None
    assert not engine_manager.is_running()


def test_a_large_model_gets_time_to_load():
    assert RetryingProvider(VeluneEngineProvider())._first_chunk_timeout_s == 900.0


def test_experimental_chat_stream_options_are_handled_by_bridge():
    from socketserver import TCPServer
    from threading import Thread

    from engine.tools.chat_server import handler

    seen = []

    class Worker:
        def events(self, body):
            seen.append(json.loads(body))
            yield {"delta": "ok"}
            yield {
                "done": True,
                "finish_reason": "stop",
                "prompt_tokens": 5,
                "completion_tokens": 2,
            }

    request = {
        "model": "test",
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0.3,
        "top_p": 0.9,
        "stop": ["END"],
        "stream": True,
    }
    with TCPServer(("127.0.0.1", 0), handler(Worker(), b"test", "test")) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
            with httpx.Client(headers={"Authorization": "Bearer test"}, trust_env=False) as client:
                for enabled in (True, False):
                    body = {**request, "stream_options": {"include_usage": enabled}}
                    response = client.post(url, json=body)
                    assert response.status_code == 200
                    events = [
                        line[6:] for line in response.iter_lines() if line.startswith("data: ")
                    ]
                    assert events[-1] == "[DONE]"
                    chunks = [json.loads(event) for event in events[:-1]]
                    if enabled:
                        usage = chunks.pop()
                        assert usage["choices"] == []
                        assert usage["usage"] == {
                            "prompt_tokens": 5,
                            "completion_tokens": 2,
                            "total_tokens": 7,
                        }
                    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
                    assert seen[-1] == {
                        k: v for k, v in request.items() if k not in ("model", "stream")
                    }
                for options in ({"include_usage": "true"}, {"unknown": True}, None):
                    body = {**request, "stream_options": options}
                    assert client.post(url, json=body).status_code == 400
                assert len(seen) == 2
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("switch", ["--gpu-graph", "--gpu-guard"])
def test_chat_bridge_laptop_refuses_disabled_guard(monkeypatch, capsys, switch):
    from engine.tools import chat_server

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chat_server",
            "--engine",
            "unused",
            "--model",
            "unused",
            "--profile",
            "laptop",
            switch,
            "off",
        ],
    )
    with pytest.raises(SystemExit) as error:
        chat_server.main()
    assert error.value.code == 2
    assert "requires GPU graph and guard" in capsys.readouterr().err
