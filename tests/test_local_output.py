"""Every format a local model is known to write, cleaned for display.

Each sample goes through the real Ollama adapter, whole and streamed in pieces
of several sizes, because a tag split across two chunks is where this breaks.
"""

from __future__ import annotations

import json

import httpx
import pytest

from velune.core.types.inference import InferenceRequest
from velune.providers.adapters._local_output import ReplyCleaner
from velune.providers.adapters.ollama import OllamaProvider


def _tool(name: str, **props: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": name,
            "parameters": {
                "type": "object",
                "properties": {k: {"type": v} for k, v in props.items()},
            },
        },
    }


TOOLS = [
    _tool("read_file", file_path="string", limit="integer"),
    _tool("write_file", file_path="string", content="string"),
]
ARGS = '{"file_path": "a.py"}'
READ = ("read_file", {"file_path": "a.py"})
# 0 = not streamed; otherwise the number of characters per chunk.
SIZES = [0, 1, 2, 5, 16, 10_000]


async def run(reply: str, size: int, tools=TOOLS, provider: OllamaProvider | None = None):
    """(text shown, calls, chunks) for a model that writes *reply*."""

    def serve(_request: httpx.Request) -> httpx.Response:
        if not size:
            return httpx.Response(200, json={"message": {"content": reply}, "done": True})
        lines = [
            {"message": {"content": reply[i : i + size]}, "done": False}
            for i in range(0, len(reply), size)
        ]
        lines.append({"message": {"content": ""}, "done": True, "done_reason": "stop"})
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    p = provider or OllamaProvider(base_url="http://ollama.test")
    p.client = httpx.AsyncClient(
        base_url="http://ollama.test", transport=httpx.MockTransport(serve)
    )
    request = InferenceRequest(
        model_id="any", messages=[{"role": "user", "content": "hi"}], tools=tools
    )
    if not size:
        response = await p.infer(request)
        return response.content, [(c.name, c.arguments) for c in response.tool_calls or []], []
    chunks = [c async for c in p.stream(request)]
    calls = [(t.name, t.arguments) for c in chunks for t in c.metadata.get("tool_calls", [])]
    return "".join(c.content for c in chunks), calls, [c.content for c in chunks]


CALLS = {
    "bare": f'{{"name": "read_file", "arguments": {ARGS}}}',
    "qwen": f'<tool_call>\n{{"name": "read_file", "arguments": {ARGS}}}\n</tool_call>',
    "hermes_same_line": f'<tool_call>{{"name": "read_file", "arguments": {ARGS}}}</tool_call>',
    "qwen_tools_tag": f'<tools>\n{{"name": "read_file", "arguments": {ARGS}}}\n</tools>',
    "mistral": f'[TOOL_CALLS] [{{"name": "read_file", "arguments": {ARGS}}}]',
    "mistral_bare_array": f'[{{"name": "read_file", "arguments": {ARGS}}}]',
    "pretty_array": f'[\n  {{\n    "name": "read_file",\n    "arguments": {ARGS}\n  }}\n]',
    "mistral_v13": f"[TOOL_CALLS]read_file[ARGS]{ARGS}",
    "llama_python_tag": f'<|python_tag|>{{"name": "read_file", "parameters": {ARGS}}}',
    "llama_function": f"<function=read_file>{ARGS}</function>",
    "string_arguments": '{"name": "read_file", "parameters": "{\\"file_path\\": \\"a.py\\"}"}',
    "qwen3_coder_xml": (
        "<tool_call>\n<function=read_file>\n<parameter=file_path>\na.py\n</parameter>\n"
        "</function>\n</tool_call>"
    ),
    "granite_phi4": f'<|tool_call|>[{{"name": "read_file", "arguments": {ARGS}}}]',
    "phi4_closed": f'<|tool_call|>[{{"name": "read_file", "arguments": {ARGS}}}]<|/tool_call|>',
    "command_r": f'Action: ```json\n[{{"tool_name": "read_file", "parameters": {ARGS}}}]\n```',
    "firefunction": f'functools[{{"name": "read_file", "arguments": {ARGS}}}]',
    "openai_shape": (
        f'{{"type": "function", "function": {{"name": "read_file", "arguments": {ARGS}}}}}'
    ),
    "deepseek_r1": (
        "<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read_file\n"
        f"```json\n{ARGS}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>"
    ),
    "deepseek_v31": (
        f"<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>read_file<｜tool▁sep｜>{ARGS}"
        "<｜tool▁call▁end｜><｜tool▁calls▁end｜>"
    ),
    "fenced": f'```json\n{{"name": "read_file", "arguments": {ARGS}}}\n```',
}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("sample", CALLS)
async def test_a_written_out_call_is_run_not_shown(sample, size):
    text, calls, _ = await run(CALLS[sample], size)
    assert calls == [READ]
    assert text.strip() == ""


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("sample", CALLS)
async def test_text_thinking_and_end_tokens_around_a_call(sample, size):
    reply = f"<think>\nI should read it.\n</think>\n\nReading it.\n\n{CALLS[sample]}<|im_end|>"
    text, calls, _ = await run(reply, size)
    assert calls == [READ]
    assert text.strip() == "Reading it."


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "reply",
    [
        "<tool_call>\n{a}\n</tool_call>\n<tool_call>\n{b}\n</tool_call>",
        "<tool_call>{a}</tool_call><tool_call>{b}</tool_call>",
        "[TOOL_CALLS] [{a}, {b}]",
        "{a}\n{b}",
        "{a}; {b}",
    ],
)
async def test_several_calls(reply, size):
    for key, path in (("{a}", "a.py"), ("{b}", "b.py")):
        call = {"name": "read_file", "arguments": {"file_path": path}}
        reply = reply.replace(key, json.dumps(call))
    text, calls, _ = await run(reply, size)
    assert [c[1]["file_path"] for c in calls] == ["a.py", "b.py"]
    assert text.strip() == ""


async def test_xml_parameters_follow_the_tool_schema():
    reply = (
        "<function=read_file><parameter=file_path>42</parameter>"
        "<parameter=limit>7</parameter></function>"
    )
    _, calls, _ = await run(reply, 5)
    assert calls == [("read_file", {"file_path": "42", "limit": 7})]


@pytest.mark.parametrize("size", SIZES)
async def test_an_unknown_tool_in_a_tag_reaches_the_tool_loop(size):
    """The loop answers "unknown tool", so the model can correct itself."""
    _, calls, _ = await run('<tool_call>{"name": "open_it", "arguments": {}}</tool_call>', size)
    assert calls == [("open_it", {})]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "reply",
    [
        '<tool_call>\n{"name": "write_file", "arguments": {"file_path": "a.py", "content": "x',
        "<function=write_file><parameter=file_path>a.py</parameter><parameter=content>x",
    ],
)
async def test_a_call_that_was_cut_off_is_never_run(reply, size):
    _, calls, _ = await run(reply, size)
    assert calls == []


async def test_a_dropped_connection_runs_nothing():
    line = json.dumps({"message": {"content": CALLS["bare"]}, "done": False})
    p = OllamaProvider(base_url="http://ollama.test")
    p.client = httpx.AsyncClient(
        base_url="http://ollama.test",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=line)),
    )
    request = InferenceRequest(
        model_id="any", messages=[{"role": "user", "content": "hi"}], tools=TOOLS
    )
    chunks = [c async for c in p.stream(request)]
    assert not any(c.metadata.get("tool_calls") for c in chunks)


# ── Answers wrapped in a tool that does not exist ───────────────────────────


@pytest.mark.parametrize("tools", [TOOLS, None])
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "reply",
    [
        '{"name": "answer", "arguments": {"text": "Hello Surya!"}}',
        '<tool_call>\n{"name": "final_answer", "arguments": {"answer": "Hello Surya!"}}\n</tool_call>',
        '```json\n{"name": "respond", "parameters": {"message": "Hello Surya!"}}\n```',
        '{"name": "reply", "arguments": "Hello Surya!"}<|im_end|>',
    ],
)
async def test_an_invented_reply_tool_is_unwrapped(reply, size, tools):
    text, calls, _ = await run(reply, size, tools)
    assert (text, calls) == ("Hello Surya!", [])


async def test_a_real_tool_named_like_a_reply_still_runs():
    tools = [_tool("answer", text="string")]
    _, calls, _ = await run('{"name": "answer", "arguments": {"text": "hi"}}', 5, tools)
    assert calls == [("answer", {"text": "hi"})]


# ── Thinking ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "reply",
    [
        "<think>\nthe user says hi\n</think>\n\nHello!",
        "<think>\n\n</think>\n\nHello!",
        "\n<think>Okay, hi.</think>Hello!",
        "<thinking>\nhi\n</thinking>\nHello!",
        "<|START_THINKING|>hi<|END_THINKING|>Hello!",
    ],
)
async def test_thinking_is_not_shown(reply, size):
    text, _, _ = await run(reply, size)
    assert text == "Hello!"


@pytest.mark.parametrize("size", SIZES)
async def test_thinking_that_never_ended_is_not_shown(size):
    assert (await run("<think>\nfirst I should", size))[0] == ""


@pytest.mark.parametrize("size", SIZES)
async def test_a_think_block_opened_by_the_prompt(size):
    """Only ``</think>`` is in the reply; streaming learns this from the first one."""
    p = OllamaProvider(base_url="http://ollama.test")
    reply = "the user says hi\n</think>\n\nHello!"
    first, _, _ = await run(reply, size, provider=p)
    assert "</think>" not in first
    assert (await run(reply, size, provider=p))[0] == "Hello!"
    assert (await run("No thinking.", size, provider=p))[0] == "No thinking."


# ── Text that must not change ───────────────────────────────────────────────

UNTOUCHED = [
    "Hello! How can I help?",
    '{"name": "Ada", "age": 36}',
    '```json\n{"name": "Ada", "age": 36}\n```',
    '{\n  "users": [\n    {\n      "name": "read_file",\n      "arguments": {}\n    }\n  ]\n}',
    '[\n  {"id": 1},\n  {"id": 2}\n]',
    "[docs](https://example.com) explain it.\n[1] A footnote\n- [ ] a task",
    "The `<tool_call>` tag, <function=name> and <think> are markup.",
    "<think> is a tag that reasoning models use.",
    "<function=name> is how Llama writes a call.",
    "Action: restart the server.\nThen try again.",
    "```python\ndata = {\n    'a': 1,\n}\nprint('</think>')\n```\nDone.",
    '```js\nfunction f() {\n  return [\n    {"name": "read_file", "arguments": {}}\n  ]\n}\n```',
    "````md\n```json\n{}\n```\n````\nend",
    "{ not json }\nmore text",
    "Use <b>bold</b> and a < b, or <s>old</s>",
    "Trailing space and newline \n",
    'Use JSON like {"name": "read_file", "arguments": {}} in your config.',
    '{"name": "delete_everything", "arguments": {}}',
    '{"name": "answer", "arguments": {"text": "a"}} is what a call looks like.',
]


@pytest.mark.parametrize("tools", [TOOLS, None])
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("reply", UNTOUCHED)
async def test_ordinary_answers_are_unchanged(reply, size, tools):
    text, calls, _ = await run(reply, size, tools)
    assert (text, calls) == (reply, [])


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "token", ["<|im_end|>", "<|eot_id|>", "</s>", "<|end|>\n", "<|end|><|endoftext|>"]
)
async def test_leaked_end_tokens_are_removed(token, size):
    assert (await run(f"Hello!{token}", size))[0] == "Hello!"


@pytest.mark.parametrize(
    "reply",
    [
        "```python\nprint(1)\nprint(2)\n```\nThat prints two lines.",
        '{"title": "Ada", "born": 1815, "field": "mathematics"}',
        "[link](x) and then a longer sentence follows here.",
    ],
)
def test_code_and_json_answers_still_stream(reply):
    """Text that cannot be a call is passed on long before the reply ends."""
    cleaner = ReplyCleaner(TOOLS)
    shown = "".join(cleaner.feed(ch) for ch in reply[: len(reply) // 2])
    assert len(shown) >= len(reply) // 2 - 4


def test_a_large_call_is_read_quickly():
    """A streamed write_file must not re-read the whole call on every chunk."""
    import time

    body = "def f():\n    return {'a': [1]}\n" * 2000
    call = {"name": "write_file", "arguments": {"file_path": "a.py", "content": body}}
    reply = json.dumps(call)
    cleaner = ReplyCleaner(TOOLS)
    start = time.perf_counter()
    for i in range(0, len(reply), 4):
        cleaner.feed(reply[i : i + 4])
    cleaner.finish()
    assert cleaner.calls[0].arguments["content"] == body
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize("size", SIZES)
async def test_call_tags_are_not_shown_when_no_tools_were_offered(size):
    text, calls, _ = await run('<tool_call>[{"name": "person", "age": 30}]</tool_call>', size, None)
    assert (text, calls) == ('[{"name": "person", "age": 30}]', [])


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(("eval_count", "requests"), [(31, 2), (1, 1)])
async def test_a_call_ollama_dropped_is_asked_again_without_tools(streaming, eval_count, requests):
    """smollm2 called a tool that does not exist; Ollama returned an empty reply."""
    seen: list[bool] = []

    def serve(request: httpx.Request) -> httpx.Response:
        offered = "tools" in json.loads(request.content)
        seen.append(offered)
        body = {
            "message": {"content": "" if offered else "Paris."},
            "done": True,
            "done_reason": "stop",
            "eval_count": eval_count,
        }
        return httpx.Response(200, text=json.dumps(body))

    p = OllamaProvider(base_url="http://ollama.test")
    p.client = httpx.AsyncClient(
        base_url="http://ollama.test", transport=httpx.MockTransport(serve)
    )
    request = InferenceRequest(
        model_id="any", messages=[{"role": "user", "content": "hi"}], tools=TOOLS
    )
    if streaming:
        text = "".join([c.content async for c in p.stream(request)])
    else:
        text = (await p.infer(request)).content
    assert len(seen) == requests
    assert text == ("Paris." if requests == 2 else "")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    ("reply", "path"),
    [
        # llama3.2: a Windows path with single backslashes
        (
            r'{"name": "read_file", "parameters": {"file_path": "C:\\Users\Ada\a.py"}}',
            r"C:\Users\Ada\a.py",
        ),
        # hermes3: a Python dict inside a string
        ("""{"arguments": "{ 'file_path': 'a.py', }", "name": "read_file"}""", "a.py"),
    ],
)
async def test_slightly_broken_json_calls_are_read(reply, path, size):
    text, calls, _ = await run(reply, size)
    assert calls == [("read_file", {"file_path": path})]
    assert text.strip() == ""


@pytest.mark.parametrize("size", SIZES)
async def test_text_after_a_repaired_call_is_kept_exactly(size):
    call = r'{"name": "read_file", "arguments": {"file_path": "D:\Ada\Work\a.py"}}'
    text, calls, _ = await run(f"{call}\nThen I will explain.", size)
    assert len(calls) == 1
    assert text == "Then I will explain."


@pytest.mark.parametrize("size", SIZES)
async def test_tool_response_tags_around_an_answer_are_removed(size):
    text, _, _ = await run("<tool_response>\nThe name is lighthouse.\n</tool_response>", size)
    assert text.strip() == "The name is lighthouse."


@pytest.mark.parametrize("size", [0, 5])
async def test_none_for_an_optional_number_is_dropped(size):
    """llama3.2 writes "None" for numbers it does not want to set."""
    args = {"file_path": "None", "limit": "None"}
    _, calls, _ = await run(json.dumps({"name": "read_file", "parameters": args}), size)
    assert calls == [("read_file", {"file_path": "None"})]
