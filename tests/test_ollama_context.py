"""The context window Velune runs Ollama models with."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from velune.cli.handlers.tool_chat import _max_result_chars, sync_context_window
from velune.cli.modes import SessionMode
from velune.context.budget import ContextBudget
from velune.core.types.inference import InferenceRequest
from velune.core.types.model import ModelDescriptor
from velune.providers import ollama_context
from velune.providers.adapters.ollama import OllamaProvider
from velune.providers.ollama_context import choose_window, context_bytes

GIB = 1024**3


def _show(layers, heads, kv, width, trained, parameters="") -> dict:
    return {
        "parameters": parameters,
        "model_info": {
            "general.architecture": "x",
            "x.block_count": layers,
            "x.attention.head_count": heads,
            "x.attention.head_count_kv": kv,
            "x.embedding_length": width * heads,
            "x.context_length": trained,
        },
    }


def _gpu(gb: float, kind: str = "nvidia") -> dict:
    return {"has_gpu": True, "gpu_type": kind, "vram_total_gb": gb}


NO_GPU = {"has_gpu": False, "gpu_type": None, "vram_total_gb": None}
QWEN = _show(28, 28, 4, 128, 32_768)
MISTRAL = _show(32, 32, 8, 128, 32_768)
PHI3 = _show(32, 32, 32, 96, 131_072)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("OLLAMA_CONTEXT_LENGTH", raising=False)
    monkeypatch.setattr(ollama_context, "_windows", {})


@pytest.mark.parametrize(
    ("show", "size_gb", "window"),
    # Each was loaded on an RTX 4060 (8 GB) at this size and ran fully on the GPU.
    [(QWEN, 4.36, 24_576), (MISTRAL, 4.07, 12_288), (PHI3, 2.03, 8_192)],
)
def test_the_window_fits_an_8_gb_gpu(show, size_gb, window):
    assert choose_window(show, int(size_gb * GIB), _gpu(8)) == window


def test_more_memory_gives_a_larger_window_up_to_the_cap():
    assert choose_window(MISTRAL, 4 * GIB, _gpu(24)) == 32_768  # all it was trained for
    long = _show(32, 32, 8, 128, 1_000_000)
    assert choose_window(long, 4 * GIB, _gpu(8)) == 16_384
    assert choose_window(long, 4 * GIB, _gpu(16)) == 65_536
    assert choose_window(long, 4 * GIB, _gpu(80)) == 131_072


def test_never_more_than_the_model_was_trained_for():
    small = _show(22, 32, 4, 64, 2_048)
    assert choose_window(small, GIB, _gpu(24)) == 2_048
    assert choose_window(small, GIB, NO_GPU, 16 * GIB) == 2_048


@pytest.mark.parametrize("gpu", [NO_GPU, None, {"has_gpu": True, "gpu_type": "amd"}])
def test_without_a_known_gpu_the_floor_is_used(gpu):
    assert choose_window(QWEN, 4 * GIB, gpu, 16 * GIB) == 8_192


def test_a_model_larger_than_the_gpu_still_gets_room_for_the_tools():
    assert choose_window(MISTRAL, 9 * GIB, _gpu(8), 32 * GIB) == 8_192


def test_a_machine_with_too_little_memory_gets_the_small_window():
    assert choose_window(MISTRAL, 5 * GIB, NO_GPU, 8 * GIB) == 4_096


def test_a_modelfile_setting_wins_then_the_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_CONTEXT_LENGTH", "20000")
    assert choose_window(QWEN, 4 * GIB, _gpu(8)) == 20_000
    own = _show(28, 28, 4, 128, 32_768, parameters='stop "x"\nnum_ctx    2048')
    assert choose_window(own, 4 * GIB, _gpu(8)) == 2_048
    monkeypatch.setenv("OLLAMA_CONTEXT_LENGTH", "nonsense")
    assert choose_window(QWEN, int(4.36 * GIB), _gpu(8)) == 24_576


def test_memory_per_token():
    assert context_bytes(QWEN["model_info"], 1_000) == 28 * 4 * 128 * 4 * 1_000
    per_layer = _show(3, [8, 8, 8], [8, 0, 4], 64, 8_192)
    per_layer["model_info"]["x.attention.key_length"] = 64
    assert context_bytes(per_layer["model_info"], 1) == 12 * 64 * 4
    assert context_bytes({"general.architecture": "x"}, 1) is None


def test_sliding_window_layers_do_not_grow_with_the_window():
    show = _show(4, 8, 8, 64, 1_000_000)
    info = show["model_info"]
    info["x.attention.sliding_window"] = 1_024
    info["x.attention.sliding_window_pattern"] = [True, True, True, False]
    per_layer = 8 * 64 * 4
    assert context_bytes(info, 32_768) == per_layer * (32_768 + 3 * (1_024 + 512))
    assert context_bytes(info, 1_000) == per_layer * 4 * 1_000
    info |= {"x.loop.start": 2, "x.loop.end": 4, "x.loop.count": 3}
    assert context_bytes(info, 1_000) == per_layer * 8 * 1_000
    info["x.attention.sliding_window_pattern"] = []  # Ollama may leave long lists out
    assert context_bytes(info, 32_768) == per_layer * 8 * 32_768


# ── The adapter sends it ────────────────────────────────────────────────────


def _provider(show_status: int = 200):
    chats: list[dict] = []

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "m:latest", "size": int(4.36 * GIB)}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(show_status, json=QWEN)
        chats.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "ok"}, "done": True})

    p = OllamaProvider(base_url="http://localhost:1")
    p.client = httpx.AsyncClient(
        base_url="http://localhost:1", transport=httpx.MockTransport(serve)
    )
    return p, chats


async def test_every_request_asks_for_the_same_window(monkeypatch):
    monkeypatch.setattr(ollama_context, "_hardware", lambda _url: (_gpu(8), 16 * GIB))
    p, chats = _provider()
    request = InferenceRequest(model_id="m", messages=[{"role": "user", "content": "hi"}])
    await p.infer(request)
    _ = [c async for c in p.stream(request)]
    assert [c["options"]["num_ctx"] for c in chats] == [24_576, 24_576]
    listed = await p.list_models()
    assert listed[0].context_length == 24_576


async def test_a_failed_lookup_does_not_stop_the_chat():
    p, chats = _provider(show_status=500)
    request = InferenceRequest(model_id="m", messages=[{"role": "user", "content": "hi"}])
    assert (await p.infer(request)).content == "ok"
    assert "num_ctx" not in chats[0]["options"]


def test_hardware_is_unknown_for_a_remote_server():
    assert ollama_context._hardware("http://192.168.1.20:11434") == (None, None)


# ── What Velune budgets for ─────────────────────────────────────────────────


def _model(window: int, local: bool = True) -> ModelDescriptor:
    return ModelDescriptor(
        model_id="m",
        provider_id="ollama",
        display_name="m",
        context_length=window,
        capabilities={},
        is_local=local,
    )


async def test_an_old_saved_window_is_corrected():
    async def window(_model_id):
        return 24_576

    model = _model(4_096)
    repl = SimpleNamespace(_context_tracker=SimpleNamespace(max_tokens=4_096), active_model=model)
    await sync_context_window(repl, model, SimpleNamespace(context_window=window))
    assert model.context_length == repl._context_tracker.max_tokens == 24_576

    async def broken(_model_id):
        raise RuntimeError("down")

    await sync_context_window(repl, model, SimpleNamespace(context_window=broken))
    assert model.context_length == 24_576


@pytest.mark.parametrize("window", [4_096, 8_192, 12_288, 16_384, 32_768])
@pytest.mark.parametrize("mode", [SessionMode.NORMAL, SessionMode.GODLY])
def test_prompt_reply_and_tools_fit_together(window, mode):
    budget = ContextBudget.for_chat(mode, window, reserved_tokens=3_100)
    assert budget.total_tokens + min(3_100, window // 3) <= window
    assert budget.output_reservation >= 512


def test_normal_mode_uses_the_whole_window_of_a_local_model_only():
    local = ContextBudget.for_chat(SessionMode.NORMAL, 32_768, local=True)
    cloud = ContextBudget.for_chat(SessionMode.NORMAL, 200_000)
    fast = ContextBudget.for_chat(SessionMode.OPTIMUS, 32_768, local=True)
    assert (local.total_tokens, cloud.total_tokens, fast.total_tokens) == (32_768, 16_384, 4_096)


def test_tool_results_shrink_with_a_small_window():
    assert _max_result_chars(_model(8_192)) == 4_096
    assert _max_result_chars(_model(32_768)) == 16_000
    assert _max_result_chars(_model(8_192, local=False)) == 16_000


def test_tool_definitions_never_leave_a_tiny_window_without_room():
    from velune.cli.modes import SessionMode
    from velune.context.budget import ContextBudget

    for window in (1_024, 1_200, 8_192):
        budget = ContextBudget.for_chat(SessionMode.NORMAL, window, reserved_tokens=5_000)
        assert budget.usable_tokens > 0, window
