import asyncio
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.types.inference import InferenceRequest
from velune.providers import engine_manager
from velune.providers import native_engine as native
from velune.providers.discovery.velune_engine import VeluneEngineDiscovery
from velune.providers.registry import ProviderRegistry

pytestmark = pytest.mark.asyncio

SCRIPT = r"""
import json,sys,time
print(json.dumps({"ready":True,"mode":"gpu-graph","context":4096,"device_memory":{"guard_enabled":True},"resources":{"profile":"laptop","load_guard":True,"placement":"gpu","process_budget_bytes":100,"threads":2}}),flush=True)
for line in sys.stdin:
    messages=json.loads(line)["messages"]
    text=messages[-1]["content"]
    if text=="stall":
        time.sleep(30)
    if text=="tool":
        text=json.dumps({"tool_calls":[{"name":"ping","arguments":{}}]})
    print(json.dumps({"delta":text}),flush=True)
    print(json.dumps({"done":True,"finish_reason":"stop","prompt_tokens":3,"completion_tokens":2}),flush=True)
"""


@pytest.fixture
def local(tmp_path, monkeypatch):
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"fake")
    monkeypatch.setenv("VELUNE_NATIVE_ENGINE", sys.executable)
    monkeypatch.setenv("VELUNE_NATIVE_MODEL", str(model))
    monkeypatch.setattr(engine_manager, "engine_home", lambda: tmp_path)
    monkeypatch.setattr(native.OllamaLocationRegistry, "active_stores", lambda self: [])
    monkeypatch.setattr(
        native, "read_gguf_metadata", lambda path: {"architecture": "lfm2moe", "expert_count": 4}
    )
    monkeypatch.setattr(
        native,
        "_launch",
        lambda *args: subprocess.Popen(
            [sys.executable, "-u", "-c", SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ),
    )
    monkeypatch.setattr("velune.providers.registry.disconnected", lambda name: False)
    monkeypatch.setattr(native, "worker", native._Worker())
    yield ProviderRegistry().get("velune-engine")
    native.worker.stop()


def req(model, text, **kwargs):
    return InferenceRequest(
        model_id=model.model_id, messages=[{"role": "user", "content": text}], **kwargs
    )


async def test_discover_stream_and_call(local):
    (model,) = await VeluneEngineDiscovery().discover()
    assert model.context_length == 4096 and not engine_manager.is_running()
    parts = [part async for part in local.stream(req(model, "hello"))]
    assert parts[0].content == "hello" and parts[-1].metadata["usage"]["prompt_tokens"] == 3
    child = native.worker.child
    response = await local.infer(
        req(model, "tool", tools=[{"type": "function", "function": {"name": "ping"}}])
    )
    assert response.tool_calls[0].name == "ping" and response.tokens_used == 5
    assert child is native.worker.child
    assert engine_manager.stop() and child.poll() is not None


@pytest.mark.parametrize("field", ['"load_guard":True,', '"threads":2'])
async def test_rejects_workers_without_laptop_protection(local, monkeypatch, field):
    replacement = "" if "load_guard" in field else '"threads":7'
    monkeypatch.setitem(globals(), "SCRIPT", SCRIPT.replace(field, replacement))
    (model,) = await local.list_models()
    with pytest.raises(ProviderConnectionError, match="guarded laptop"):
        await local.infer(req(model, "hello"))
    assert not engine_manager.is_running()


@pytest.mark.parametrize(
    ("free", "budget", "allowed"),
    [
        (7424, 3584, True),
        (7423, 3584, False),
        (7423, 2688, True),
        (7424, 3585, False),
    ],
)
async def test_portable_budget_checked_before_launch(local, monkeypatch, free, budget, allowed):
    ram = native.engine_resources.Memory(16 << 30, free << 20)
    monkeypatch.setattr(native.engine_resources, "host_memory", lambda: ram)
    launch = Mock(wraps=native._launch)
    monkeypatch.setattr(native, "_launch", launch)
    field = '"process_budget_bytes":'
    monkeypatch.setitem(
        globals(), "SCRIPT", SCRIPT.replace(field + "100", field + str(budget << 20))
    )
    (model,) = await local.list_models()
    if allowed:
        assert (await local.infer(req(model, "ok"))).content == "ok"
    else:
        with pytest.raises(ProviderConnectionError, match="guarded laptop"):
            await local.infer(req(model, "ok"))
        assert not engine_manager.is_running()
    assert launch.call_args.args[-1] == (3584 if free >= 7424 else 2688)


async def test_abort_and_reuse(local):
    (model,) = await local.list_models()
    task = asyncio.create_task(local.infer(req(model, "stall")))

    async def started():
        while not engine_manager.is_running():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(started(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not engine_manager.is_running()
    assert (await local.infer(req(model, "ok"))).content == "ok"


async def test_limits_and_stale_selection(local, tmp_path):
    (model,) = await local.list_models()
    (tmp_path / "tiny.gguf").write_bytes(b"changed")
    with pytest.raises(InferenceError):
        await local.infer(req(model, "hello"))
    (tmp_path / "resources.json").write_text("{}")
    with pytest.raises(ProviderConnectionError):
        await local.initialize()
    assert not engine_manager.is_running()


async def test_connect(local, monkeypatch):
    from velune.cli.handlers.engine_connect import connect_engine

    (model,) = await local.list_models()
    select = AsyncMock(return_value=model.model_id)
    activate = AsyncMock()
    monkeypatch.setattr("velune.cli.interactive.single_select", select)
    monkeypatch.setattr("velune.cli.handlers.model.activate_model", activate)
    registry = Mock()
    repl = SimpleNamespace(_require=lambda *args: registry)
    await connect_engine(repl)
    registry.register.assert_called_once_with(model)
    activate.assert_awaited_once_with(repl, model)
    assert not engine_manager.is_running()


async def test_store_route(local, tmp_path, monkeypatch):
    from velune.providers.engine_select import engine_choice

    path = tmp_path / "blobs" / "sha256-test"
    path.parent.mkdir()
    path.write_bytes(b"fake")
    store = SimpleNamespace(
        root=tmp_path, list_models=lambda: [SimpleNamespace(name="tiny:8b", model_path=path)]
    )
    monkeypatch.setattr(native.OllamaLocationRegistry, "active_stores", lambda self: [store])
    monkeypatch.setattr(native, "ollama_base_url", lambda: "http://localhost:11434")
    model = SimpleNamespace(model_id="tiny:8b")
    assert (await engine_choice(model, path)).model.display_name == "tiny:8b"
    assert not engine_manager.is_running()
    monkeypatch.setattr(native, "ollama_base_url", lambda: "http://remote:11434")
    assert (await engine_choice(model, path)).model is None


@pytest.mark.parametrize("allow", [True, False])
async def test_tool_loop_keeps_permissions(local, allow):
    from velune.orchestration.tool_loop import ToolLoopRunner
    from velune.tools.base.registry import ToolRegistry
    from velune.tools.base.tool import BaseTool, ToolPermission

    executed = Mock()

    class Ping(BaseTool):
        def get_name(self):
            return "ping"

        def get_description(self):
            return "A harmless test stub"

        def get_required_permissions(self):
            return {ToolPermission.FILESYSTEM_READ if allow else ToolPermission.FILESYSTEM_WRITE}

        async def execute(self, **kwargs):
            executed()
            return "pong"

    registry = ToolRegistry()
    registry.register(Ping())
    (model,) = await local.list_models()
    runner = ToolLoopRunner(local, registry, on_event=lambda *args: None)
    result = await runner.run(req(model, "tool"))
    assert result.turns == 2 and len(result.invocations) == 1
    assert executed.call_count == int(allow)
    assert ("pong" if allow else "denied") in result.content


async def test_guard_failure_stops_once(local, monkeypatch):
    (model,) = await local.list_models()
    read = AsyncMock(return_value={"ready": True, "mode": "cpu"})
    monkeypatch.setattr(native, "_read", read)
    with pytest.raises(ProviderConnectionError, match="guarded"):
        await local.infer(req(model, "hello"))
    read.assert_awaited_once()
    assert not engine_manager.is_running()


async def test_bundled_engine_selection(monkeypatch, tmp_path):
    monkeypatch.delenv("VELUNE_NATIVE_ENGINE", raising=False)
    monkeypatch.delenv("VELUNE_ENGINE_DIR", raising=False)
    monkeypatch.setattr(engine_manager, "engine_home", lambda: tmp_path)
    bundled = tmp_path / "velune-engine.exe"
    monkeypatch.setattr(engine_manager, "_bundled_binary", lambda: bundled)
    assert not engine_manager.native_enabled()
    bundled.write_bytes(b"placeholder")
    bundled.chmod(0o755)
    assert engine_manager.native_binary() == bundled
    assert engine_manager.native_enabled() == (sys.platform in ("linux", "win32", "darwin"))
    if engine_manager.native_enabled():
        assert engine_manager.installation_issue() is None
    monkeypatch.setenv("VELUNE_ENGINE_DIR", str(tmp_path))
    assert not engine_manager.native_enabled()
    monkeypatch.delenv("VELUNE_ENGINE_DIR")
    (tmp_path / "installation").mkdir()
    assert not engine_manager.native_enabled()
    monkeypatch.setenv("VELUNE_NATIVE_ENGINE", sys.executable)
    assert engine_manager.native_enabled()
    assert str(engine_manager.native_binary()) == sys.executable


async def test_cpu_worker_requires_host_guard(local, monkeypatch):
    script = (
        SCRIPT.replace('"gpu-graph"', '"processor"')
        .replace('{"guard_enabled":True}', "None")
        .replace('"laptop"', '"cpu"')
        .replace('"placement":"gpu"', '"placement":"cpu"')
    )
    monkeypatch.setitem(globals(), "SCRIPT", script)
    (model,) = await local.list_models()
    parts = [part async for part in local.stream(req(model, "hello"))]
    assert parts[-1].metadata["resources"]["placement"] == "cpu"
    await local.shutdown()
    monkeypatch.setitem(
        globals(), "SCRIPT", script.replace('"load_guard":True', '"load_guard":False')
    )
    with pytest.raises(ProviderConnectionError, match="guarded"):
        await local.infer(req(model, "hello"))
