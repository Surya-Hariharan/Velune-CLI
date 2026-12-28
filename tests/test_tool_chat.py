"""Tests for the REPL tool-chat wiring: budgets, windowing, gating, approval."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from velune.cli.handlers.tool_chat import (
    TurnProviderError,
    _make_approver,
    _ToolActivityUI,
    is_small_talk,
    run_tool_chat,
    tool_loop_available,
)
from velune.cli.interrupts import InterruptController
from velune.cli.modes import SessionMode
from velune.cli.session_stats import SessionStats
from velune.context.budget import ContextBudget
from velune.core.errors.provider import (
    InferenceError,
    InvalidRequestError,
    ProviderConnectionError,
    RateLimitError,
)
from velune.core.types.inference import InferenceRequest, InferenceResponse, ToolCall
from velune.core.types.model import ModelDescriptor
from velune.tools.base.registry import ToolRegistry
from velune.tools.base.tool import BaseTool, ToolPermission
from velune.tools.safety import ApprovalMode

# ── Fixtures ────────────────────────────────────────────────────────────────


def _model(context_length: int = 32768, tool_use: Any = None) -> ModelDescriptor:
    caps = {}
    if tool_use is not None:
        caps["tool_use"] = tool_use
    return ModelDescriptor(
        model_id="test-model",
        provider_id="test",
        display_name="Test Model",
        context_length=context_length,
        capabilities=caps,
    )


class ReadTool(BaseTool):
    def get_name(self) -> str:
        return "peek"

    def get_description(self) -> str:
        return "Peek at a value"

    def get_required_permissions(self) -> set[ToolPermission]:
        return {ToolPermission.FILESYSTEM_READ}

    def get_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> str:
        return "peeked"


class ScriptedProvider:
    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.requests: list[InferenceRequest] = []

    def get_capabilities(self):
        return SimpleNamespace(supports_function_calling=True)

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        self.requests.append(request)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _text(text: str) -> InferenceResponse:
    return InferenceResponse(
        content=text, model_id="test-model", finish_reason="stop", tokens_used=5, latency_ms=1.0
    )


def _tool_turn(*calls: ToolCall) -> InferenceResponse:
    return InferenceResponse(
        content="",
        model_id="test-model",
        finish_reason="tool_calls",
        tokens_used=5,
        latency_ms=1.0,
        tool_calls=list(calls),
    )


class FakeContainer:
    def __init__(self, services: dict[str, Any]) -> None:
        self._services = services

    def get(self, key: str) -> Any:
        if key not in self._services:
            raise KeyError(key)
        return self._services[key]


def _fake_repl(tmp_path: Path, *, registry: ToolRegistry | None, native_tools: bool = True):
    console = Console(file=io.StringIO(), force_terminal=False, width=100)
    services: dict[str, Any] = {"runtime.workspace": str(tmp_path)}
    if registry is not None:
        services["runtime.tool_registry"] = registry
    return SimpleNamespace(
        console=console,
        container=FakeContainer(services),
        runtime=SimpleNamespace(
            config=SimpleNamespace(
                execution=SimpleNamespace(native_tools=native_tools, max_tool_turns=5)
            )
        ),
        _approval_mode=ApprovalMode.ASK,
        _tools_unsupported_models=set(),
        _tool_session_grants=set(),
        _interrupts=InterruptController(),
        _mcp_registry=None,
        _hook_dispatcher=None,
        _session_id="testsess",
        _episodic_session_id=None,
        _stats=SessionStats(),
    )


# ── M2: chat budgets ────────────────────────────────────────────────────────


def test_chat_budget_normal_mode_large_model():
    budget = ContextBudget.for_chat(SessionMode.NORMAL, 200_000)
    assert budget.total_tokens == 16384
    assert budget.output_reservation == 4096  # parity with the old hardcode
    assert budget.usable_tokens == 16384 - 4096 - 512


def test_chat_budget_small_local_model_never_overflows():
    budget = ContextBudget.for_chat(SessionMode.NORMAL, 4096)
    assert budget.total_tokens == 4096
    assert budget.output_reservation + budget.usable_tokens + 512 <= 4096
    assert budget.output_reservation >= 256
    assert budget.usable_tokens >= 128


def test_chat_budget_godly_uses_full_window():
    budget = ContextBudget.for_chat(SessionMode.GODLY, 200_000)
    assert budget.total_tokens == 200_000
    assert budget.output_reservation == 4096


def test_chat_budget_missing_context_length_falls_back():
    budget = ContextBudget.for_chat(SessionMode.NORMAL, 0)
    assert budget.total_tokens >= 1024
    assert budget.usable_tokens > 0


# ── M1: gating ──────────────────────────────────────────────────────────────


def test_gate_respects_config_off(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg(), native_tools=False)
    assert not tool_loop_available(repl, _model(), ScriptedProvider([]))


def test_gate_skips_models_marked_unsupported(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    repl._tools_unsupported_models.add(("test", "test-model"))
    assert not tool_loop_available(repl, _model(), ScriptedProvider([]))


def test_gate_requires_function_calling_capability(tmp_path):
    class NoToolsProvider(ScriptedProvider):
        def get_capabilities(self):
            return SimpleNamespace(supports_function_calling=False)

    repl = _fake_repl(tmp_path, registry=_reg())
    assert not tool_loop_available(repl, _model(), NoToolsProvider([]))


def test_gate_requires_warm_tool_registry(tmp_path):
    repl = _fake_repl(tmp_path, registry=None)
    assert not tool_loop_available(repl, _model(), ScriptedProvider([]))


def test_gate_open_when_all_conditions_met(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    assert tool_loop_available(repl, _model(), ScriptedProvider([]))


def _reg() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ReadTool())
    return reg


# ── M1: end-to-end chat turn through the loop ───────────────────────────────


async def test_run_tool_chat_happy_path(tmp_path):
    provider = ScriptedProvider(
        [
            _tool_turn(ToolCall(id="c1", name="peek", arguments={})),
            _text("the answer"),
        ]
    )
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(
        model_id="test-model", messages=[{"role": "user", "content": "look"}]
    )
    result = await run_tool_chat(repl, _model(), provider, request)
    assert result is not None
    assert result.content == "the answer"
    assert result.invocations[0].result == "peeked"
    assert repl._stats.tool_calls == 1


async def test_run_tool_chat_falls_back_on_first_turn_rejection(tmp_path):
    provider = ScriptedProvider([InferenceError("400: tools not supported")])
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(model_id="test-model", messages=[{"role": "user", "content": "hi"}])
    result = await run_tool_chat(repl, _model(), provider, request)
    assert result is None  # caller falls back to legacy streaming
    assert ("test", "test-model") in repl._tools_unsupported_models


async def test_cloud_tool_rejection_reports_chat_only_and_is_scoped(tmp_path):
    provider = ScriptedProvider([InvalidRequestError("This model does not support tools")])
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(
        model_id="test-model", messages=[{"role": "user", "content": "edit"}]
    )
    assert await run_tool_chat(repl, _model(), provider, request) is None
    assert "/model" in repl.console.file.getvalue()
    assert not tool_loop_available(repl, _model(), provider)
    other = _model().model_copy(update={"provider_id": "another"})
    assert tool_loop_available(repl, other, provider)


@pytest.mark.parametrize(
    "error", [InvalidRequestError("Invalid tool schema"), InferenceError("HTTP 502")]
)
async def test_other_provider_errors_do_not_disable_tools(tmp_path, error):
    provider = ScriptedProvider([error])
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(
        model_id="test-model", messages=[{"role": "user", "content": "edit"}]
    )
    with pytest.raises(type(error)):
        await run_tool_chat(repl, _model(), provider, request)
    assert tool_loop_available(repl, _model(), provider)


async def test_run_tool_chat_raises_turn_provider_error_on_connection_failure(tmp_path):
    """A provider outage on turn 1 must not be misclassified as "model can't
    do tools" (that would permanently demote a perfectly good model). It
    surfaces as TurnProviderError(safe_to_retry_elsewhere=True) instead, so
    the REPL's fallback loop can try a different provider."""
    provider = ScriptedProvider([ProviderConnectionError("connection refused")])
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(model_id="test-model", messages=[{"role": "user", "content": "hi"}])

    with pytest.raises(TurnProviderError) as caught:
        await run_tool_chat(repl, _model(), provider, request)
    assert caught.value.safe_to_retry_elsewhere is True
    assert isinstance(caught.value.original, ProviderConnectionError)
    assert ("test", "test-model") not in repl._tools_unsupported_models


async def test_run_tool_chat_rate_limit_is_safe_to_retry_elsewhere(tmp_path):
    provider = ScriptedProvider([RateLimitError("slow down", retry_after=5.0)])
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(model_id="test-model", messages=[{"role": "user", "content": "hi"}])

    with pytest.raises(TurnProviderError) as caught:
        await run_tool_chat(repl, _model(), provider, request)
    assert caught.value.safe_to_retry_elsewhere is True


async def test_run_tool_chat_provider_failure_after_a_tool_ran_is_not_safe_to_retry(tmp_path):
    """Once a tool has executed (a real side effect happened), a subsequent
    provider failure must not be silently retried against a different
    provider — that could redo the tool call, e.g. a second file write."""
    provider = ScriptedProvider(
        [
            _tool_turn(ToolCall(id="c1", name="peek", arguments={})),
            ProviderConnectionError("connection dropped"),
        ]
    )
    repl = _fake_repl(tmp_path, registry=_reg())
    request = InferenceRequest(model_id="test-model", messages=[{"role": "user", "content": "hi"}])

    with pytest.raises(TurnProviderError) as caught:
        await run_tool_chat(repl, _model(), provider, request)
    assert caught.value.safe_to_retry_elsewhere is False


async def test_run_tool_chat_returns_none_when_gated_off(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg(), native_tools=False)
    request = InferenceRequest(model_id="test-model", messages=[])
    assert await run_tool_chat(repl, _model(), ScriptedProvider([]), request) is None


# ── M1: approval policy ─────────────────────────────────────────────────────


def _ui(repl) -> _ToolActivityUI:
    return _ToolActivityUI(repl)


# ── Approval now flows through the session's permission gate ────────────────
#
# The approver only records the call; the decision is made by the gate from
# the tool's described actions and the execution mode (velune.permissions).
# These keep the guarantees the old approver tests protected.


def _gate(repl, mode=None, intent_confidence=None):
    from velune.cli.handlers.tool_chat import session_gate
    from velune.permissions import ExecutionMode

    repl._execution_mode = mode or ExecutionMode.MANUAL
    return session_gate(repl, _ui(repl), intent_confidence=intent_confidence)


async def _check(gate, tool, args):
    from velune.permissions.gate import ActionDeniedError

    try:
        await gate.check(tool.get_name(), tool.describe_actions(args, gate.boundary))
        return True
    except ActionDeniedError:
        return False


def _exec_tool():
    from velune.tools.terminal.execute import ExecuteCommand

    return ExecuteCommand()


def _write_tool(tmp_path):
    from velune.tools.filesystem.write import WriteFile

    return WriteFile(workspace=tmp_path, confirm=False)


async def test_approver_records_call_and_defers_to_the_gate(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    ui = _ui(repl)
    approver = _make_approver(repl, ui)
    assert await approver("write_file", {"file_path": "x"}, {ToolPermission.FILESYSTEM_WRITE})
    assert ui.pending_args["write_file"] == {"file_path": "x"}


async def test_readonly_tools_run_in_every_mode(tmp_path):
    from velune.permissions import ExecutionMode
    from velune.tools.filesystem.read import ReadFile

    repl = _fake_repl(tmp_path, registry=_reg())
    for mode in ExecutionMode:
        gate = _gate(repl, mode)
        assert await _check(gate, ReadFile(workspace=tmp_path), {"file_path": "a.py"})


async def test_plan_mode_denies_everything_mutating(tmp_path):
    from velune.permissions import ExecutionMode

    repl = _fake_repl(tmp_path, registry=_reg())
    gate = _gate(repl, ExecutionMode.PLAN)
    assert not await _check(gate, _write_tool(tmp_path), {"file_path": "x", "content": ""})
    assert not await _check(gate, _exec_tool(), {"command": "pytest"})
    # Read-only commands are still fine while planning.
    assert await _check(gate, _exec_tool(), {"command": "git status"})


async def test_dangerous_commands_are_refused_in_every_mode(tmp_path):
    from velune.permissions import ExecutionMode

    repl = _fake_repl(tmp_path, registry=_reg())
    for mode in ExecutionMode:
        gate = _gate(repl, mode)
        assert not await _check(gate, _exec_tool(), {"command": "sudo rm -rf /"})


async def test_auto_mode_runs_changes_without_prompting(tmp_path):
    from velune.permissions import ExecutionMode

    repl = _fake_repl(tmp_path, registry=_reg())
    gate = _gate(repl, ExecutionMode.AUTO)
    assert await _check(gate, _write_tool(tmp_path), {"file_path": "x", "content": ""})
    assert await _check(gate, _exec_tool(), {"command": "pytest -q"})


async def test_manual_mode_without_a_tty_denies_changes(tmp_path):
    """Manual asks; with no interactive stdin nobody can say yes → denied."""
    repl = _fake_repl(tmp_path, registry=_reg())
    gate = _gate(repl)
    assert not await _check(gate, _write_tool(tmp_path), {"file_path": "x", "content": ""})


async def test_manual_mode_honors_session_grants(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    repl._tool_session_grants.add("write_file")
    gate = _gate(repl)
    assert await _check(gate, _write_tool(tmp_path), {"file_path": "x", "content": ""})


async def test_low_confidence_forces_prompt_despite_session_grant(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    repl._tool_session_grants.add("write_file")
    gate = _gate(repl, intent_confidence=0.1)
    # Forced prompt, no interactive stdin -> denied.
    assert not await _check(gate, _write_tool(tmp_path), {"file_path": "x", "content": ""})


async def test_high_risk_is_confirmed_even_in_auto(tmp_path):
    from velune.permissions import ExecutionMode

    repl = _fake_repl(tmp_path, registry=_reg())
    gate = _gate(repl, ExecutionMode.AUTO)
    # Needs confirmation; no tty -> denied rather than silently run.
    assert not await _check(gate, _exec_tool(), {"command": "git reset --hard HEAD"})


async def test_outside_workspace_is_confirmed_even_in_auto(tmp_path):
    from velune.permissions import ExecutionMode

    ws = tmp_path / "ws"
    ws.mkdir()
    repl = _fake_repl(ws, registry=_reg())
    gate = _gate(repl, ExecutionMode.AUTO)
    outside = str(tmp_path / "elsewhere" / "x.txt")
    assert not await _check(gate, _write_tool(ws), {"file_path": outside, "content": ""})


# ── Small talk with a local model ───────────────────────────────────────────


@pytest.mark.parametrize(
    "text", ["Hello", "hi there!", "Hey Velune", "good morning", "Thanks a lot!", "hi, thanks :)"]
)
def test_small_talk_is_recognised(text):
    assert is_small_talk(text)


@pytest.mark.parametrize(
    "text", ["", "Hi, fix main.py", "hello world in rust", "thanks, now run the tests", "history"]
)
def test_requests_are_not_small_talk(text):
    assert not is_small_talk(text)


@pytest.mark.parametrize(
    ("local", "prompt", "offered"),
    [(True, "Hello", False), (True, "Hi, fix main.py", True), (False, "Hello", True)],
)
async def test_a_local_model_is_offered_no_tools_for_a_greeting(tmp_path, local, prompt, offered):
    repl = _fake_repl(tmp_path, registry=_reg())
    provider = ScriptedProvider([_text("Hello!")])
    model = _model().model_copy(update={"is_local": local})
    request = InferenceRequest(
        model_id="test-model", messages=[{"role": "user", "content": prompt}]
    )
    result = await run_tool_chat(repl, model, provider, request)
    assert result.content == "Hello!"
    assert bool(provider.requests[0].tools) is offered


async def test_a_failed_greeting_does_not_mark_the_model_as_tool_less(tmp_path):
    repl = _fake_repl(tmp_path, registry=_reg())
    model = _model().model_copy(update={"is_local": True})
    request = InferenceRequest(
        model_id="test-model", messages=[{"role": "user", "content": "Hello"}]
    )
    provider = ScriptedProvider([InferenceError("bad gateway")])
    assert await run_tool_chat(repl, model, provider, request) is None
    assert repl._tools_unsupported_models == set()
