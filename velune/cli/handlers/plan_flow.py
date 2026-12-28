"""Plan-mode turn flow: plan → (revise)* → explicit approval → execute → report.

``before_turn`` decides what this message means in PLAN mode (a new task, a
revision, or the approval) and tells the model through a system message.
``after_turn`` records a plan the model wrote and shows its summary — or, after an
execution turn, marks the plan DONE if the turn really carried it out and pauses it
otherwise. ``end_turn`` pauses a plan whose turn was interrupted or failed, and
``offer_choices`` asks what to do with a new plan. What the model may *do* is
enforced by the permission policy, not by these messages.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from velune.cli.handlers.plan_checkpoint import Checkpoint, fingerprint
from velune.orchestration.progress import TurnProgress
from velune.permissions import ExecutionMode
from velune.permissions.plans import PLAN_TEMPLATE, PlanManager, is_approval

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL


def plan_manager(repl: VeluneREPL) -> PlanManager:
    pm = getattr(repl, "_plan_manager", None)
    if pm is None:
        workspace = None
        try:
            workspace = repl.container.get("runtime.workspace")
        except Exception:
            pass
        pm = PlanManager(Path(workspace) if workspace else Path.cwd())
        repl._plan_manager = pm
    return pm


def _rel(pm: PlanManager, path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return str(path.relative_to(pm.workspace))
    except ValueError:
        return str(path)


_INSTRUCTION_PREFIXES = (
    "PLAN MODE.",
    "The user APPROVED the plan",
    "The user is REVISING the plan",
)


def drop_stale_instructions(conversation: list[dict]) -> None:
    """Remove plan instructions left by a turn that ended early (error, Ctrl+C).

    Matched by their fixed opening text rather than an extra marker key, since
    unknown message keys get sent to (and rejected by) strict providers.
    """
    for index in range(len(conversation) - 1, -1, -1):
        message = conversation[index]
        content = message.get("content") if isinstance(message, dict) else None
        if (
            message.get("role") == "system"
            and isinstance(content, str)
            and content.startswith(_INSTRUCTION_PREFIXES)
        ):
            del conversation[index]


def before_turn(repl: VeluneREPL, text: str) -> str | None:
    """Return a system instruction for this turn (or None outside PLAN mode)."""
    if getattr(repl, "_execution_mode", None) is not ExecutionMode.PLAN:
        return None
    pm = plan_manager(repl)
    pm.begin_turn()
    repl._plan_calls = []
    repl._plan_recorded = 0
    repl._plan_offer = False
    if pm.waiting and is_approval(text):
        checkpoint = getattr(repl, "_plan_checkpoint", None)
        if checkpoint is not None:
            try:
                if (
                    pm.active is None
                    or checkpoint.name != pm.active.stem
                    or checkpoint.digest != fingerprint(pm, pm.active)
                ):
                    raise ValueError
            except (OSError, ValueError, RuntimeError):
                pm.forget()
                repl._plan_checkpoint = None
                _sync(repl)
                repl.console.print(
                    "Plan changed since review. Approval cancelled. Request a new plan."
                )
                return "PLAN MODE. Approval cancelled because the plan changed. Stop and request a new review."
        try:
            pm.approve(checkpoint.digest if checkpoint else None)
        except (OSError, RuntimeError, ValueError):
            repl.console.print("Plan changed or is in use. Approval cancelled.")
            return "PLAN MODE. Approval cancelled. Stop and request a new review."
        continuation = ""
        if checkpoint and (checkpoint.changes or checkpoint.unfinished()):
            continuation = (
                f" Earlier execution recorded {checkpoint.summary()}. Inspect current files and git diff "
                "before editing. Skip completed steps. Recheck unresolved commands in their original "
                "directories and update the checklist. Do not replay side effects blindly."
            )
            if checkpoint.in_flight:
                continuation += (
                    " Verify the interrupted operation before deciding whether to retry it."
                )
        repl.console.print(
            f"[green]✓ Plan approved[/green] [dim]— executing {_rel(pm, pm.active)}. "
            "Changes outside the plan's files will ask first.[/dim]"
        )
        return (
            f"The user APPROVED the plan at {pm.active}. Execute it now: read it, follow "
            "its Execution Order, make the changes with the tools, run its tests/validation, "
            "and fix failures. Only the files in its Files Affected table are pre-approved; "
            "anything else needs the user's approval. Finish with a short report of what "
            "was done and the validation results." + continuation
        )
    if pm.waiting:
        return (
            f"The user is REVISING the plan at {pm.active} (it has not been approved). "
            "Read the plan, apply the requested changes, save it again with write_plan "
            f"using name '{pm.active.stem if pm.active else 'plan'}', then stop. Do not "
            "change any project files."
        )
    return (
        "PLAN MODE. Investigate with read-only tools (read files, search, git status/diff, "
        "read-only commands). Then you MUST save the plan by calling the write_plan tool "
        "(do not just print it), using exactly these sections, and stop — do not change "
        "project files:\n" + PLAN_TEMPLATE
    )


def looks_like_plan(text: str) -> bool:
    """A plan printed as text: at least two of the template's main sections."""
    lowered = text.lower()
    markers = ("## files affected", "## proposed changes", "## execution order", "## objective")
    return sum(marker in lowered for marker in markers) >= 2


def _is_full_plan(text: str) -> bool:
    """Enough of a plan to replace a saved one: quoting two of its sections is not."""
    lowered = text.lower()
    return all(
        f"## {name}" in lowered for name in ("objective", "files affected", "execution order")
    )


def save_text_plan(pm: PlanManager, text: str) -> Path:
    """Save a plan the model printed instead of calling write_plan.

    It revises the plan that is waiting, if any, and never overwrites another plan's file.
    """
    import re

    from velune.permissions.plans import WAITING, parse_status, set_status, slugify

    if pm.waiting and pm.active is not None:
        path = pm.active
    else:
        title = re.search(r"^##\s*Objective\s*\n+(.+)$", text, re.M | re.I)
        name = slugify(title.group(1)[:50] if title else "plan")
        path = pm.plans_dir / f"{name}.md"
        number = 2
        while path.exists():
            path = pm.plans_dir / f"{name}-{number}.md"
            number += 1
    pm.plans_dir.mkdir(parents=True, exist_ok=True)
    body = text if parse_status(text) == WAITING else set_status(text, WAITING)
    path.write_text(body.rstrip() + "\n", encoding="utf-8")
    return path


#: Tools that keep notes for the agent; calling one carries out no step of a plan.
_NOTE_TOOLS = frozenset({"write_plan", "todo_write"})


def _changed_something(repl: VeluneREPL, invocations: list[Any]) -> bool:
    """Whether any tool call that does more than read or look something up succeeded."""
    from velune.tools.base.tool import ToolPermission

    passive = {
        ToolPermission.FILESYSTEM_READ,
        ToolPermission.GIT_READ,
        ToolPermission.INTEGRATION_READ,
        ToolPermission.NETWORK_ACCESS,
        ToolPermission.MEMORY_WRITE,
    }
    try:
        registry = repl.container.get("runtime.tool_registry")
    except Exception:
        registry = None
    for invocation in invocations:
        name = invocation.call.name
        if invocation.error or name in _NOTE_TOOLS:
            continue
        tool = registry.get(name) if registry is not None and registry.has(name) else None
        needs = tool.get_required_permissions() if tool is not None else None
        if not needs or not needs <= passive:
            return True
    return False


def _unfinished_reason(repl: VeluneREPL, outcome: Any) -> str | None:
    """Why an execution turn did not carry out the plan, or None if it did."""
    stop_reason = getattr(outcome, "stop_reason", None)
    if stop_reason == "max_turns":
        return "the turn reached its tool limit before the work was finished"
    if stop_reason == "repeated_failure":
        return "the same step kept failing"
    calls = getattr(outcome, "invocations", None) or []
    checkpoint = getattr(repl, "_plan_checkpoint", None)
    unfinished = (
        checkpoint.unfinished() if checkpoint else TurnProgress.from_calls(calls).unfinished()
    )
    if unfinished:
        return unfinished
    if not _changed_something(repl, calls):
        return "the model did not change or run anything"
    return None


def _save_checkpoint(repl: VeluneREPL, pm: PlanManager) -> None:
    checkpoint = getattr(repl, "_plan_checkpoint", None)
    try:
        if checkpoint is None:
            checkpoint = Checkpoint.for_plan(pm)
            repl._plan_checkpoint = checkpoint
        if pm.active is None or fingerprint(pm, pm.active) != checkpoint.digest:
            raise ValueError
        checkpoint.save(pm)
    except (OSError, ValueError, RuntimeError):
        repl.console.print("Plan progress could not be saved for restart.")


def _clear_checkpoint(repl: VeluneREPL, pm: PlanManager) -> None:
    checkpoint = getattr(repl, "_plan_checkpoint", None)
    if checkpoint is not None:
        try:
            checkpoint.remove(pm)
        except OSError:
            pass
    repl._plan_checkpoint = None


def _report_pause(repl: VeluneREPL, pm: PlanManager, reason: str) -> None:
    _sync(repl)
    _save_checkpoint(repl, pm)
    repl.console.print(
        f"[yellow]Plan paused[/yellow] [dim]— {reason}. {_rel(pm, pm.active)} is waiting again: "
        "reply [bold]approve[/bold] to continue, or describe changes to revise.[/dim]"
    )


def _sync(repl: VeluneREPL) -> None:
    """Make the permission state and the status-bar badge match the plan now."""
    from velune.cli.execution_modes import set_execution_mode

    set_execution_mode(repl, repl._execution_mode, announce=False)


def end_turn(repl: VeluneREPL) -> None:
    """Pause a plan that is still executing when its turn is over (Ctrl+C or an error)."""
    pm = getattr(repl, "_plan_manager", None)
    if pm is not None and pm.suspend():
        checkpoint = getattr(repl, "_plan_checkpoint", None)
        if checkpoint:
            checkpoint.update(
                getattr(repl, "_plan_calls", [])[getattr(repl, "_plan_recorded", 0) :]
            )
        repl._plan_calls = []
        _report_pause(repl, pm, "the turn was interrupted")


def reset_plan(repl: VeluneREPL) -> None:
    """Forget the plan of a conversation that is being replaced. Its file is kept."""
    pm = getattr(repl, "_plan_manager", None)
    if pm is None:
        return
    pm.suspend()
    repl._plan_checkpoint = None
    repl._plan_calls = []
    repl._plan_manager = None
    repl._plan_offer = False
    _sync(repl)


async def offer_choices(repl: VeluneREPL) -> bool:
    """Ask what to do with the plan just written. True means the user chose to run it."""
    if not getattr(repl, "_plan_offer", False):
        return False
    repl._plan_offer = False
    from velune.cli.interactive import Option, is_interactive_tty, single_select

    pm = plan_manager(repl)
    if not is_interactive_tty() or not pm.waiting:
        return False
    choice = await single_select(
        "What should happen with this plan?",
        [
            Option("keep", "Keep for later", "Nothing runs; reply approve when you are ready"),
            Option("run", "Approve and run", "Carry out the plan now"),
            Option("revise", "Revise", "Describe what to change"),
            Option("discard", "Discard", "Drop this plan"),
        ],
        docked=True,
    )
    if choice == "run":
        return True
    if choice == "revise":
        repl.console.print("[dim]Type what the plan should change.[/dim]")
    elif choice == "discard":
        name = _rel(pm, pm.active)
        pm.discard()
        _clear_checkpoint(repl, pm)
        _sync(repl)
        repl.console.print(f"[dim]Plan discarded. {name} is kept, marked DISCARDED.[/dim]")
    return False


def after_turn(repl: VeluneREPL, assistant_text: str, outcome: Any = None) -> None:
    """Update the plan from what the turn did. *outcome* is its ToolLoopResult, if tools ran."""
    if getattr(repl, "_execution_mode", None) is not ExecutionMode.PLAN:
        return
    pm = plan_manager(repl)
    if pm.executing:
        checkpoint = getattr(repl, "_plan_checkpoint", None)
        if checkpoint:
            calls = getattr(outcome, "invocations", None) or getattr(repl, "_plan_calls", [])
            checkpoint.update(calls[getattr(repl, "_plan_recorded", 0) :])
            repl._plan_calls = []
        reason = _unfinished_reason(repl, outcome)
        if reason is not None:
            pm.suspend()
            _report_pause(repl, pm, reason)
            return
        pm.finish(assistant_text)
        _clear_checkpoint(repl, pm)
        _sync(repl)
        repl.console.print(
            f"[green]Plan complete[/green] [dim]— results written to {_rel(pm, pm.active)} "
            "(status DONE). Describe the next task to plan another.[/dim]"
        )
        return
    written = pm.newest_written_this_turn()
    printed = _is_full_plan if pm.waiting else looks_like_plan
    if written is None and printed(assistant_text):
        # The model printed the plan instead of calling write_plan. Velune saves
        # it itself (its own plans dir) so the approve/revise flow still works.
        written = save_text_plan(pm, assistant_text)
    if written is None:
        note = (
            f"{_rel(pm, pm.active)} is unchanged and still waiting"
            if pm.waiting
            else ("ask for a plan to get one you can approve")
        )
        repl.console.print(f"[dim]No plan was saved this turn — {note}.[/dim]")
        return
    revised = pm.active is not None and written == pm.active
    pm.record_new(written)
    repl._plan_checkpoint = None
    _save_checkpoint(repl, pm)
    repl._plan_offer = True
    _sync(repl)
    counts = pm.summary()
    verb = "updated" if revised else "created"
    repl.console.print(
        f"[bold]Plan {verb}:[/bold] {_rel(pm, written)}\n"
        f"  Modify {counts['modify']} · Create {counts['create']} · "
        f"Delete {counts['delete']} · Tests {counts['tests']}\n\n"
        "[bold]Waiting for approval.[/bold] "
        "[dim]Reply [bold]approve[/bold] to execute, or describe changes to revise.[/dim]"
    )
