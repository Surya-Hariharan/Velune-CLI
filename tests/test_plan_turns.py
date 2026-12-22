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
