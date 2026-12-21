"""End-to-end reply journeys across the new features, with scripted providers.

These drive the real turn handlers (``run_tool_chat`` and ``_handle_prompt``)
so the pieces are checked together: instructions in the prompt on both the tool
and the plain path, todo and delegate inside a tool turn, auto-compaction before
a turn, and failures that must never break the reply.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.test_tool_chat import ScriptedProvider, _fake_repl, _model, _text, _tool_turn
from velune.cli.handlers.tool_chat import run_tool_chat
from velune.cli.stream_renderer import RenderResult
from velune.core.types.inference import InferenceRequest, ToolCall
from velune.tools.base.registry import ToolRegistry
from velune.tools.filesystem.read import ReadFile
from velune.tools.todo import TodoWrite


@pytest.fixture(autouse=True)
def _no_user_instructions(tmp_path, monkeypatch):
    from velune.context import instructions

    monkeypatch.setattr(
        instructions, "user_instructions_path", lambda: tmp_path / "no-home" / "VELUNE.md"
    )
    instructions._cache.clear()


def _registry(ws: Path) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(ReadFile(workspace=ws))
    registry.register(TodoWrite())
    return registry


def _request() -> InferenceRequest:
    return InferenceRequest(model_id="test-model", messages=[{"role": "user", "content": "go"}])


def _out(repl) -> str:
    return " ".join(repl.console.file.getvalue().split())


# ── Tool loop ────────────────────────────────────────────────────────────────


async def test_todo_checklist_renders_and_turn_completes(tmp_path):
    registry = _registry(tmp_path)
    repl = _fake_repl(tmp_path, registry=registry)
    todos = [
        {"content": "Read the module", "status": "completed"},
        {"content": "Write the fix", "status": "in_progress"},
    ]
    provider = ScriptedProvider(
        [
            _tool_turn(ToolCall(id="t1", name="todo_write", arguments={"todos": todos})),
            _text("done"),
        ]
    )
    result = await run_tool_chat(repl, _model(), provider, _request())
    assert result.content == "done"
    out = _out(repl)
    assert "1/2 done" in out and "Write the fix" in out
    assert [i.status for i in registry.get("todo_write").items] == ["completed", "in_progress"]


async def test_bad_todo_update_is_a_tool_error_not_a_broken_turn(tmp_path):
    repl = _fake_repl(tmp_path, registry=_registry(tmp_path))
    bad = [{"content": "x", "status": "finished"}]
    provider = ScriptedProvider(
        [_tool_turn(ToolCall(id="t1", name="todo_write", arguments={"todos": bad})), _text("ok")]
    )
    result = await run_tool_chat(repl, _model(), provider, _request())
    assert result.content == "ok"
    assert result.invocations[0].error


async def test_delegate_runs_a_read_only_subagent_inside_the_turn(tmp_path):
    (tmp_path / "auth.py").write_text("def check(token): ...\n", encoding="utf-8")
    repl = _fake_repl(tmp_path, registry=_registry(tmp_path))
    # Parent asks the delegate; the subagent reads a file, answers; the parent finishes.
    provider = ScriptedProvider(
        [
            _tool_turn(ToolCall(id="p1", name="delegate", arguments={"task": "where is check?"})),
            _tool_turn(ToolCall(id="s1", name="read_file", arguments={"file_path": "auth.py"})),
            _text("check() is in auth.py line 1"),
            _text("It is in auth.py."),
        ]
    )
    result = await run_tool_chat(repl, _model(), provider, _request())
    assert result.content == "It is in auth.py."
    delegate_call = result.invocations[0]
    assert not delegate_call.error
    assert "auth.py line 1" in delegate_call.result
    # The subagent saw only read-only tools, never delegate or todo_write.
    sub_tools = {t["function"]["name"] for t in provider.requests[1].tools or []}
    assert (
        "read_file" in sub_tools and "delegate" not in sub_tools and "todo_write" not in sub_tools
    )
    assert "Delegate" in _out(repl)


async def test_delegate_provider_failure_does_not_break_the_parent(tmp_path):
    from velune.core.errors.provider import ProviderConnectionError

    repl = _fake_repl(tmp_path, registry=_registry(tmp_path))
    provider = ScriptedProvider(
        [
            _tool_turn(ToolCall(id="p1", name="delegate", arguments={"task": "look"})),
            ProviderConnectionError("test", "down"),
            _text("Could not delegate; answering directly."),
        ]
    )
    result = await run_tool_chat(repl, _model(), provider, _request())
    assert result.content.startswith("Could not delegate")
    assert result.invocations[0].error
    assert "subagent failed" in result.invocations[0].result


async def test_shared_registry_never_gets_delegate(tmp_path):
    registry = _registry(tmp_path)
    repl = _fake_repl(tmp_path, registry=registry)
    await run_tool_chat(repl, _model(), ScriptedProvider([_text("hi")]), _request())
    assert not registry.has("delegate")


# ── Full _handle_prompt turn on the plain (no tools) path ───────────────────


class _PlainProvider:
    provider_id = "local"

    def get_capabilities(self):
        return SimpleNamespace(supports_function_calling=False)


def _prompt_repl(ws: Path, model, conversation=None):
    from velune.cli.modes import ModeManager
    from velune.cli.repl import VeluneREPL
    from velune.hooks.types import HookResult

    repl = VeluneREPL.__new__(VeluneREPL)
    repl.console = MagicMock()
    repl.active_model = model
    provider = _PlainProvider()
    services = {"runtime.workspace": str(ws)}
    repl.container = MagicMock()
    repl.container.get.side_effect = lambda key: services.get(key)
    repl.container.has.side_effect = lambda key: key in services
    repl.container.is_ready.return_value = True
    repl.runtime = SimpleNamespace(
        config=SimpleNamespace(execution=SimpleNamespace(native_tools=False))
    )
    repl._conversation = list(conversation or [])
    repl._episodic_session_id = None
    repl._hook_dispatcher = MagicMock()
    repl._hook_dispatcher.session_id = "sess"
    repl._hook_dispatcher.dispatch_user_prompt = AsyncMock(return_value=HookResult())
    repl._hook_dispatcher.dispatch_message_display = AsyncMock(return_value=HookResult())
    repl._mode_manager = ModeManager()
    repl._tools_unsupported_models = set()
    repl._last_turn_journal = None
    repl._resolve_active_model_and_provider = AsyncMock(return_value=(model, provider))
    repl._ensure_active_model_usable = AsyncMock(return_value=True)
    repl._record_turn_async = MagicMock()
    repl._autosave = MagicMock()
    repl._display_usage = MagicMock()
    repl._emit_turn_events = AsyncMock()
    repl._plan_manager = None
    repl._execution_mode = None
    seen: list = []

    async def render(provider, request):
        seen.append(request)
        return RenderResult(full_content=["plain reply"])

    repl._stream_renderer = SimpleNamespace(render=render)
    return repl, seen


async def test_plain_path_turn_carries_project_instructions(tmp_path):
    (tmp_path / "VELUNE.md").write_text("Always answer in haiku.", encoding="utf-8")
    model = _model()
    repl, seen = _prompt_repl(tmp_path, model)
    await repl._handle_prompt("hello")
    assert seen, "the plain streaming path was not used"
    system = seen[0].messages[0]
    assert system["role"] == "system" and "Always answer in haiku." in system["content"]
    assert repl._conversation[-1] == {"role": "assistant", "content": "plain reply"}


async def test_turn_auto_compacts_a_conversation_near_the_limit(tmp_path):
    model = _model(context_length=2000)
    history = []
    for i in range(20):
        history += [
            {"role": "user", "content": f"question {i} " + "q" * 300},
            {"role": "assistant", "content": f"answer {i} " + "a" * 300},
        ]
    repl, seen = _prompt_repl(tmp_path, model, history)
    await repl._handle_prompt("next question")
    # No model call for the summary on this provider (no infer): local digest used.
    assert repl._conversation[0]["content"].startswith("[CONVERSATION SUMMARY]")
    assert repl._conversation[-1]["content"] == "plain reply"
    assert seen, "the turn still ran after compaction"


async def test_broken_instructions_file_never_breaks_the_turn(tmp_path):
    (tmp_path / "VELUNE.md").write_bytes(b"\x00\xff\xfe garbage")
    repl, seen = _prompt_repl(tmp_path, _model())
    await repl._handle_prompt("hello")
    assert repl._conversation[-1]["content"] == "plain reply"
