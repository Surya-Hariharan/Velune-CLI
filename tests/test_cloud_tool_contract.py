"""Every cloud provider can read a tool call, edit a file, and finish the turn.

Each case runs the real agent loop, permission gate and filesystem tools against
an in-process fake of that vendor's wire format. The fake asks for a file write,
then the test checks both the file on disk and that the follow-up request is one
the vendor would accept. No network: these prove Velune's side of the protocol,
not the vendor's.
"""

from __future__ import annotations

import asyncio
import importlib
import json

import httpx
import pytest

from tests._fs_registry import gated_ctx, production_registry
from tests.http_fakes import install_mock_transport, isolate_keystore
from velune.core.types.inference import InferenceRequest
from velune.orchestration.tool_loop import ToolLoopRunner
from velune.providers.catalog import list_cloud_providers_alphabetical
from velune.providers.discovery.scanner import ModelDiscoveryScanner
from velune.providers.retrying import RetryingProvider

_ARGS = json.dumps({"file_path": "note.txt", "content": "written by the model"})


def _sse(*events: dict | str) -> httpx.Response:
    lines = [f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events]
    return httpx.Response(200, text="".join(lines))


# ── Fake vendors: (request body, is this the turn after the tool ran) ────────


def _chat_completions(body: dict, done: bool, extra: dict | None = None) -> httpx.Response:
    call = {"index": 0, "id": "call_1", "function": {"name": "write_file", "arguments": _ARGS}}
    delta = {"content": "done"} if done else {"tool_calls": [call], **(extra or {})}
    return _sse({"choices": [{"delta": delta}]}, "[DONE]")


def _responses(body: dict, done: bool) -> httpx.Response:
    output = (
        [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}]
        if done
        else [
            {"type": "reasoning", "id": "rs_1", "encrypted_content": "opaque"},
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "write_file",
                "arguments": _ARGS,
            },
        ]
    )
    events = [{"type": "response.created"}]
    events += [{"type": "response.output_item.done", "item": item} for item in output]
    if done:
        events.append({"type": "response.output_text.delta", "delta": "done"})
    events.append({"type": "response.completed", "response": {"status": "completed"}})
    return _sse(*events)


def _anthropic(body: dict, done: bool) -> httpx.Response:
    def block(index, start, *deltas):
        yield {"type": "content_block_start", "index": index, "content_block": start}
        for delta in deltas:
            yield {"type": "content_block_delta", "index": index, "delta": delta}

    if done:
        events = [
            *block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": "done"}),
        ]
    else:
        events = [
            *block(
                0,
                {"type": "thinking", "thinking": "", "signature": ""},
                {"type": "thinking_delta", "thinking": "plan"},
                {"type": "signature_delta", "signature": "sig"},
            ),
            *block(
                1,
                {"type": "tool_use", "id": "toolu_1", "name": "write_file", "input": {}},
                {"type": "input_json_delta", "partial_json": _ARGS},
            ),
        ]
    return _sse(*events, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}})


def _gemini(body: dict, done: bool) -> httpx.Response:
    part = (
        {"text": "done"}
        if done
        else {
            "functionCall": {"name": "write_file", "args": json.loads(_ARGS)},
            "thoughtSignature": "sig",
        }
    )
    return _sse({"candidates": [{"content": {"parts": [part]}}]})


# ── What each vendor requires of the follow-up request ───────────────────────


def _check_chat_completions(body: dict) -> None:
    assistant, tool = body["messages"][-2:]
    assert assistant["tool_calls"][0]["id"] == tool["tool_call_id"] == "call_1"
    assert not {"provider_state", "is_error"} & (assistant.keys() | tool.keys())


def _check_deepseek(body: dict) -> None:
    _check_chat_completions(body)
    assert body["messages"][-2]["reasoning_content"] == "because"


def _check_openrouter(body: dict) -> None:
    _check_chat_completions(body)
    assert body["messages"][-2]["reasoning_details"] == [{"type": "reasoning.text", "text": "x"}]


def _check_responses(body: dict) -> None:
    assert body["store"] is False
    reasoning, call, result = body["input"][-3:]
    assert reasoning["encrypted_content"] == "opaque"
    assert call["call_id"] == result["call_id"] == "call_1"
    assert body["tools"][0]["type"] == "function" and "name" in body["tools"][0]


def _check_anthropic(body: dict) -> None:
    assistant, results = body["messages"][-2:]
    thinking, use = assistant["content"]
    assert thinking == {"type": "thinking", "thinking": "plan", "signature": "sig"}
    assert use["input"] == json.loads(_ARGS)
    assert results["role"] == "user"
    assert [b["tool_use_id"] for b in results["content"]] == [use["id"]]
    assert not {"temperature", "top_p"} & body.keys()


def _check_gemini(body: dict) -> None:
    model, result = body["contents"][-2:]
    assert model["parts"][0]["thoughtSignature"] == "sig"
    assert result["parts"][0]["functionResponse"]["name"] == "write_file"


def _case(module, cls, model, reply=_chat_completions, check=_check_chat_completions, extra=None):
    return pytest.param(module, cls, model, reply, check, extra, id=f"{module}-{model}")


CASES = [
    _case("openai", "OpenAIProvider", "gpt-4o-mini"),
    _case("openai", "OpenAIProvider", "gpt-6.1-terra", _responses, _check_responses),
    _case("anthropic", "AnthropicProvider", "claude-sonnet-5-6", _anthropic, _check_anthropic),
    _case("google", "GoogleProvider", "gemini-3.8-flash", _gemini, _check_gemini),
    _case("groq", "GroqProvider", "llama-3.3-70b-versatile"),
    _case("xai", "XAIProvider", "grok-4.7"),
    _case("together", "TogetherProvider", "moonshotai/Kimi-K3.1-Pro"),
    _case("fireworks", "FireworksProvider", "accounts/fireworks/models/x"),
    _case("meta", "MetaProvider", "llama"),
    _case("mistral", "MistralProvider", "mistral-large-latest"),
    _case("cohere", "CohereProvider", "command-a-03-2025"),
    _case("huggingface", "HuggingFaceProvider", "Qwen/Qwen3.8-27B"),
    _case("nvidia", "NVIDIAProvider", "meta/llama-3.3-70b-instruct"),
    _case(
        "deepseek",
        "DeepSeekProvider",
        "deepseek-v4-pro",
        check=_check_deepseek,
        extra={"reasoning_content": "because"},
    ),
    _case(
        "openrouter",
        "OpenRouterProvider",
        "google/gemini-3.8-flash",
        check=_check_openrouter,
        extra={"reasoning_details": [{"type": "reasoning.text", "text": "x"}]},
    ),
]


# ── Two calls in one turn: the results have to travel together ───────────────


def _two_anthropic(body: dict, done: bool) -> httpx.Response:
    if done:
        return _anthropic(body, done)
    events = []
    for index, name in enumerate(("one.txt", "two.txt")):
        args = json.dumps({"file_path": name, "content": name})
        start = {"type": "tool_use", "id": f"toolu_{index}", "name": "write_file", "input": {}}
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        delta = {"type": "input_json_delta", "partial_json": args}
        events.append({"type": "content_block_delta", "index": index, "delta": delta})
    return _sse(*events)


def _two_gemini(body: dict, done: bool) -> httpx.Response:
    if done:
        return _gemini(body, done)
    parts = [
        {"functionCall": {"name": "write_file", "args": {"file_path": n, "content": n}}}
        for n in ("one.txt", "two.txt")
    ]
    parts[0]["thoughtSignature"] = "sig"  # only the first call of a step is signed
    return _sse({"candidates": [{"content": {"parts": parts}}]})


@pytest.mark.parametrize(
    "module,cls,model,reply",
    [
        ("anthropic", "AnthropicProvider", "claude-sonnet-5-6", _two_anthropic),
        ("google", "GoogleProvider", "gemini-3.8-flash", _two_gemini),
    ],
)
async def test_two_calls_in_one_turn_return_one_result_message(
    monkeypatch, tmp_path, module, cls, model, reply
):
    bodies, result, workspace = await _run_turn(monkeypatch, tmp_path, module, cls, model, reply)

    assert result.content == "done"
    assert [(workspace / n).read_text() for n in ("one.txt", "two.txt")] == ["one.txt", "two.txt"]
    history = bodies[1].get("messages") or bodies[1]["contents"]
    calls, results = history[-2:]
    assert len(results.get("content") or results["parts"]) == 2
    assert len(calls.get("content") or calls["parts"]) == 2


# ── Behind the registry's retry wrapper, a slow reply is not re-sent ─────────


@pytest.mark.parametrize(
    "module,cls,model,opening",
    [
        ("anthropic", "AnthropicProvider", "claude-sonnet-5-6", {"type": "message_start"}),
        ("openai", "OpenAIProvider", "gpt-6.1-terra", {"type": "response.created"}),
        ("nvidia", "NVIDIAProvider", "m", {"choices": [{"delta": {"reasoning_content": "hm"}}]}),
    ],
)
async def test_a_model_that_works_silently_is_not_timed_out(
    monkeypatch, tmp_path, module, cls, model, opening
):
    isolate_keystore(monkeypatch, tmp_path)

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield f"data: {json.dumps(opening)}\n\n".encode()
            await asyncio.sleep(0.3)
            done = {"type": "response.completed", "response": {}}
            yield f"data: {json.dumps(done)}\n\n".encode()

    requests = install_mock_transport(monkeypatch, lambda _r: httpx.Response(200, stream=Slow()))
    provider_class = getattr(importlib.import_module(f"velune.providers.adapters.{module}"), cls)
    provider = RetryingProvider(provider_class(api_key="k"), first_chunk_timeout_s=0.1)
    request = InferenceRequest(
        model_id=model,
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "f", "parameters": {}}}],
    )

    async for _ in provider.stream(request):
        pass

    assert len(requests) == 1


# ── Every cloud provider in the catalog can have its models listed ───────────


def test_every_cloud_provider_has_a_discoverer():
    listed = {d.provider_id for d in ModelDiscoveryScanner().discoverers}
    cloud = {p.id for p in list_cloud_providers_alphabetical()}

    assert cloud <= listed


async def _approve(*_args) -> bool:
    return True


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "denied"])
@pytest.mark.parametrize("module,cls,model,reply,check,extra", CASES)
async def test_tool_turn_edits_the_file_only_when_approved(
    monkeypatch, tmp_path, module, cls, model, reply, check, extra, approved
):
    bodies, result, workspace = await _run_turn(
        monkeypatch, tmp_path, module, cls, model, reply, extra=extra, approved=approved
    )

    note = workspace / "note.txt"
    if approved:
        assert note.read_text(encoding="utf-8") == "written by the model"
    else:
        assert not note.exists()
    assert result.content == "done"
    assert len(bodies) == 2
    check(bodies[1])


async def _run_turn(monkeypatch, tmp_path, module, cls, model, reply, *, extra=None, approved=True):
    """One agent turn against the fake vendor: (request bodies, result, workspace)."""
    isolate_keystore(monkeypatch, tmp_path / "keys")
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        done = len(bodies) > 1
        if extra is not None:
            return reply(bodies[-1], done, extra)
        return reply(bodies[-1], done)

    install_mock_transport(monkeypatch, handler)
    provider_class = getattr(importlib.import_module(f"velune.providers.adapters.{module}"), cls)
    provider = provider_class(api_key="test-key")
    workspace = tmp_path / "ws"
    workspace.mkdir()

    assert provider.get_capabilities().supports_function_calling
    runner = ToolLoopRunner(
        provider,
        production_registry(workspace),
        approver=_approve if approved else None,
        ctx=gated_ctx(workspace),
    )
    result = await runner.run(
        InferenceRequest(
            model_id=model,
            messages=[
                {"role": "system", "content": "You edit files."},
                {"role": "user", "content": "write the note"},
            ],
        )
    )

    return bodies, result, workspace


@pytest.mark.parametrize(
    "module,cls",
    [
        ("groq", "GroqProvider"),
        ("xai", "XAIProvider"),
        ("openrouter", "OpenRouterProvider"),
        ("meta", "MetaProvider"),
        ("mistral", "MistralProvider"),
        ("deepseek", "DeepSeekProvider"),
        ("cohere", "CohereProvider"),
        ("huggingface", "HuggingFaceProvider"),
    ],
)
def test_openai_key_never_reaches_another_vendor(monkeypatch, tmp_path, module, cls):
    isolate_keystore(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-only")
    provider_class = getattr(importlib.import_module(f"velune.providers.adapters.{module}"), cls)

    assert provider_class()._api_key != "sk-openai-only"
