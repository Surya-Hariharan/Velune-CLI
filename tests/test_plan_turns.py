"""Plan mode end to end: what a turn did decides the plan's status, and an unlock never outlives it."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from velune.cli.handlers import plan_flow
from velune.cli.interactive import CANCEL
from velune.cli.repl import VeluneREPL
from velune.cli.statusbar import StatusBarState
from velune.permissions import ExecutionMode
from velune.permissions.boundary import Boundary
from velune.permissions.gate import PermissionGate
from velune.permissions.plans import DONE, WAITING, parse_status
from velune.permissions.policy import PolicyState
from velune.tools.filesystem.read import ReadFile

PLAN = """# Plan

## Objective
Fix token expiry.

## Files Affected

| Action | File |
|---|---|
| Modify | `src/auth.py` |

## Execution Order
1. Edit src/auth.py

## Approval
Status: WAITING_FOR_USER_APPROVAL
"""


@pytest.fixture
def repl(tmp_path: Path):
    read = ReadFile(workspace=tmp_path)
    registry = SimpleNamespace(
        has=lambda name: name == "read_file", get=lambda name: read if name == "read_file" else None
    )
    services = {"runtime.workspace": str(tmp_path), "runtime.tool_registry": registry}
    repl = VeluneREPL.__new__(VeluneREPL)
    repl.output = io.StringIO()
    repl.console = Console(file=repl.output, width=200, color_system=None)
    repl.container = SimpleNamespace(get=lambda k: services[k], has=lambda k: k in services)
    repl._execution_mode = ExecutionMode.PLAN
    repl._status_state = StatusBarState()
    repl._permission_gate = PermissionGate(PolicyState(mode=ExecutionMode.PLAN), Boundary(tmp_path))
    repl._conversation = []
    return repl


def outcome(*names: str, stop: str = "completed", error: bool = False):
    calls = [SimpleNamespace(call=SimpleNamespace(name=n), error=error) for n in names]
    return SimpleNamespace(stop_reason=stop, invocations=calls)


def print_plan(repl, text: str = PLAN) -> Path:
    plan_flow.before_turn(repl, "plan it")
    plan_flow.after_turn(repl, text)
    return repl._plan_manager.active


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (None, "did not change or run anything"),
        (outcome(), "did not change or run anything"),
        (outcome("read_file", "todo_write"), "did not change or run anything"),
        (outcome("edit_file", error=True), "did not change or run anything"),
        (outcome("edit_file", stop="max_turns"), "tool limit"),
        (outcome("edit_file", stop="repeated_failure"), "kept failing"),
    ],
)
def test_a_plan_is_not_complete_until_the_turn_carried_it_out(repl, result, reason):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    plan_flow.after_turn(repl, "All done!", result)

    assert parse_status(path.read_text(encoding="utf-8")) == WAITING
    text = repl.output.getvalue()
    assert reason in text and "Plan complete" not in text
    assert repl._permission_gate.state.plan_executing is False


def test_a_carried_out_plan_is_complete(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "yes")
    plan_flow.after_turn(repl, "Fixed.", outcome("read_file", "edit_file"))
    assert parse_status(path.read_text(encoding="utf-8")) == DONE


def test_a_second_printed_plan_gets_its_own_file(repl):
    first = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    plan_flow.after_turn(repl, "Fixed.", outcome("edit_file"))
    second = print_plan(repl)
    assert second != first and repl._plan_manager.waiting
    assert parse_status(first.read_text(encoding="utf-8")) == DONE


def test_a_printed_revision_updates_the_waiting_plan(repl):
    first = print_plan(repl)
    revised = PLAN.replace("Fix token expiry.", "Fix expiry and refresh.")
    assert print_plan(repl, revised) == first
    assert "refresh" in first.read_text(encoding="utf-8")


def test_quoting_part_of_the_plan_does_not_overwrite_it(repl):
    path = print_plan(repl)
    before = path.read_text(encoding="utf-8")
    print_plan(repl, "It has ## Objective and ## Files Affected sections.")
    assert path.read_text(encoding="utf-8") == before
    assert "unchanged and still waiting" in repl.output.getvalue()


def test_a_turn_without_a_plan_says_so(repl):
    plan_flow.before_turn(repl, "what is this?")
    plan_flow.after_turn(repl, "A project.")
    assert "No plan was saved this turn" in repl.output.getvalue()


def test_a_deleted_plan_file_neither_crashes_nor_stays_unlocked(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    path.unlink()
    plan_flow.end_turn(repl)
    assert not repl._plan_manager.executing
    assert plan_flow.before_turn(repl, "approve").startswith("PLAN MODE.")


def test_a_new_conversation_forgets_the_plan_but_keeps_its_file(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    plan_flow.reset_plan(repl)
    assert repl._plan_manager is None and path.exists()
    assert repl._permission_gate.state.plan_executing is False
    assert parse_status(path.read_text(encoding="utf-8")) == WAITING


# ── the whole turn, through the REPL ────────────────────────────────────────


@pytest.fixture
def turn(repl, monkeypatch):
    """Drive the real ``_handle_prompt`` with the model turn replaced by *behave*."""
    from unittest.mock import AsyncMock

    prompts: list[str] = []
    monkeypatch.setattr("velune.cli.handlers.compact.maybe_auto_compact", AsyncMock())
    monkeypatch.setattr("velune.cli.handlers.tool_chat.sync_context_window", AsyncMock())

    async def same(text):
        return text

    async def run(text, behave, answer=None):
        async def fake_turn(text, _model, _provider):
            prompts.append(text)
            behave(text)

        async def select(*_a, **_k):
            return answer

        repl._prepare_prompt = same
        repl._run_turn = fake_turn
        monkeypatch.setattr("velune.cli.interactive.is_interactive_tty", lambda: answer is not None)
        monkeypatch.setattr("velune.cli.interactive.single_select", select)
        model = SimpleNamespace(model_id="m")
        await repl._handle_prompt(text, model_override=model, provider_override=object())
        return prompts

    return run


def planner(repl):
    def behave(text):
        if text == "approve":
            assert repl._plan_manager.executing
            plan_flow.after_turn(repl, "Fixed.", outcome("edit_file"))
        else:
            plan_flow.after_turn(repl, PLAN)

    return behave


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
async def test_an_interrupted_or_failed_turn_locks_the_plan_again(repl, turn, error):
    print_plan(repl)

    def fail(_text):
        assert repl._plan_manager.executing
        raise error

    with pytest.raises(error):
        await turn("approve", fail)
    assert repl._plan_manager.waiting
    assert repl._permission_gate.state.plan_executing is False
    assert "Plan paused" in repl.output.getvalue()
    assert repl._conversation == []  # the one-turn instruction is gone


async def test_approve_and_run_runs_the_plan(repl, turn):
    assert await turn("plan it", planner(repl), "run") == ["plan it", "approve"]
    assert repl._plan_manager.status == DONE


@pytest.mark.parametrize("answer", ["keep", "revise", CANCEL, None])
async def test_any_other_choice_runs_nothing(repl, turn, answer):
    assert await turn("plan it", planner(repl), answer) == ["plan it"]
    assert repl._plan_manager.waiting


async def test_discard_drops_the_plan_and_keeps_the_file(repl, turn, tmp_path):
    await turn("plan it", planner(repl), "discard")
    assert repl._plan_manager.active is None
    (path,) = (tmp_path / ".velune" / "plans").glob("*.md")
    assert parse_status(path.read_text(encoding="utf-8")) == "DISCARDED"


def _command(code, directory="web", command="npm run build", **options):
    from velune.core.types.inference import ToolCall
    from velune.orchestration.tool_loop import ToolInvocation

    return ToolInvocation(
        call=ToolCall(
            id="build",
            name="execute_command",
            arguments={
                "command": command,
                "directory": directory,
                **options,
            },
        ),
        result="result",
        exit_code=code,
        error=code != 0,
    )


@pytest.mark.parametrize("code", [1, None])
def test_failed_or_denied_build_keeps_approved_plan_open(repl, code):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    result = outcome("edit_file")
    result.invocations.extend(
        [_command(code), _command(0, "other"), _command(0, command="npm test")]
    )
    plan_flow.after_turn(repl, "Everything passed!", result)
    assert parse_status(path.read_text(encoding="utf8")) == WAITING
    assert "1 unresolved check" in repl.output.getvalue()
    assert not repl._permission_gate.state.plan_executing


def test_passing_rerun_clears_only_the_matching_check(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    result = outcome("edit_file")
    result.invocations.extend([_command(1), _command(0, "./web", timeout=60)])
    plan_flow.after_turn(repl, "Rebuilt successfully.", result)
    assert parse_status(path.read_text(encoding="utf8")) == DONE


def test_open_checklist_and_completed_revision(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    result = outcome("edit_file", "todo_write")
    result.invocations[-1].call.arguments = {"todos": ["Verify the page"]}
    plan_flow.after_turn(repl, "Finished.", result)
    assert parse_status(path.read_text(encoding="utf8")) == WAITING
    assert "1 unfinished checklist item" in repl.output.getvalue()
    plan_flow.before_turn(repl, "approve")
    update = outcome("todo_write").invocations[0]
    update.call.arguments = {"todos": [{"content": "Verify the page", "status": "completed"}]}
    result.invocations.extend([_command(0), update])
    plan_flow.after_turn(repl, "Verified.", result)
    assert parse_status(path.read_text(encoding="utf8")) == DONE


def test_limit_and_failed_check_remain_visible_in_history(repl):
    from velune.orchestration.tool_loop import ToolLoopResult

    result = ToolLoopResult(content="", turns=3, invocations=[_command(2)], stop_reason="max_turns")
    text, _ = repl._finish_tool_turn(None, result)
    assert "turn limit" in text and "0/1 checks passed" in text
    assert "exit 2" in repl._conversation[-1]["content"]
    result.stop_reason = "completed"
    result.content = "Done!"
    text, _ = repl._finish_tool_turn(None, result)
    assert "1 unresolved check" in text and "1 unresolved check" in repl.output.getvalue()


async def test_resume_after_restart_preserves_failed_check_until_exact_rerun(
    repl, monkeypatch, tmp_path
):
    from velune.core.paths import workspace_storage_dir

    monkeypatch.setenv("VELUNE_DATA_HOME", str(tmp_path / "app-data"))
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    failed = outcome("edit_file", stop="max_turns")
    command = "npm run build -- --token=test-private-value"
    failed.invocations.append(_command(1, command=command))
    plan_flow.after_turn(repl, "Done", failed)
    (checkpoint,) = (workspace_storage_dir(tmp_path) / "plan-progress").glob("*.json")
    assert "test-private-value" not in checkpoint.read_text()
    plan_flow.reset_plan(repl)
    repl._conversation.clear()
    repl._execution_mode = ExecutionMode.MANUAL
    await repl._cmd_plan("--status")
    assert repl._execution_mode == ExecutionMode.MANUAL
    assert "npm run build" in repl.output.getvalue()
    await repl._cmd_plan("--resume")
    assert repl._plan_manager.waiting and not repl._permission_gate.state.plan_executing
    assert repl._execution_mode == ExecutionMode.PLAN
    instruction = plan_flow.before_turn(repl, "approve")
    assert "Skip completed steps" in instruction and "npm run build" in instruction
    assert "test-private-value" not in instruction
    other = outcome("edit_file")
    other.invocations.append(_command(0, "other", command=command))
    plan_flow.after_turn(repl, "Done", other)
    assert parse_status(path.read_text()) == WAITING
    plan_flow.before_turn(repl, "approve")
    ok = outcome()
    ok.invocations.append(_command(0, command=command))
    plan_flow.after_turn(repl, "Verified", ok)
    assert parse_status(path.read_text()) == DONE
    assert not checkpoint.exists()


async def test_resume_after_interrupt_requires_checklist_update(repl):
    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    calls = outcome("todo_write", "edit_file").invocations
    calls[0].call.arguments = {"todos": ["Verify layout"]}
    repl._plan_calls = calls
    plan_flow.end_turn(repl)
    plan_flow.reset_plan(repl)
    await repl._cmd_plan("--resume " + path.stem)
    assert "1 unfinished checklist item" in plan_flow.before_turn(repl, "approve")
    plan_flow.after_turn(repl, "Done", outcome("edit_file"))
    assert parse_status(path.read_text()) == WAITING
    plan_flow.before_turn(repl, "approve")
    final = outcome("edit_file", "todo_write")
    final.invocations[-1].call.arguments = {
        "todos": [{"content": "Verify layout", "status": "completed"}]
    }
    plan_flow.after_turn(repl, "Verified", final)
    assert parse_status(path.read_text()) == DONE


async def test_resume_rejects_changed_plan_before_or_after_selection(repl):
    path = print_plan(repl)
    original = path.read_text()
    plan_flow.reset_plan(repl)
    path.write_text(original.replace("src/auth.py", "other.py"))
    await repl._cmd_plan("--resume")
    assert repl._plan_manager.active is None
    path.write_text(original)
    await repl._cmd_plan("--resume")
    assert repl._plan_manager.waiting
    path.write_text(original.replace("src/auth.py", "other.py"))
    assert "Approval cancelled" in plan_flow.before_turn(repl, "approve")
    assert not repl._plan_manager.executing and not repl._permission_gate.state.plan_executing


async def test_resume_requires_explicit_selection_when_multiple_plans_wait(repl):
    first = print_plan(repl)
    plan_flow.reset_plan(repl)
    second = print_plan(repl, PLAN.replace("Fix token expiry.", "Another task"))
    plan_flow.reset_plan(repl)
    await repl._cmd_plan("--resume")
    assert repl._plan_manager.active is None
    assert first.stem in repl.output.getvalue() and second.stem in repl.output.getvalue()
    await repl._cmd_plan("--resume ../outside")
    assert repl._plan_manager.active is None
    await repl._cmd_plan("--resume " + second.stem)
    assert repl._plan_manager.active == second and repl._plan_manager.waiting


_CRASH = """
import asyncio, os, sys
from pathlib import Path
from tests._fs_registry import production_registry
from tests.test_tool_chat import _fake_repl, _model, ScriptedProvider, _tool_turn
from velune.cli.handlers import plan_flow
from velune.cli.handlers.plan_checkpoint import handle_command
from velune.cli.handlers.tool_chat import run_tool_chat
from velune.core.types.inference import ToolCall, InferenceRequest
from velune.permissions import ExecutionMode

root = Path(sys.argv[1])
registry = production_registry(root)
repl = _fake_repl(root, registry=registry)
repl._execution_mode = ExecutionMode.PLAN
pm = plan_flow.plan_manager(repl)
handle_command(repl, pm, '--resume')
assert pm.waiting
plan_flow.before_turn(repl, 'approve')
assert pm.executing

async def crash(**kwargs):
    os._exit(41)

registry.get('execute_command').execute = crash
calls = [ToolCall(id='edit', name='edit_file', arguments={
    'file_path':'src/auth.py','old_string':'old','new_string':'new'
})]
if sys.argv[2] == 'during':
    calls.append(ToolCall(id='cmd', name='execute_command', arguments={'command':'pytest'}))

class Interrupted(ScriptedProvider):
    async def infer(self, request):
        if self.requests:
            os._exit(42)
        return await super().infer(request)

provider = Interrupted([_tool_turn(*calls)])
request = InferenceRequest(model_id='test-model', messages=[{'role':'user','content':'approve'}])
asyncio.run(run_tool_chat(repl, _model(), provider, request))
raise AssertionError('Expected an abrupt exit')
"""


@pytest.mark.parametrize(("when", "code"), [("during", 41), ("after", 42)])
async def test_abrupt_exit_recovers_the_latest_tool_boundary(repl, tmp_path, when, code):
    import subprocess
    import sys

    from velune.permissions.plans import EXECUTING

    path = print_plan(repl)
    source = tmp_path / "src" / "auth.py"
    source.parent.mkdir()
    source.write_text("old")
    plan_flow.reset_plan(repl)
    child = subprocess.run(
        [sys.executable, "-c", _CRASH, str(tmp_path), when],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        timeout=30,
    )
    assert child.returncode == code, child.stderr
    assert source.read_text() == "new"
    assert parse_status(path.read_text()) == EXECUTING
    await repl._cmd_plan("--status")
    assert parse_status(path.read_text()) == EXECUTING
    await repl._cmd_plan("--resume")
    assert repl._plan_manager.waiting and not repl._permission_gate.state.plan_executing
    assert parse_status(path.read_text()) == WAITING
    assert repl._plan_checkpoint.changes == 1
    assert list(repl._plan_checkpoint.failed.values()) == (["pytest"] if when == "during" else [])
    assert repl._plan_checkpoint.in_flight == ("command" if when == "during" else "")
    assert source.read_text() == "new"
    instruction = plan_flow.before_turn(repl, "approve")
    assert ("interrupted operation" in instruction) == (when == "during")
    if when == "during":
        from velune.core.types.inference import ToolCall

        check = _command(0, directory=".", command="pytest")
        real_call = ToolCall(id="retry", name="execute_command", arguments=check.call.arguments)
        repl._plan_checkpoint.observe(repl._plan_manager, real_call, None)
        repl._plan_checkpoint.observe(repl._plan_manager, real_call, check)
        assert not repl._plan_checkpoint.unfinished()
    plan_flow.end_turn(repl)


async def test_cannot_take_over_a_live_plan(repl):
    from velune.permissions.plans import EXECUTING

    path = print_plan(repl)
    plan_flow.before_turn(repl, "approve")
    owner = repl._plan_manager
    try:
        repl._plan_manager = None
        await repl._cmd_plan("--resume")
        assert "Another Velune session" in repl.output.getvalue()
        assert repl._plan_manager.active is None
        assert parse_status(path.read_text()) == EXECUTING
    finally:
        owner.suspend()
