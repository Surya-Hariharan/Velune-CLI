"""Tool-loop safety: secrets never reach the model, failing calls aren't retried blindly,
and every permission decision is auditable."""

from __future__ import annotations

from pathlib import Path

from velune.core.types.inference import InferenceRequest, InferenceResponse, ToolCall
from velune.orchestration.tool_loop import ToolLoopRunner
from velune.permissions import ExecutionMode, PolicyState
from velune.permissions.boundary import Boundary
from velune.permissions.gate import PermissionGate
from velune.tools.base.registry import ToolRegistry
from velune.tools.base.tool import BaseTool, ToolPermission

# Synthetic placeholder shaped like a provider key; built at runtime so secret scanners
# do not mistake the fixture for a leaked credential.
_FAKE_KEY = "sk-" + "proj-" + "abcdefghij0123456789" * 2 + "ABCDEFGH"


class _Provider:
    provider_id = "fake"

    def __init__(self, turns: list[list[ToolCall]]) -> None:
        self._turns = [*turns, []]
        self.seen: list[list[dict]] = []

    async def get_capabilities(self):
        return None

    async def infer(self, request):
        self.seen.append(list(request.messages))
        calls = self._turns.pop(0) if self._turns else []
        return InferenceResponse(
            content="" if calls else "done",
            model_id="m",
            tokens_used=0,
            finish_reason="tool_calls" if calls else "stop",
            latency_ms=0.0,
            tool_calls=calls or None,
        )


class _LeakyRead(BaseTool):
    def get_name(self):
        return "leaky_read"

    def get_description(self):
        return ""

    def get_required_permissions(self):
        return {ToolPermission.FILESYSTEM_READ}

    async def execute(self, **kw):
        return f"OPENAI_API_KEY={_FAKE_KEY}"


class _AlwaysFails(BaseTool):
    runs = 0

    def get_name(self):
        return "flaky"

    def get_description(self):
        return ""

    def get_required_permissions(self):
        return {ToolPermission.FILESYSTEM_READ}

    async def execute(self, **kw):
        _AlwaysFails.runs += 1
        raise RuntimeError("missing import")


class _Cmd(BaseTool):
    def get_name(self):
        return "execute_command"

    def get_description(self):
        return ""

    def get_required_permissions(self):
        return {ToolPermission.FILESYSTEM_READ}

    async def execute(self, **kw):
        return {"exit_code": 3, "stdout": "", "stderr": "boom", "duration_ms": 1}


def _reg(*tools) -> ToolRegistry:
    reg = ToolRegistry()
    for tool in tools:
        reg.register(tool)
    return reg


async def _yes(*_):
    return True


def _call(i, name, **args):
    return ToolCall(id=f"c{i}", name=name, arguments=args)


async def test_secrets_in_tool_output_are_redacted_before_the_model_sees_them():
    provider = _Provider([[_call(1, "leaky_read")]])
    result = await ToolLoopRunner(provider, _reg(_LeakyRead()), approver=_yes).run(
        InferenceRequest(model_id="m", messages=[])
    )
    sent = str(provider.seen[-1])
    assert _FAKE_KEY[:34] not in sent
    assert _FAKE_KEY[:34] not in result.invocations[0].result


async def test_identical_failing_call_is_not_re_executed():
    _AlwaysFails.runs = 0
    same = {"path": "x"}
    provider = _Provider([[_call(1, "flaky", **same)], [_call(2, "flaky", **same)]])
    result = await ToolLoopRunner(provider, _reg(_AlwaysFails()), approver=_yes).run(
        InferenceRequest(model_id="m", messages=[])
    )
    assert _AlwaysFails.runs == 1  # the repeat was refused, not run again
    assert "not retried" in result.invocations[1].result


async def test_loop_stops_after_repeated_identical_failures():
    _AlwaysFails.runs = 0
    same = {"path": "x"}
    turns = [[_call(i, "flaky", **same)] for i in range(1, 7)]
    result = await ToolLoopRunner(
        _Provider(turns), _reg(_AlwaysFails()), approver=_yes, max_turns=10
    ).run(InferenceRequest(model_id="m", messages=[]))
    assert result.stop_reason == "repeated_failure"
    assert _AlwaysFails.runs == 1


async def test_changed_arguments_may_retry():
    _AlwaysFails.runs = 0
    provider = _Provider([[_call(1, "flaky", path="a")], [_call(2, "flaky", path="b")]])
    await ToolLoopRunner(provider, _reg(_AlwaysFails()), approver=_yes).run(
        InferenceRequest(model_id="m", messages=[])
    )
    assert _AlwaysFails.runs == 2


class _Reread(BaseTool):
    def get_name(self):
        return "reread"

    def get_description(self):
        return ""

    def get_required_permissions(self):
        return {ToolPermission.FILESYSTEM_READ}

    async def execute(self, **kw):
        return "fresh content"


async def test_identical_call_may_retry_after_its_path_was_looked_at_again():
    # The conflict-recovery pattern: edit fails (file changed), re-read, same edit again.
    _AlwaysFails.runs = 0
    turns = [
        [_call(1, "flaky", path="conf.py")],
        [_call(2, "reread", path="conf.py")],
        [_call(3, "flaky", path="conf.py")],
    ]
    result = await ToolLoopRunner(
        _Provider(turns), _reg(_AlwaysFails(), _Reread()), approver=_yes
    ).run(InferenceRequest(model_id="m", messages=[]))
    assert _AlwaysFails.runs == 2
    assert "not retried" not in result.invocations[2].result


async def test_a_success_on_another_path_does_not_unlock_a_failed_call():
    _AlwaysFails.runs = 0
    turns = [
        [_call(1, "flaky", path="a.py")],
        [_call(2, "reread", path="b.py")],
        [_call(3, "flaky", path="a.py")],
    ]
    result = await ToolLoopRunner(
        _Provider(turns), _reg(_AlwaysFails(), _Reread()), approver=_yes
    ).run(InferenceRequest(model_id="m", messages=[]))
    assert _AlwaysFails.runs == 1
    assert "not retried" in result.invocations[2].result


async def test_exit_code_reaches_the_event_stream():
    events = []
    provider = _Provider([[_call(1, "execute_command", command="pytest")]])
    await ToolLoopRunner(
        provider, _reg(_Cmd()), approver=_yes, on_event=lambda e, d: events.append((e, d))
    ).run(InferenceRequest(model_id="m", messages=[]))
    end = next(d for e, d in events if e == "tool_end")
    assert end["exit_code"] == 3 and end["error"]
    assert provider.seen[-1][-1]["is_error"]
    assert "boom" in provider.seen[-1][-1]["content"]
    assert end["arguments"] == {"command": "pytest"}


async def test_failed_command_is_not_repeated_without_a_change():
    provider = _Provider([[_call(i, "execute_command", command="pytest")] for i in range(2)])
    result = await ToolLoopRunner(provider, _reg(_Cmd()), approver=_yes).run(
        InferenceRequest(model_id="m", messages=[])
    )
    assert result.invocations[0].exit_code == 3
    assert "not retried" in result.invocations[1].result


async def test_every_permission_decision_is_audited(tmp_path: Path):
    from velune.permissions.actions import Action, ActionType

    records = []
    gate = PermissionGate(
        PolicyState(mode=ExecutionMode.AUTO), Boundary(tmp_path), audit=records.append
    )
    await gate.check("write_file", [Action(ActionType.MODIFY_FILE, str(tmp_path / "a.py"))])
    record = records[0]
    assert record["mode"] == "auto"
    assert record["decision"] == "allow"
    assert record["actions"][0]["type"] == "MODIFY_FILE"
    assert record["tool"] == "write_file"


async def test_failure_and_turn_budget_guidance_is_transient():
    provider = _Provider([[_call(1, "execute_command", command="pytest")]])
    result = await ToolLoopRunner(provider, _reg(_Cmd()), approver=_yes, max_turns=2).run(
        InferenceRequest(model_id="m", messages=[{"role": "system", "content": "Original"}])
    )
    assert len(provider.seen) == 2
    guidance = provider.seen[-1][0]["content"]
    assert "A check failed" in guidance and "Last model turn" in guidance
    assert provider.seen[0][0]["content"] == result.messages[0]["content"] == "Original"


def test_history_keeps_latest_evidence_without_replaying_payloads():
    from velune.orchestration.tool_loop import ToolInvocation, format_tool_activity

    calls = [
        ToolInvocation(
            _call(1, "write_file", file_path="app.js", content="private" * 2000), "written"
        ),
        ToolInvocation(
            _call(2, "execute_command", command="npm test", headers="confidential"),
            "ok",
            exit_code=0,
        ),
    ]
    text = format_tool_activity(calls)
    assert "app.js" in text and "1/1 checks passed" in text
    assert "private" not in text and "confidential" not in text
    calls.extend([ToolInvocation(_call(3, "read_file", file_path="a"), "x" * 500)] * 20)
    calls.append(
        ToolInvocation(
            _call(4, "execute_command", command="pytest"),
            "broken test " + _FAKE_KEY,
            exit_code=1,
            error=True,
        )
    )
    text = format_tool_activity(calls, max_total_chars=700)
    assert len(text) <= 700 and "broken test" in text and "exit 1" in text
    assert _FAKE_KEY not in text and "1/2 checks passed" in text
    assert "app.js" in text and "execute_command(pytest)" in text


def test_probes_background_and_mcp_are_not_verification():
    from velune.orchestration.progress import TurnProgress
    from velune.orchestration.tool_loop import ToolInvocation

    progress = TurnProgress.from_calls(
        [
            ToolInvocation(
                _call(1, "execute_command", command="grep missing file"),
                "",
                error=True,
                exit_code=1,
            ),
            ToolInvocation(
                _call(2, "execute_command", command="npm test", background=True), "job started"
            ),
            ToolInvocation(
                _call(3, "execute_command", command="pytest"), "", error=True, source="mcp"
            ),
        ]
    )
    assert not progress.checks and not progress.unfinished()
