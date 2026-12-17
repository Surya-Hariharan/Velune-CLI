"""delegate: read-only subagent, isolation from the shared registry, failure paths."""

from __future__ import annotations

import asyncio

import pytest

from velune.orchestration.tool_loop import ToolLoopResult
from velune.tools import delegate as d
from velune.tools.base.registry import ToolRegistry
from velune.tools.base.tool import BaseTool


class _Tool(BaseTool):
    def __init__(self, name):
        self._name = name

    def get_name(self):
        return self._name

    def get_description(self):
        return self._name

    def get_schema(self):
        return {"type": "object", "properties": {}}

    async def execute(self, **_):
        return "ok"


def _parent() -> ToolRegistry:
    reg = ToolRegistry()
    for name in (
        "read_file",
        "grep_files",
        "git_log",
        "write_file",
        "execute_command",
        "web_fetch",
        "todo_write",
        "delete_file",
    ):
        reg.register(_Tool(name))
    return reg


def test_read_only_registry_excludes_mutators_network_and_itself():
    parent = _parent()
    parent.register(d.Delegate())
    child = d.read_only_registry(parent)
    assert sorted(child.list_tools()) == ["git_log", "grep_files", "read_file"]


def test_with_delegate_copies_and_leaves_shared_registry_alone():
    parent = _parent()
    turn = d.with_delegate(parent, object(), "m", None)
    assert turn is not parent
    assert turn.has("delegate") and not parent.has("delegate")
    assert set(parent.list_tools()) < set(turn.list_tools())
    assert d.with_delegate(None, object(), "m", None) is None


def test_unbound_and_empty_task():
    with pytest.raises(RuntimeError, match="no model"):
        asyncio.run(d.Delegate(parent_registry=_parent()).execute(task="look around"))
    with pytest.raises(ValueError):
        asyncio.run(d.Delegate(object(), "m", None, _parent()).execute(task="  "))


def test_no_read_tools_loaded():
    with pytest.raises(RuntimeError, match="not loaded"):
        asyncio.run(d.Delegate(object(), "m", None, ToolRegistry()).execute(task="x"))


def _patch_run(monkeypatch, behaviour):
    async def fake_run(self, request):
        fake_run.request = request
        fake_run.registry = self._registry
        fake_run.approver = self._approver
        return await behaviour()

    monkeypatch.setattr("velune.orchestration.tool_loop.ToolLoopRunner.run", fake_run)
    return fake_run


def test_successful_run_returns_answer_with_footer(monkeypatch):
    async def ok():
        return ToolLoopResult(content="Auth lives in auth.py:12", turns=3, invocations=[1, 2])

    fake = _patch_run(monkeypatch, ok)
    out = asyncio.run(d.Delegate(object(), "m", None, _parent()).execute(task="where is auth?"))
    assert out.startswith("Auth lives in auth.py:12")
    assert "2 tool calls, 3 turns" in out
    assert fake.request.messages[-1]["content"] == "where is auth?"
    assert "delegate" not in fake.registry.list_tools()
    from velune.orchestration.tool_loop import approve_readonly_only

    assert fake.approver is approve_readonly_only


def test_long_answer_is_capped(monkeypatch):
    async def long():
        return ToolLoopResult(content="x" * 50_000, turns=1)

    _patch_run(monkeypatch, long)
    out = asyncio.run(d.Delegate(object(), "m", None, _parent()).execute(task="t"))
    assert len(out) < d.MAX_ANSWER_CHARS + 200 and "truncated" in out


def test_empty_answer_explains(monkeypatch):
    async def empty():
        return ToolLoopResult(content="", turns=8, invocations=[1] * 8, stop_reason="max_turns")

    _patch_run(monkeypatch, empty)
    out = asyncio.run(d.Delegate(object(), "m", None, _parent()).execute(task="t"))
    assert "ran out of turns" in out


def test_provider_failure_becomes_tool_error(monkeypatch):
    async def boom():
        raise ConnectionError("provider down")

    _patch_run(monkeypatch, boom)
    with pytest.raises(RuntimeError, match="subagent failed: ConnectionError"):
        asyncio.run(d.Delegate(object(), "m", None, _parent()).execute(task="t"))


def test_timeout(monkeypatch):
    async def slow():
        await asyncio.sleep(5)

    _patch_run(monkeypatch, slow)
    tool = d.Delegate(object(), "m", None, _parent(), timeout=0.05)
    with pytest.raises(RuntimeError, match="did not finish"):
        asyncio.run(tool.execute(task="t"))


def test_cancellation_propagates(monkeypatch):
    async def slow():
        await asyncio.sleep(5)

    _patch_run(monkeypatch, slow)

    async def go():
        task = asyncio.create_task(d.Delegate(object(), "m", None, _parent()).execute(task="t"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())


def test_delegate_action_is_read_only():
    from velune.permissions.policy import ExecutionMode, PolicyState, Verdict, authorize

    state = PolicyState()
    state.mode = ExecutionMode.PLAN
    assert authorize(d.Delegate().describe_actions({}, None), state).verdict is Verdict.ALLOW
