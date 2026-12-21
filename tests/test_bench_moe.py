"""Exercise the one-pair comparison with fake HTTP and GPU counters only."""

import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from scripts import bench_moe as bench
from velune.providers import engine_resources as r


@pytest.fixture
def policy(monkeypatch):
    ram = r.Memory(16000 * r.MIB, 8000 * r.MIB)
    monkeypatch.setattr(r, "host_memory", lambda: ram)
    monkeypatch.setattr(r, "sample_gpus", lambda **_: gpu(1000))
    return r.ResourcePolicy(
        gpu_target_percent=40,
        gpu_busy_percent=90,
        ram_limit_mib=3000,
        ram_reserve_mib=4000,
        vram_limit_mib=4500,
        vram_reserve_mib=2000,
        expert_balance=True,
    )


def gpu(energy, free=7000):
    return {"test": r.Device(r.Memory(8000 * r.MIB, free * r.MIB), 20, energy)}


async def test_pair_uses_same_prompt_and_one_request_each(monkeypatch, policy, tmp_path):
    calls = []
    readings = iter([gpu(1000), gpu(5000), gpu(6000), gpu(8000)])
    monkeypatch.setattr(bench, "snapshot", lambda: next(readings))
    monkeypatch.setattr(r.ResourcePolicy, "read", lambda _: policy)

    def reply(request):
        import json

        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "test", "digest": "abc"}]})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        calls.append((path, json.loads(request.content)))
        if path == "/api/chat":
            return httpx.Response(200, json={"eval_count": 4, "message": {"content": "1 2"}})
        assert request.headers["Authorization"] == "Bearer local"
        return httpx.Response(
            200,
            json={"usage": {"completion_tokens": 4}, "choices": [{"message": {"content": "1 2"}}]},
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(reply), **kw)
    )
    connection = bench.manager.EngineConnection("http://127.0.0.1:1234", "local")
    monkeypatch.setattr(bench.manager, "ensure_running", AsyncMock(return_value=connection))
    stop = Mock()
    monkeypatch.setattr(bench.manager, "stop", stop)
    models = AsyncMock()
    models.__aenter__.return_value.model_for_file.return_value = (
        SimpleNamespace(model_id="local"),
        None,
    )
    monkeypatch.setattr(bench, "EngineModels", lambda _: models)
    result = await bench.pair("test", tmp_path / "weights", ("old", "abc"), policy)
    assert [path for path, _ in calls] == ["/api/chat", "/v1/chat/completions"]
    assert calls[0][1]["keep_alive"] == 0
    assert calls[0][1]["messages"] == calls[1][1]["messages"]
    assert result["activity_reduction_percent"] is None
    assert result["gpu_joules_per_token_reduction_percent"] == 50
    stop.assert_called_once()


async def test_pressure_cancels_pending_request(monkeypatch, policy):
    readings = iter([gpu(1000), gpu(1100, free=1900)])
    monkeypatch.setattr(bench, "snapshot", lambda: next(readings))
    cancelled = asyncio.Event()

    async def pending(*args, **kwargs):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    with pytest.raises(r.ProviderConnectionError, match="reserve"):
        await bench.measure(SimpleNamespace(post=pending), "/api/chat", {}, policy)
    assert cancelled.is_set()


def test_relative_change_and_throughput():
    results = bench.comparison(
        {"mean_busy_percent": 80, "tokens_per_second": 30, "output": "1"},
        {"mean_busy_percent": 40, "tokens_per_second": 27, "output": "2"},
    )
    assert results["activity_reduction_percent"] == 50
    assert results["throughput_retained_percent"] == 90
    assert results["gpu_joules_per_token_reduction_percent"] is None
    assert not results["same_output"]


@pytest.mark.parametrize("other_weight", [True, False])
async def test_current_tag_requires_same_model_layer(tmp_path, monkeypatch, other_weight):
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    (blobs / "sha256-first").write_bytes(b"GGUF")
    monkeypatch.setattr(bench, "is_moe_file", lambda _: True)
    for folder, registry, weight in [
        ("manifests", "registry.ollama.ai", "first"),
        ("manifests-v2", "ollama.com", "other" if other_weight else "first"),
    ]:
        tag = tmp_path / folder / registry / "library" / "tiny" / "8b"
        tag.parent.mkdir(parents=True)
        tag.write_text(
            json.dumps(
                {
                    "source": folder,
                    "layers": [
                        {
                            "mediaType": "application/vnd.ollama.image.model",
                            "digest": f"sha256:{weight}",
                            "size": 4,
                        }
                    ],
                }
            )
        )
    current = hashlib.sha256(tag.read_bytes()).hexdigest()
    name, path, digests = bench.smallest(tmp_path)
    assert path == blobs / "sha256-first"

    def reply(request):
        assert request.method == "GET"
        tags = [{"name": name, "digest": "sha256:" + current}]
        return httpx.Response(200, json={"models": tags if request.url.path == "/api/tags" else []})

    async with httpx.AsyncClient(
        base_url="http://localhost", transport=httpx.MockTransport(reply)
    ) as client:
        if other_weight:
            with pytest.raises(ValueError, match="disagree"):
                await bench.check_ollama(client, name, digests)
        else:
            assert len(digests) == 2
            await bench.check_ollama(client, name, digests)
