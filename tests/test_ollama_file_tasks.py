"""Writing and editing files with a local Ollama model.

The real adapter, agent loop, permission gate and filesystem tools run against
an in-process fake of ``/api/chat``. The replies copy what live models sent.
"""

from __future__ import annotations

import json

import httpx
import pytest

from tests._fs_registry import gated_ctx, production_registry
from tests.http_fakes import install_mock_transport
from velune.core.errors.provider import ProviderConnectionError, StreamInterruptedError
from velune.core.types.inference import InferenceRequest, ToolCall
from velune.orchestration.tool_loop import ToolLoopRunner
from velune.providers.adapters._local_output import restore_line_breaks
from velune.providers.adapters.ollama import OllamaProvider

_CODE = 'def add(a, b):\n    """Sum."""\n    return a + b\n\nprint("x\\ny")\n'
# What lfm2.5 sends for it: one line, a backslash and an "n" at every line break.
_DOUBLE_ESCAPED = 'def add(a, b):\\n    """Sum."""\\n    return a + b\\n\\nprint("x\\ny")\\n'


def _reply(*messages: dict, done_reason: str = "stop") -> httpx.Response:
    lines = [{"message": m, "done": False} for m in messages]
    lines.append({"message": {"content": ""}, "done": True, "done_reason": done_reason})
    return httpx.Response(200, text="".join(json.dumps(line) + "\n" for line in lines))


def _call(name: str, **arguments: str) -> dict:
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def _serve(monkeypatch: pytest.MonkeyPatch, *replies: httpx.Response) -> list[dict]:
    """Serve *replies* in turn to ``/api/chat``; returns the request bodies received."""
    seen: list[dict] = []
    queue = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/api/chat":
            return httpx.Response(404)
        seen.append(json.loads(request.content))
        return queue.pop(0)

    install_mock_transport(monkeypatch, handler)
    return seen


async def _run(tmp_path, max_tokens: int = 512):
    runner = ToolLoopRunner(
        OllamaProvider("http://ollama.test"),
        production_registry(tmp_path),
        approver=lambda *_: _yes(),
        ctx=gated_ctx(tmp_path),
    )
    request = InferenceRequest(
        model_id="m", messages=[{"role": "user", "content": "go"}], max_tokens=max_tokens
    )
    return await runner.run(request)


async def _yes() -> bool:
    return True


async def test_a_file_sent_as_one_escaped_line_is_written_with_its_lines(monkeypatch, tmp_path):
    seen = _serve(
        monkeypatch,
        _reply(_call("write_file", file_path="calc.py", content=_DOUBLE_ESCAPED)),
        _reply({"content": "done"}),
    )

    result = await _run(tmp_path)

    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == _CODE
    compile(_CODE, "calc.py", "exec")
    assert result.content == "done"
    assert seen[1]["messages"][-1]["tool_name"] == "write_file"


async def test_an_escaped_edit_matches_and_replaces_real_lines(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _serve(
        monkeypatch,
        _reply(_call("read_file", file_path="a.py")),
        _reply(
            _call(
                "edit_file",
                file_path="a.py",
                old_string="def f():\\n    return 1",
                new_string="def f():\\n    return 2",
            )
        ),
        _reply({"content": "done"}),
    )

    await _run(tmp_path)

    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("a.py", 'print("a\\nb")'),
        ("a.py", "SEP = '\\n'"),
        ("a.py", 'x = 1\ny = "\\n"\n'),
        ("a.json", '{"a": "x\\ny"}'),
        ("a.tex", "\\newcommand{\\x}{1}"),
        ("a.cmd", "cd C:\\tools\\new"),
    ],
)
def test_a_backslash_n_that_belongs_to_the_file_is_kept(path, content):
    call = ToolCall(id="1", name="write_file", arguments={"file_path": path, "content": content})

    restore_line_breaks([call])

    assert call.arguments["content"] == content


def test_an_apostrophe_does_not_hide_the_line_breaks():
    call = ToolCall(
        id="1",
        name="write_file",
        arguments={"file_path": "a.md", "content": "It don't stop\\n\\nIt can't\\n"},
    )

    restore_line_breaks([call])

    assert call.arguments["content"] == "It don't stop\n\nIt can't\n"


async def test_a_reply_may_use_what_the_window_has_left(monkeypatch, tmp_path):
    seen = _serve(monkeypatch, _reply({"content": "hi"}))
    provider = OllamaProvider("http://ollama.test")

    async def window(_model: str) -> int:
        return 32_768

    monkeypatch.setattr(provider, "context_window", window)
    tools = [{"type": "function", "function": {"name": "write_file", "parameters": {}}}]
    request = InferenceRequest(
        model_id="m", messages=[{"role": "user", "content": "go"}], tools=tools, max_tokens=682
    )

    [chunk async for chunk in provider.stream(request)]

    assert seen[0]["options"]["num_predict"] > 30_000


async def test_a_cut_off_reply_says_that_nothing_more_was_changed(monkeypatch, tmp_path):
    _serve(monkeypatch, _reply({"content": "<think>still planning"}, done_reason="length"))

    result = await _run(tmp_path)

    assert "cut off" in result.content


async def test_a_crash_part_way_through_is_an_error_not_an_empty_reply(monkeypatch, tmp_path):
    _serve(monkeypatch, httpx.Response(200, text='{"error": "llama runner terminated"}\n'))

    with pytest.raises(StreamInterruptedError, match="runner terminated"):
        await _run(tmp_path)


async def test_a_model_that_will_not_load_is_not_taken_to_lack_tools(monkeypatch, tmp_path):
    failure = {"error": "model requires more system memory"}
    _serve(monkeypatch, httpx.Response(500, json=failure))

    with pytest.raises(ProviderConnectionError, match="more system memory"):
        await _run(tmp_path)
