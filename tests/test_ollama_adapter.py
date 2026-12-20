"""The Ollama adapter against a fake server that behaves like a real one.

Found by running Velune against a real Ollama (0.40) and its models:

* phi3:mini has no tool support. Ollama answers ``400 "<model> does not
  support tools"`` to any request carrying tool definitions, so every turn on
  such a model failed — and was retried three times, with no reason shown.
* After a tool ran, the next request sent the assistant's tool calls back with
  ``arguments`` as a JSON string (the OpenAI shape). Ollama requires an object
  and rejects the request ("Value looks like object, but can't find closing
  '}' symbol"), so tool use failed on the step after the first tool call.
* qwen2.5-coder writes its tool call into the reply text instead of the
  tool-call field, so the call never ran and the user saw raw JSON.
"""

from __future__ import annotations

import json

import httpx
import pytest

from velune.core.errors.provider import InvalidRequestError
from velune.core.types.inference import InferenceRequest
from velune.providers.adapters._local_output import parse_text_tool_calls
from velune.providers.adapters.ollama import OllamaProvider, ollama_messages
from velune.providers.retrying import RETRYABLE_EXCEPTIONS

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file",
            "parameters": {"type": "object", "properties": {"file_path": {"type": "string"}}},
        },
    }
]
NO_TOOL_MODELS = {"phi3:mini"}


class FakeOllama:
    """Enough of /api/chat to reproduce the real server's verdicts."""

    def __init__(self, reply: str = "Hello there.", tool_calls: list | None = None) -> None:
        self.reply = reply
        self.tool_calls = tool_calls
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if body.get("tools") and body["model"] in NO_TOOL_MODELS:
            return httpx.Response(
                400,
                json={
                    "error": f"registry.ollama.ai/library/{body['model']} does not support tools"
                },
            )
        for message in body["messages"]:
            for call in message.get("tool_calls") or []:
                if not isinstance(call["function"]["arguments"], dict):
                    return httpx.Response(
                        400,
                        json={
                            "error": "Value looks like object, but can't find closing '}' symbol"
                        },
                    )
        message: dict = {"role": "assistant", "content": self.reply}
        if self.tool_calls:
            message["tool_calls"] = self.tool_calls
        if not body.get("stream"):
            return httpx.Response(
                200, json={"message": message, "done": True, "done_reason": "stop"}
            )
        # Stream the reply a few characters at a time, like the real server.
        lines = []
        text = self.reply
        for i in range(0, len(text), 7):
            lines.append(
                {"message": {"role": "assistant", "content": text[i : i + 7]}, "done": False}
            )
        final: dict = {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
        }
        if self.tool_calls:
            final["message"]["tool_calls"] = self.tool_calls
        lines.append(final)
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))


def provider(fake: FakeOllama) -> OllamaProvider:
    p = OllamaProvider(base_url="http://ollama.test")
    p.client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(fake))
    return p


def request(model: str, *, tools=TOOLS, messages=None) -> InferenceRequest:
    return InferenceRequest(
        model_id=model,
        messages=messages or [{"role": "user", "content": "hi"}],
        tools=tools,
    )


async def collect(p: OllamaProvider, req: InferenceRequest):
    chunks = [c async for c in p.stream(req)]
    text = "".join(c.content for c in chunks)
    calls = [tc for c in chunks for tc in (c.metadata or {}).get("tool_calls", [])]
    return text, calls


# ── Models without tool support ─────────────────────────────────────────────


@pytest.mark.parametrize("streaming", [False, True])
async def test_a_model_without_tool_support_still_answers(streaming):
    fake = FakeOllama(reply="Paris is the capital of France.")
    p = provider(fake)

    if streaming:
        text, _ = await collect(p, request("phi3:mini"))
    else:
        text = (await p.infer(request("phi3:mini"))).content

    assert text == "Paris is the capital of France."
    assert "tools" in fake.requests[0] and "tools" not in fake.requests[1]


async def test_the_no_tools_verdict_is_remembered_for_the_model():
    fake = FakeOllama()
    p = provider(fake)
    await p.infer(request("phi3:mini"))
    await p.infer(request("phi3:mini"))
    await p.infer(request("qwen2.5-coder:7b"))
    assert ["tools" in r for r in fake.requests] == [True, False, False, True]


async def test_other_rejections_are_not_retried_and_carry_ollamas_reason():
    def reject(_request):
        return httpx.Response(400, json={"error": "invalid options: bogus"})

    p = OllamaProvider(base_url="http://ollama.test")
    p.client = httpx.AsyncClient(
        base_url="http://ollama.test", transport=httpx.MockTransport(reject)
    )

    with pytest.raises(InvalidRequestError, match="invalid options: bogus") as excinfo:
        await collect(p, request("qwen2.5-coder:7b"))
    # InvalidRequestError is deliberately outside the retried exceptions.
    assert not isinstance(excinfo.value, RETRYABLE_EXCEPTIONS)


# ── Tool calls sent back to Ollama ─────────────────────────────────────────


def test_tool_call_arguments_are_sent_as_objects():
    history = [
        {"role": "user", "content": "read it"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"file_path": "calc.py"}'},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": "def add(a, b): ...",
            "is_error": False,
        },
    ]
    sent = ollama_messages(history)
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == {"file_path": "calc.py"}
    assert "is_error" not in sent[2]
    # The caller's history is not mutated.
    assert isinstance(history[1]["tool_calls"][0]["function"]["arguments"], str)


async def test_the_turn_after_a_tool_call_is_accepted():
    fake = FakeOllama(reply="divide(4, 0) raises ZeroDivisionError.")
    history = [
        {"role": "user", "content": "read calc.py"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"file_path": "calc.py"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "def divide(a, b): return a / b"},
    ]
    text, _ = await collect(provider(fake), request("qwen2.5-coder:7b", messages=history))
    assert text == "divide(4, 0) raises ZeroDivisionError."


# ── Tool calls written into the reply text ────────────────────────────────


QWEN_TEXT_CALL = (
    "Let's analyze the divide function in calc.py.\n\n"
    '{"name": "read_file", "arguments": {"file_path": "calc.py"}}'
)


@pytest.mark.parametrize("streaming", [False, True])
async def test_a_tool_call_written_as_text_is_run_not_shown(streaming):
    p = provider(FakeOllama(reply=QWEN_TEXT_CALL))

    if streaming:
        text, calls = await collect(p, request("qwen2.5-coder:7b"))
    else:
        response = await p.infer(request("qwen2.5-coder:7b"))
        text, calls = response.content, response.tool_calls or []

    assert [(c.name, c.arguments) for c in calls] == [("read_file", {"file_path": "calc.py"})]
    assert text.strip() == "Let's analyze the divide function in calc.py."
    assert '"name"' not in text


@pytest.mark.parametrize(
    "reply",
    [
        'Use JSON like {"name": "read_file", "arguments": {}} in your config.',  # mid-line
        '{"name": "delete_everything", "arguments": {}}',  # not an offered tool
        '{\n  "name": "Ada",\n  "age": 36\n}',  # ordinary JSON answer
        "```python\nprint('hi')\n```",  # a code block that is not a call
    ],
)
@pytest.mark.parametrize("streaming", [False, True])
async def test_ordinary_text_and_json_are_left_alone(reply, streaming):
    p = provider(FakeOllama(reply=reply))
    if streaming:
        text, calls = await collect(p, request("qwen2.5-coder:7b"))
    else:
        response = await p.infer(request("qwen2.5-coder:7b"))
        text, calls = response.content, response.tool_calls or []
    assert calls == []
    assert text == reply


async def test_structured_tool_calls_are_unchanged():
    native = [{"function": {"name": "read_file", "arguments": {"file_path": "calc.py"}}}]
    p = provider(FakeOllama(reply="", tool_calls=native))
    _, calls = await collect(p, request("mistral:7b"))
    assert [(c.name, c.arguments) for c in calls] == [("read_file", {"file_path": "calc.py"})]


def test_tool_call_tags_and_fences_are_recognised():
    tagged = '<tool_call>\n{"name": "read_file", "arguments": {"file_path": "a.py"}}\n</tool_call>'
    fenced = '```json\n{"name": "read_file", "parameters": {"file_path": "b.py"}}\n```'
    for content, path in ((tagged, "a.py"), (fenced, "b.py")):
        parsed = parse_text_tool_calls(content, TOOLS)
        assert parsed is not None
        calls, remaining = parsed
        assert calls[0].arguments == {"file_path": path}
        assert remaining == ""


async def test_a_model_without_tools_is_told_it_has_none():
    fake = FakeOllama()
    req = request("phi3:mini")
    await provider(fake).infer(req)
    sent = fake.requests[1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user"]
    assert "no tools" in sent[0]["content"]
    assert len(req.messages) == 1  # the caller's history is not changed
