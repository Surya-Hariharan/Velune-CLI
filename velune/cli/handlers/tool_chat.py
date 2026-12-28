"""Native tool-calling glue for the REPL chat path.

Runs :class:`velune.orchestration.tool_loop.ToolLoopRunner` for a chat turn,
with the REPL's interactive approval UX and live tool-activity rendering.
Returns ``None`` whenever the tool path should not (or cannot) run, so the
caller falls back to the legacy streaming render — chat never breaks because
tools are unavailable.

Approval policy (per call):

- read-only scopes (``filesystem.read``, ``git.read``) — always auto-approved.
- ``execute_command`` — classified by :func:`velune.tools.safety.classify_command`:
  BLOCK verdicts are denied outright; SAFE verdicts auto-run when the session
  approval mode is ``safe``; everything else prompts.
- PLAN mode (``/plan``) — denies every non-read-only call without prompting.
- everything else (writes, git mutations, network, MCP) — prompts, with a
  per-session "always allow this tool" option.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from velune.cli.session_stats import SessionStats
from velune.core.types.inference import UsageTally

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.core.types.inference import InferenceRequest
    from velune.core.types.model import ModelDescriptor
    from velune.execution.diff_preview import FileDiff
    from velune.orchestration.tool_loop import ToolLoopResult

_log = logging.getLogger("velune.cli.handlers.tool_chat")


class TurnProviderError(Exception):
    """A provider/connectivity failure during a chat turn.

    Tags whether it's safe for the caller (``_handle_prompt``) to silently
    retry the same request against a *different* provider —only true when no
    tool has executed yet this turn. Once a tool ran, blindly retrying
    elsewhere would risk re-running its side effects (a second file write, a
    second git commit, ...), so that case must surface as a hard error
    instead of triggering automatic cross-provider fallback.
    """

    def __init__(
        self,
        original: Exception,
        *,
        safe_to_retry_elsewhere: bool,
        usage: UsageTally | None = None,
    ) -> None:
        super().__init__(str(original))
        self.original = original
        self.safe_to_retry_elsewhere = safe_to_retry_elsewhere
        self.usage = usage  # what the turn had already spent when it failed


# Human-readable verbs for tool cards: `● Write(velune/x.py)` instead of
# `● write_file {"file_path": ...}`. Unknown (e.g. MCP) tools show raw names.
_TOOL_VERBS: dict[str, str] = {
    "read_file": "Read",
    "read_directory": "List",
    "write_file": "Write",
    "edit_file": "Edit",
    "create_file": "Create",
    "delete_file": "Delete",
    "create_directory": "Create folder",
    "delete_directory": "Delete folder",
    "move_path": "Move",
    "write_plan": "Plan",
    "grep_files": "Search",
    "find_files": "Find",
    "semantic_code_search": "Search",
    "symbol_search": "Search",
    "go_to_definition": "Navigate",
    "find_references": "References",
    "execute_command": "Run",
    "web_fetch": "Fetch",
    "todo_write": "Todos",
    "remember": "Memory",
    "web_search": "Web search",
    "delegate": "Delegate",
    "terminal_history": "History",
    "git_status": "Git status",
    "git_diff": "Git diff",
    "git_log": "Git log",
    "git_blame": "Git blame",
    "git_branch": "Git branch",
    "git_commit": "Git commit",
    "git_checkout": "Git checkout",
    # No "git_push" entry: GitPushTool is intentionally not registered into
    # the autonomous tool loop (velune/tools/subsystems.py) — pushing to a
    # remote only happens through the explicit /push command, which has its
    # own approval flow. A label here would misleadingly imply the model can
    # call it directly.
}

_FILE_MUTATORS = {"write_file", "edit_file", "create_file", "delete_file"}
_SEARCH_TOOLS = {
    "grep_files",
    "find_files",
    "semantic_code_search",
    "symbol_search",
    "find_references",
}

_RESULT_STYLE = "class:conversation.tool.result"


def _relativize(target: str, workspace: Path | None) -> str:
    if workspace is None:
        return target
    try:
        return str(Path(target).resolve().relative_to(Path(workspace).resolve()))
    except Exception:
        return target


def _describe_call(name: str, arguments: Any, workspace: Path | None) -> tuple[str, str]:
    """(verb, primary argument) for a tool card title."""
    verb = _TOOL_VERBS.get(name, name)
    args = arguments if isinstance(arguments, dict) else {}
    target = ""
    for key in ("file_path", "path", "directory"):
        value = args.get(key)
        if isinstance(value, str) and value:
            target = _relativize(value, workspace)
            break
    if not target:
        for key in (
            "command",
            "pattern",
            "query",
            "url",
            "symbol",
            "task",
            # integration tools: the thing being acted on
            "container",
            "job_id",
            "integration",
            "table",
            "sql",
            "target",
        ):
            value = args.get(key)
            if isinstance(value, str) and value:
                target = value
                break
    target = " ".join(target.split())
    if len(target) > 80:
        target = target[:79] + "…"
    return verb, target


# Integration tool results are JSON. The event payload is cut at 2000 characters, so these
# read only the leading fields with regexes instead of parsing the whole document.
_INTEGRATION_RESULT = re.compile(
    r'^\{"ok": (true|false), "integration": "([^"]*)", "action": "([^"]*)"'
)
_INTEGRATION_ERROR = re.compile(r'"error": \{"code": "([a-z_]+)", "message": "((?:[^"\\]|\\.)*)"')
_ENABLE_RESULT = re.compile(r'^\{"enabled": (true|false), "integration": "([^"]*)"')


def _summarize_integration(result: str) -> list[tuple[str, str]] | None:
    """A readable row for an integration tool's JSON result, or None if it is not one."""
    found = _INTEGRATION_RESULT.match(result)
    if found:
        ok, integration, action = found.groups()
        if ok == "true":
            return [(_RESULT_STYLE, f"{integration} {action}: ok")]
        error = _INTEGRATION_ERROR.search(result)
        detail = "failed"
        if error:
            try:  # the message is a JSON string body: undo its escapes
                message = json.loads(f'"{error.group(2)}"')
            except ValueError:
                message = error.group(2)
            detail = f"{error.group(1)}: {message}"
        return [("class:conversation.tool.err", f"{integration} {action}: {detail}"[:160])]
    enabled = _ENABLE_RESULT.match(result)
    if enabled:
        flag, integration = enabled.groups()
        text = f"Enabled {integration}" if flag == "true" else f"Could not enable {integration}"
        return [(_RESULT_STYLE if flag == "true" else "class:conversation.tool.err", text)]
    return None


def _todo_items(data: dict[str, Any]):
    """The checklist a successful ``todo_write`` call set, or None."""
    if data.get("error"):
        return None
    try:
        from velune.tools.todo import parse_todos

        args = data.get("arguments")
        return parse_todos(args.get("todos") if isinstance(args, dict) else args)
    except Exception:
        return None


def _summarize_result(
    name: str, data: dict[str, Any], diff: FileDiff | None, target: str
) -> list[tuple[str, str]]:
    """Fragments for the `⎿` result row under a resolved tool card."""
    result = str(data.get("result") or "")
    first = result.splitlines()[0].strip() if result.strip() else ""
    if data.get("error"):
        if name == "execute_command" and data.get("exit_code") is not None:
            return [
                ("class:conversation.tool.err", f"Command exited with code {data['exit_code']}")
            ]
        return [("class:conversation.tool.err", (first or "failed")[:160])]
    integration_row = _summarize_integration(result)
    if integration_row is not None:
        return integration_row
    if name in _FILE_MUTATORS and diff is not None:
        from velune.execution.diff_preview import diff_stats

        added, removed = diff_stats(diff)
        label = target or str(diff.path)
        if diff.is_new_file:
            return [(_RESULT_STYLE, f"Created {label} with {added} lines")]
        if diff.is_deletion:
            return [(_RESULT_STYLE, f"Deleted {label}")]
        return [
            (
                _RESULT_STYLE,
                f"Updated {label} with {added} additions and {removed} removals",
            )
        ]
    if name == "web_search":
        hits = len(re.findall(r"^\d+\. ", result, flags=re.MULTILINE))
        return [(_RESULT_STYLE, f"{hits} results" if hits else (first or "No results")[:160])]
    if name == "remember":
        return [(_RESULT_STYLE, first)]  # whole: it ends with how to undo the save
    if name == "todo_write":
        items = _todo_items(data)
        if items is not None:
            from velune.tools.todo import progress

            return [(_RESULT_STYLE, progress(items) if items else "Cleared the checklist")]
    if name == "read_file":
        if len(result) >= 2000:  # event payload truncates; count would lie
            return [(_RESULT_STYLE, f"Read {target}".strip())]
        return [(_RESULT_STYLE, f"Read {len(result.splitlines())} lines")]
    if name in _SEARCH_TOOLS:
        matches = len([ln for ln in result.splitlines() if ln.strip()])
        return [(_RESULT_STYLE, f"Found {matches} matches" if matches else "No matches")]
    if first:
        return [(_RESULT_STYLE, first[:160])]
    return [(_RESULT_STYLE, "Done")]


# The whole message must be one of these: "hi, fix main.py" is a request.
_SMALL_TALK = re.compile(
    r"(?:(?:hi+|hello+|hey+|hiya|yo|greetings|good (?:morning|afternoon|evening|night)"
    r"|thanks|thank you|thx|bye|goodbye|see you)(?: (?:there|again|velune|all|everyone"
    r"|so much|very much|a lot))?[\s,.!?:)]*)+",
    re.IGNORECASE,
)


def is_small_talk(text: str) -> bool:
    """True when *text* is only a greeting, thanks or goodbye."""
    return bool(_SMALL_TALK.fullmatch(" ".join(text.split())))


#: All tool definitions take about 3,100 tokens. A window below this gets only the basic ones
#: (about 1,300), or the server refuses every message as too long.
_FULL_TOOLS_WINDOW = 8_192
_BASIC_TOOLS_WINDOW = 4_096
_BASIC_TOOLS = frozenset(
    {
        "read_file", "edit_file", "write_file", "grep_files", "read_directory",
        "execute_command", "write_plan",
    }
)  # fmt: skip


def _offered_tools(model: ModelDescriptor) -> frozenset[str] | None:
    """The tools a small window has room for; None means all of them."""
    window = int(model.context_length or 0)
    return _BASIC_TOOLS if 0 < window < _FULL_TOOLS_WINDOW else None


def tool_loop_available(repl: VeluneREPL, model: ModelDescriptor, provider: Any) -> bool:
    """Cheap gate: should this chat turn attempt the native tool loop?"""
    config = getattr(repl.runtime, "config", None)
    execution = getattr(config, "execution", None)
    if execution is not None and not getattr(execution, "native_tools", True):
        return False
    if (model.provider_id, model.model_id) in repl._tools_unsupported_models:
        return False
    if 0 < int(model.context_length or 0) < _BASIC_TOOLS_WINDOW:
        return False
    try:
        caps = provider.get_capabilities()
        if not getattr(caps, "supports_function_calling", False):
            return False
    except Exception:
        return False
    # Model-level veto, only when it is backed by measurement.
    #
    # The original code called ``.get("tool_use")`` on model.capabilities, which
    # is a ModelCapabilityProfile (a Pydantic model, not a dict). That raised
    # AttributeError on every turn and was swallowed below, so the veto never
    # fired. It cannot simply be switched to getattr, though: tool_use *defaults*
    # to CapabilityLevel.NONE and most discovery paths never set it — Ollama
    # builds a bare profile and populates only coding/reasoning — so honouring a
    # bare NONE would disable the tool loop for nearly every local model.
    #
    # ModelProfiler stamps "tool_use_demoted" when it demotes a model that
    # repeatedly failed the structured-output check. That flag is the only NONE
    # that means "measured as incapable" rather than "never assessed".
    try:
        if model.metadata.get("tool_use_demoted"):
            _log.info(
                "Model %s was demoted to tool_use=NONE by benchmarking; using the plain chat path.",
                model.model_id,
            )
            return False
    except Exception:
        pass
    # Tool registry is a Tier-1 (background) subsystem; before it's warm,
    # chat proceeds on the legacy path.
    try:
        return repl.container.get("runtime.tool_registry") is not None
    except Exception:
        return False


async def sync_context_window(repl: VeluneREPL, model: ModelDescriptor, provider: Any) -> None:
    """Update *model* to the window its provider will really run it with.

    Saved model records can be older than the current window (a smaller default,
    a changed Modelfile, another GPU), and everything downstream budgets from
    ``model.context_length``. Only Ollama reports one; never raises.
    """
    if not model.is_local or not hasattr(provider, "context_window"):
        return
    try:
        window = await provider.context_window(model.model_id)
    except Exception as exc:
        _log.debug("Context window unknown for %s: %s", model.model_id, exc)
        return
    if isinstance(window, int) and window > 0 and window != model.context_length:
        model.context_length = window
        tracker = getattr(repl, "_context_tracker", None)
        if tracker is not None and repl.active_model is model:
            tracker.max_tokens = window


def tool_definition_tokens(repl: VeluneREPL, model: ModelDescriptor, provider: Any) -> int:
    """Roughly how many tokens the tool definitions add to each request of a turn."""
    try:
        if not tool_loop_available(repl, model, provider):
            return 0
        from velune.orchestration.tool_loop import ToolLoopRunner

        runner = ToolLoopRunner(
            provider,
            repl.container.get("runtime.tool_registry"),
            mcp_registry=getattr(repl, "_mcp_registry", None),
            only=_offered_tools(model),
        )
        return len(json.dumps(runner.build_tool_definitions())) // 4
    except Exception as exc:
        _log.debug("Could not measure the tool definitions: %s", exc)
        return 0


def _max_result_chars(model: ModelDescriptor) -> int:
    """Longest tool result to send back: one file must not fill a small window.

    At about 4 characters per token this is an eighth of a local model's window.
    """
    if not model.is_local:
        return 16_000
    return min(16_000, max(2_000, int(model.context_length or 8_192) // 2))


def reset_integration_tools(repl: VeluneREPL) -> None:
    """Forget which integrations the model had enabled (a new conversation starts clean).

    Called wherever the conversation is reset. The model has no memory of having
    enabled anything in the new conversation, so it should start again from the
    discovery tools rather than carry unexplained tools (and their token cost).
    """
    source = getattr(repl, "_integration_tools", None)
    if source is not None:
        source.scope.reset()
    reset_todos(repl)


def todo_tool(repl: Any):
    """The session's ``todo_write`` tool, or None before the registry is warm."""
    try:
        registry = repl.container.get("runtime.tool_registry")
        return registry.get("todo_write") if registry is not None else None
    except Exception:
        return None


def reset_todos(repl: Any) -> None:
    """Clear the model's checklist: it belongs to the conversation that just ended."""
    tool = todo_tool(repl)
    if tool is not None and hasattr(tool, "reset"):
        tool.reset()


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    """The user's latest plain-text message."""
    for message in reversed(messages or []):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            return message["content"]
    return ""


def integration_source_factory(repl: VeluneREPL):
    """Builds integration tool sources for the model, or None when it is offered none.

    None means there is no resource manager, or ``resources.expose_to_model`` is off.
    """
    manager = getattr(repl, "_resource_manager", None)
    if manager is None:
        return None
    cfg = getattr(getattr(getattr(repl, "runtime", None), "config", None), "resources", None)
    if cfg is not None and not getattr(cfg, "expose_to_model", True):
        return None

    def build():
        from velune.resources.tools import IntegrationToolSource

        return IntegrationToolSource(manager, max_tools=int(getattr(cfg, "max_exposed_tools", 24)))

    return build


def _integration_source(repl: VeluneREPL, request: InferenceRequest, workspace: Path | None):
    """The session's integration tool source, primed for this run — or None.

    None means the model is offered no integration tools (see
    :func:`integration_source_factory`). The source (and which integrations the
    model has enabled) lives for the session; each run re-validates it against the
    current connectors and re-reads the workspace hints that *suggest*
    integrations. Nothing here grants any permission.
    """
    build = integration_source_factory(repl)
    if build is None:
        return None
    try:
        from velune.resources.discovery import scan_workspace

        source = getattr(repl, "_integration_tools", None)
        if source is None:
            source = build()
            repl._integration_tools = source
        source.begin_run(_last_user_text(request.messages)[:2000], scan_workspace(workspace))
        return source
    except Exception as exc:  # never let discovery break a chat turn
        _log.debug("Integration tools unavailable this turn: %s", exc)
        return None


async def run_tool_chat(
    repl: VeluneREPL,
    model: ModelDescriptor,
    provider: Any,
    request: InferenceRequest,
    intent_confidence: float | None = None,
) -> ToolLoopResult | None:
    """Run the chat turn through the tool loop; None means "use legacy path".

    A provider/model that rejects the tool payload on the *first* turn (HTTP
    400 from servers without tool support) is remembered for the session and
    the caller falls back to chat with a notice. Errors after tools have already executed
    are surfaced — silently rerunning the prompt could repeat side effects.

    *intent_confidence*, when given, lets the approver force a human check on
    a mutating call even when auto-accept/session-grants would otherwise skip
    it — see ``_make_approver``. ``None`` (the default, used by callers like
    ``/retry`` that don't have this turn's classification) disables that gate
    entirely rather than guessing.
    """
    from velune._compat import uncancel_task
    from velune.core.errors.provider import (
        InferenceError,
        InvalidRequestError,
        ModelNotFoundError,
        ProviderAuthenticationError,
        ProviderConnectionError,
        ProviderTimeoutError,
        RateLimitError,
        StreamInterruptedError,
    )
    from velune.orchestration.tool_loop import ToolLoopResult, ToolLoopRunner
    from velune.tools.base.tool import ToolCallContext

    if not tool_loop_available(repl, model, provider):
        return None

    # Small local models answer "Hello" with a tool call when tools are offered.
    # Offer none for a bare greeting; an empty list runs a single plain turn.
    small_talk = bool(model.is_local) and is_small_talk(_last_user_text(request.messages))
    if small_talk:
        request = request.model_copy(update={"tools": []})

    registry = repl.container.get("runtime.tool_registry")
    remember = registry.get("remember") if registry.has("remember") else None
    if remember is not None:
        remember.start_turn()
    workspace = repl.container.get("runtime.workspace")
    config = getattr(repl.runtime, "config", None)
    max_turns = getattr(getattr(config, "execution", None), "max_tool_turns", 10)
    from velune.permissions import ExecutionMode

    if current_execution_mode(repl) is ExecutionMode.AUTO or (
        getattr(getattr(repl, "_plan_manager", None), "executing", False)
    ):
        # Autonomous work (AUTO, or executing an approved plan) iterates:
        # edit → run tests → fix → re-run. The config cap still applies.
        max_turns = max(max_turns, 30)

    from pathlib import Path

    ctx = ToolCallContext(
        run_id=repl._session_id,
        actor="repl",
        workspace=Path(workspace) if workspace else None,
        hook_dispatcher=repl._hook_dispatcher,
        session_id=repl._episodic_session_id or repl._session_id,
    )

    ui = _ToolActivityUI(repl)
    gate = session_gate(repl, ui, intent_confidence=intent_confidence)
    ctx.gate = gate
    # This turn's registry also offers `delegate`, bound to this provider/model and
    # gate. A per-turn copy: the shared registry (council, background jobs) is untouched.
    from velune.tools.delegate import with_delegate

    delegated = UsageTally()
    registry = with_delegate(registry, provider, model.model_id, ctx, on_usage=delegated.merge)
    plan = getattr(repl, "_plan_manager", None)
    saved = getattr(repl, "_plan_checkpoint", None)

    def record_progress(call, result):
        if not plan.executing:
            return
        if result is not None:
            repl._plan_recorded = getattr(repl, "_plan_recorded", 0) + 1
        saved.observe(plan, call, result)

    runner = ToolLoopRunner(
        provider,
        registry,
        mcp_registry=repl._mcp_registry,
        approver=_make_approver(repl, ui, intent_confidence=intent_confidence),
        ctx=ctx,
        max_turns=max_turns,
        max_result_chars=_max_result_chars(model),
        on_event=ui.on_event,
        checkpoint=record_progress
        if saved is not None and getattr(plan, "executing", False)
        else None,
        dynamic_tools=_integration_source(repl, request, Path(workspace) if workspace else None),
        only=_offered_tools(model),
    )

    # Every file change this turn is journaled so /rewind can put it back.
    from velune.tools.filesystem.mutation import (
        TurnJournal,
        reset_active_journal,
        set_active_journal,
    )

    journal = TurnJournal()
    journal_token = set_active_journal(journal)
    try:
        async with repl._interrupts.foreground():
            try:
                result = await runner.run(request)
            finally:
                if getattr(getattr(repl, "_plan_manager", None), "executing", False):
                    repl._plan_calls = runner.executed_invocations
                runner.usage.merge(delegated)
                gate.boundary.clear_grants()
                reset_active_journal(journal_token)
                # Always replace the previous turn's journal, even with an empty one: /rewind
                # means "undo the most recent turn", and a turn that changed nothing must
                # not leave an older turn's changes behind it to be undone by mistake. This
                # also runs when the turn failed or was cancelled, so whatever it did change
                # before stopping stays rewindable and nothing else does.
                repl._last_turn_journal = journal
    except asyncio.CancelledError:
        if not repl._interrupts.consume_user_cancelled():
            raise
        task = asyncio.current_task()
        if task is not None:
            uncancel_task(task)
        ui.close()
        # Carry the already-executed calls out with the interrupt. Their side
        # effects are on disk, so dropping them would leave the transcript
        # claiming the turn never happened.
        executed = runner.executed_invocations
        return ToolLoopResult(
            content="",
            turns=0,
            invocations=executed,
            stop_reason="interrupted",
            usage=runner.usage,
        )
    except (
        ProviderConnectionError,
        ProviderAuthenticationError,
        RateLimitError,
        ModelNotFoundError,
        ProviderTimeoutError,
        StreamInterruptedError,
    ) as exc:
        # A reply stream that errored or was cut off (StreamInterruptedError) belongs here
        # too: it says nothing about whether the model can take tools.
        # The provider itself is the problem (down, rejected the key, rate-
        # limited, timed out, or the model id/endpoint doesn't exist) — not a
        # "this model can't do tools" signal, so this must not fall through to
        # the generic
        # InferenceError branch below, which would misclassify a deterministic
        # config problem as a permanent tool-payload rejection and demote the
        # model for the rest of the session. _handle_prompt decides whether to
        # retry elsewhere, gated on safe_to_retry_elsewhere so a turn that
        # already ran a tool never gets silently replayed against a different
        # provider.
        ui.close()
        executed = runner.executed_invocations
        raise TurnProviderError(
            exc, safe_to_retry_elsewhere=not executed, usage=runner.usage
        ) from exc
    except (InferenceError, InvalidRequestError) as exc:
        ui.close()
        if ui.any_tool_ran:
            # Tools already had side effects; do not silently replay the turn.
            raise
        if small_talk:
            return None  # no tools were sent, so this says nothing about tool support
        # A bad schema, oversized prompt or temporary server error says nothing
        # about support. Only a specific rejection warrants a chat-only retry.
        if not re.search(
            r"\b(?:does not support|doesn't support|unsupported)\s+"
            r"(?:tools\b|tool (?:use|calling)|function calling)|"
            r"(?:tools?|tool use|tool calling|function calling)\s+(?:(?:is|are) )?"
            r"(?:unsupported|not supported|not available)|"
            r"no endpoints?\b.{0,100}\bsupports? tools?",
            str(exc),
            re.IGNORECASE,
        ):
            raise
        repl._tools_unsupported_models.add((model.provider_id, model.model_id))
        repl.console.print(
            "This model rejected tool calling. Continuing in chat only. "
            "Use /model to choose a model that can work on files.",
            markup=False,
        )
        _log.info(
            "Provider rejected tool payload for %s; falling back to plain chat: %s",
            model.model_id,
            exc,
        )
        return None
    finally:
        ui.close()

    # Final answer: already on screen if the last turn streamed; otherwise
    # (non-streaming provider) render it now. The caller never prints.
    if result.content.strip() and not ui.last_turn_streamed:
        from velune.cli.rendering import CustomMarkdown

        repl.console.print(CustomMarkdown(result.content))
    return result


# ── Approval UX ─────────────────────────────────────────────────────────────


# Below one full keyword-signal hit (see IntentClassifier._score: hits/3,
# capped at 1.0) — not the same as the 0.5 "no signal at all, default to
# QUESTION" fallback in classify_with_confidence, which is a deliberate
# default rather than a sign of an ambiguous request.
_LOW_CONFIDENCE_THRESHOLD = 0.34


def current_execution_mode(repl: VeluneREPL):
    """The session's execution mode (MANUAL / PLAN / AUTO)."""
    from velune.permissions import ExecutionMode

    mode = getattr(repl, "_execution_mode", None)
    return mode if isinstance(mode, ExecutionMode) else ExecutionMode.MANUAL


def session_gate(repl: VeluneREPL, ui: _ToolActivityUI, intent_confidence: float | None = None):
    """The REPL's permission gate, created once per session and refreshed per turn.

    It keeps the session's "always allow this tool" grants
    (``repl._tool_session_grants``) and is re-pointed at the current mode,
    approval UI and audit sink on every turn.
    """
    from velune.permissions.boundary import Boundary
    from velune.permissions.gate import PermissionGate
    from velune.permissions.policy import PolicyState

    gate = getattr(repl, "_permission_gate", None)
    if gate is None:
        workspace = None
        try:
            workspace = repl.container.get("runtime.workspace")
        except Exception:
            pass
        gate = PermissionGate(
            state=PolicyState(),
            boundary=Boundary(Path(workspace) if workspace else Path.cwd()),
            session_grants=repl._tool_session_grants,
        )
        repl._permission_gate = gate
    gate.state.mode = current_execution_mode(repl)
    plans = getattr(repl, "_plan_manager", None)
    if plans is not None:
        plans.apply_to(gate.state)
    else:
        gate.state.plans_dir = gate.boundary.workspace_root / ".velune" / "plans"
        gate.state.plan_executing = False
        gate.state.plan_scope = frozenset()

    # A low-confidence intent classification means the request may have been
    # misread: a session "always allow" grant must not skip the human check.
    low_confidence = intent_confidence is not None and intent_confidence < _LOW_CONFIDENCE_THRESHOLD

    async def ask(tool_name: str, decision: Any) -> Any:
        return await _ask_decision(
            repl,
            ui,
            tool_name,
            decision,
            reason=(
                "This request looked ambiguous — confirming before it runs."
                if low_confidence
                else None
            ),
        )

    gate.ask = ask

    async def ask_batch(items: list) -> bool:
        return await _prompt_batch(repl, ui, items)

    gate.ask_batch = ask_batch
    gate.audit = lambda record: ui._emit_trace("permission.decision", "", record)
    gate.force_confirm = low_confidence
    return gate


async def run_user_command_tool(repl: VeluneREPL, tool: Any, **kwargs: Any) -> Any:
    """Run a tool for a slash command the user typed (``/push``, ``/pr``, ``/issue``).

    These used to call ``tool.execute()`` directly, skipping the permission
    layer entirely. Typing the command is itself the approval for ordinary
    actions (so they run as in AUTO), but high-risk ones — ``/push --force`` —
    still get an explicit confirmation, and every decision is audited.
    """
    from velune.permissions import ExecutionMode
    from velune.tools.base.tool import ToolCallContext, authorize_and_execute

    ui = _ToolActivityUI(repl)
    gate = session_gate(repl, ui)
    gate.state.mode = ExecutionMode.AUTO  # user-initiated: the command is the approval
    workspace = gate.boundary.workspace_root
    ctx = ToolCallContext(
        run_id=getattr(repl, "_session_id", "repl"),
        actor="user-command",
        workspace=workspace,
        permissions=set(tool.get_required_permissions()),
        gate=gate,
    )
    try:
        return await authorize_and_execute(tool, ctx, **kwargs)
    finally:
        gate.state.mode = current_execution_mode(repl)


def _make_approver(repl: VeluneREPL, ui: _ToolActivityUI, intent_confidence: float | None = None):
    """Tool-loop approver: records the call for the approval preview.

    The decision itself is made by the session's permission gate, which
    :func:`velune.tools.base.tool.authorize_and_execute` consults with the
    tool's described actions, so it sees exact targets, the execution mode and
    the workspace boundary. That now includes external MCP tools: the loop runs
    them through the same entry point (described as ``mcp.<server>.<tool>``
    integration actions), so there is no MCP-specific approval path here.
    """

    async def approver(name: str, arguments: dict[str, Any], permissions: set) -> bool:
        ui.pending_args[name] = arguments
        return True

    return approver


async def _ask_decision(
    repl: VeluneREPL,
    ui: _ToolActivityUI,
    tool_name: str,
    decision: Any,
    reason: str | None = None,
) -> Any:
    """Resolve a policy ASK with the user: normal preview, high-risk, or outside-workspace."""
    from velune.permissions.gate import Approval
    from velune.permissions.policy import MANUAL_REASON

    if decision.outside_workspace or decision.high_risk or any(a.secret for a in decision.actions):
        return await _prompt_sensitive(repl, ui, tool_name, decision)
    arguments = ui.pending_args.get(tool_name, {})
    if reason is None and decision.reason != MANUAL_REASON:
        reason = decision.reason
    allowed = await _prompt_approval(
        repl, ui, tool_name, arguments, reason=reason, decision=decision
    )
    return Approval.ALLOW_ONCE if allowed else Approval.DENY


async def _prompt_batch(repl: VeluneREPL, ui: _ToolActivityUI, items: list) -> bool:
    """One "approve all?" prompt for a turn's related, ordinary changes (MANUAL)."""
    from rich.panel import Panel

    from velune.cli.interactive import CANCEL, Option, is_interactive_tty, single_select

    ui.pause_status()
    gate = getattr(repl, "_permission_gate", None)
    root = gate.boundary.workspace_root if gate is not None else None
    lines = [f"The following {len(items)} changes are proposed:", ""]
    deletes = 0
    number = 0
    for _tool_name, decision in items:
        for action in decision.actions:
            number += 1
            target = _relativize(action.target, root) if root else action.target
            label = action.action_type.value.replace("_", " ").title()
            if action.action_type.value.startswith("DELETE"):
                deletes += 1
            extra = f" → {action.detail}" if action.detail else ""
            lines.append(f"  {number}. [bold]{label}[/bold] {target}{extra}")
    lines.append("")
    lines.append(
        "[dim]No files will be deleted.[/dim]"
        if deletes == 0
        else f"[yellow]{deletes} deletion(s) included.[/yellow]"
    )
    repl.console.print(
        Panel(
            "\n".join(lines),
            title="[yellow]Approve changes[/yellow]",
            border_style="yellow",
            padding=(0, 2),
        )
    )
    if not is_interactive_tty():
        return False
    try:
        answer = await single_select(
            "Approve all?",
            [Option(id="n", label="No — reject all"), Option(id="y", label="Yes — approve all")],
            docked=True,
        )
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        _log.debug("Batch approval prompt unavailable (%s)", exc)
        return False
    return answer is not CANCEL and answer == "y"


async def _prompt_sensitive(
    repl: VeluneREPL, ui: _ToolActivityUI, tool_name: str, decision: Any
) -> Any:
    """Separate, explicit confirmation for high-risk / outside-workspace / secret actions."""
    from rich.panel import Panel

    from velune.cli.interactive import Option, is_interactive_tty, single_select
    from velune.permissions.gate import Approval

    ui.pause_status()
    outside = decision.outside_workspace
    lines: list[str] = []
    for action in decision.actions:
        lines.append(f"[bold]{action.describe()}[/bold]")
        if action.reason:
            lines.append(f"  [dim]{action.reason}[/dim]")
    if outside:
        title = "[yellow]Access outside the workspace[/yellow]"
        gate = getattr(repl, "_permission_gate", None)
        if gate is not None:
            lines.append("")
            lines.append(f"[dim]Workspace: {gate.boundary.workspace_root}[/dim]")
        options = [
            Option(id="deny", label="Deny"),
            Option(id="once", label="Allow once"),
            Option(id="task", label="Allow for this task"),
        ]
    else:
        title = "[red]⚠ High-risk operation[/red]"
        options = [Option(id="deny", label="No"), Option(id="once", label="Yes — run it")]
    repl.console.print(
        Panel(
            "\n".join(lines),
            title=title,
            border_style="yellow" if outside else "red",
            padding=(0, 2),
        )
    )
    if not is_interactive_tty():
        return Approval.DENY
    try:
        answer = await single_select("Proceed?", options, subtitle=tool_name, docked=True)
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        _log.debug("Approval prompt unavailable (%s); denying %s", exc, tool_name)
        return Approval.DENY
    # Only an explicit choice allows anything: Esc (BACK), Ctrl+C and the rest all refuse.
    allowed = {"once": Approval.ALLOW_ONCE, "task": Approval.ALLOW_TASK}
    return allowed.get(answer, Approval.DENY)


async def _prompt_approval(
    repl: VeluneREPL,
    ui: _ToolActivityUI,
    name: str,
    arguments: dict[str, Any],
    reason: str | None = None,
    decision: Any = None,
) -> bool:
    """Interactive y/n/a prompt. Fails closed when no interactive stdin.

    *reason*, when given, is shown above the approval panel — used by the
    low-confidence gate in ``_make_approver`` to explain *why* a call that
    would normally have skipped the prompt (via --yes or a session grant)
    is being asked about anyway.
    """
    import json

    from rich.panel import Panel

    ui.pause_status()
    if reason:
        repl.console.print(f"[yellow]⚠[/yellow] [dim]{reason}[/dim]")
    diff = ui.compute_mutation_diff(name, arguments) if name in _FILE_MUTATORS else None
    if diff is not None:
        # File mutations get the actual diff, not raw JSON.
        from velune.execution.diff_preview import diff_stats

        added, removed = diff_stats(diff)
        verb, target = _describe_call(name, arguments, ui._workspace)
        repl.console.print(
            Panel(
                f"[bold]{verb}[/bold] {target or diff.path}  [dim](+{added} -{removed})[/dim]",
                title="[yellow]Tool approval required[/yellow]",
                border_style="yellow",
                padding=(0, 2),
            )
        )
        if ui._fullscreen_ui is not None:
            ui.show_diff(diff)
        else:
            from velune.execution.diff_preview import DiffPreview

            DiffPreview(repl.console).render_diff(diff)
        ui._diff_shown.add((name, str(diff.path)))
    else:
        args_preview = json.dumps(arguments, default=str, ensure_ascii=False)
        if len(args_preview) > 400:
            args_preview = args_preview[:400] + "…"
        repl.console.print(
            Panel(
                f"[bold]{name}[/bold]\n[dim]{args_preview}[/dim]",
                title="[yellow]Tool approval required[/yellow]",
                border_style="yellow",
                padding=(0, 2),
            )
        )
    # Routed through the shared prompt_toolkit widget, not rich.prompt.Prompt.
    # The old call did a blocking stdin read from inside the running fullscreen
    # application, which owns the terminal — two readers on one raw-mode stdin
    # split the user's keystrokes, so approvals hung or read as denials.
    from velune.cli.interactive import CANCEL, Option, is_interactive_tty, single_select

    if not is_interactive_tty():
        _log.debug("No interactive stdin; denying %s", name)
        if diff is not None:
            ui._diff_shown.discard((name, str(diff.path)))
        return False

    try:
        answer = await single_select(
            "Allow this tool call?",
            [
                Option(id="n", label="No — skip this call"),
                Option(id="y", label="Yes — allow once"),
                Option(id="a", label=f"Always — allow {name} for this session"),
            ],
            subtitle=name,
            docked=True,
        )
    except KeyboardInterrupt:
        # A real interrupt must abort the turn, not read as a silent denial.
        raise
    except Exception as exc:
        _log.debug("Approval prompt unavailable (%s); denying %s", exc, name)
        if diff is not None:
            ui._diff_shown.discard((name, str(diff.path)))
        return False

    if answer is CANCEL or answer is None:
        if diff is not None:
            ui._diff_shown.discard((name, str(diff.path)))
        return False
    if answer == "a":
        repl._tool_session_grants.add(name)
        return True
    approved = answer == "y"
    if not approved and diff is not None:
        # Denied: the call never starts, so the shown-marker would otherwise
        # leak onto the next (approved) write to the same file.
        ui._diff_shown.discard((name, str(diff.path)))
    return approved


# ── Live activity rendering ─────────────────────────────────────────────────


class _ToolActivityUI:
    """Console feedback for loop events.

    Model turns show a spinner until the first streamed token arrives, then a
    live-updating markdown render (same throttling approach as
    :class:`velune.cli.stream_renderer.StreamRenderer`). Tool calls render as
    one activity line each. ``last_turn_streamed`` tells the caller whether
    the final answer was already rendered live (so it must not print again).
    """

    _MIN_UPDATE_INTERVAL = 0.08  # seconds between Live refreshes

    def __init__(self, repl: VeluneREPL) -> None:
        self._console = repl.console
        self._container = repl.container
        # tool name → arguments of the call awaiting approval (preview source)
        self.pending_args: dict[str, Any] = {}
        self._run_id = getattr(repl, "_session_id", "")
        # When a fullscreen UI owns the terminal, `Live`/`console.status()`
        # render nothing visible at all (force_interactive=False suppresses
        # their redraw output) — route streaming/status through the
        # fullscreen UI's own begin_assistant/update_assistant/finish_assistant
        # instead, which is also how it gets the same markdown+syntax-
        # highlighted rendering as regular chat streaming, for free.
        self._fullscreen_ui = getattr(repl, "_fullscreen_ui", None)
        self._stream_text = ""
        self._status: Any | None = None
        self._live: Any | None = None
        self.any_tool_ran = False
        self._stats = getattr(repl, "_stats", None) or SessionStats()
        self.last_turn_streamed = False
        # Tool-card state, keyed by the provider's tool-call id.
        self._cards: dict[str, Any] = {}
        self._targets: dict[str, str] = {}
        self._pending_diffs: dict[str, FileDiff] = {}
        # (tool name, resolved path) pairs whose diff already rendered at
        # approval time — consumed (one-shot) at tool_end to avoid a repeat.
        self._diff_shown: set[tuple[str, str]] = set()
        try:
            ws = repl.container.get("runtime.workspace")
            self._workspace: Path | None = Path(ws) if ws else None
        except Exception:
            self._workspace = None

    # Runner events are synchronous callbacks on the loop task.
    def on_event(self, event: str, data: dict[str, Any]) -> None:
        if event == "turn":
            self.last_turn_streamed = False
            first = data.get("turn", 1) == 1
            if self._fullscreen_ui is not None:
                # Turn 1 opens the response block (◆ Velune + cycling verbs);
                # later turns just resume the spinner under the tool cards.
                if first:
                    self._fullscreen_ui.begin_assistant()
                else:
                    self._fullscreen_ui.begin_assistant("Continuing…", cycle=False)
            else:
                label = "Thinking…" if first else "Continuing…"
                self._start_status(f"[dim]{label}[/dim]")
        elif event == "content_delta":
            self._render_delta(data.get("text", ""))
        elif event == "turn_end":
            self._finish_live()
            self.pause_status()
        elif event == "tool_start":
            self._on_tool_start(data)
        elif event == "tool_end":
            self._on_tool_end(data)
        elif event == "tool_denied":
            self._on_tool_denied(data)

    # ── Tool cards ───────────────────────────────────────────────────

    def _emit_trace(self, event_type: str, call_id: str, data: dict[str, Any]) -> None:
        """Best-effort, fire-and-forget bus emission for observability.

        Council/sandbox runs already emit step-level events; a normal chat
        turn's native tool loop did not — ``velune logs`` could only ever
        show one truncated ``turn.completed`` per turn, with no visibility
        into which tools ran. Mirrors the fire-and-forget pattern
        ``execution/sandbox.py``'s ``emit_rejection`` already uses: ``on_event``
        is a synchronous callback, so this schedules the emit as a tracked
        background task rather than blocking the tool loop on it.
        """
        try:
            bus = self._container.get("runtime.bus")
        except Exception:
            return
        if bus is None:
            return
        try:
            from velune.events import Event

            event = Event(
                event_type=event_type,
                source="tool_chat",
                correlation_id=call_id or None,
                data=data,
            )
            loop = asyncio.get_running_loop()
        except Exception:
            return

        from velune.core.task_registry import track

        track(loop.create_task(bus.emit(event), name=f"trace_emit_{event_type}"))

    def _on_tool_start(self, data: dict[str, Any]) -> None:
        self.any_tool_ran = True
        name = str(data.get("name") or "")
        call_id = str(data.get("id") or "")
        arguments = data.get("arguments")
        verb, target = _describe_call(name, arguments, self._workspace)
        self._targets[call_id] = target
        self._emit_trace(
            "tool.started",
            call_id,
            {"run_id": self._run_id, "name": name, "target": target},
        )
        if name in _FILE_MUTATORS:
            diff = self.compute_mutation_diff(name, arguments)
            if diff is not None:
                self._pending_diffs[call_id] = diff
        if self._fullscreen_ui is not None:
            self._cards[call_id] = self._fullscreen_ui.add_tool_card(verb, target)
        else:
            shown = f"[dim]({target})[/dim]" if target else ""
            self._console.print(f"  [cyan]●[/cyan] [bold]{verb}[/bold]{shown}")

    def _on_tool_end(self, data: dict[str, Any]) -> None:
        name = str(data.get("name") or "")
        call_id = str(data.get("id") or "")
        error = bool(data.get("error"))
        if error:
            self._stats.tools_failed += 1
        else:
            self._stats.tools_ok += 1
        diff = self._pending_diffs.pop(call_id, None)
        target = self._targets.pop(call_id, "")
        summary = _summarize_result(name, data, diff, target)
        result_preview = str(data.get("result") or "")[:200]
        self._emit_trace(
            "tool.completed",
            call_id,
            {
                "run_id": self._run_id,
                "name": name,
                "target": target,
                "error": error,
                "duration_ms": data.get("duration_ms", 0),
                "result_preview": result_preview,
                "exit_code": data.get("exit_code"),
                "command": (data.get("arguments") or {}).get("command")
                if isinstance(data.get("arguments"), dict)
                else None,
            },
        )
        shown_key = (name, str(diff.path)) if diff is not None else None
        already_shown = shown_key in self._diff_shown if shown_key else False
        if shown_key and already_shown:
            self._diff_shown.discard(shown_key)  # one-shot: next call re-renders
        show_diff = diff is not None and not error and not already_shown

        if self._fullscreen_ui is not None:
            card = self._cards.pop(call_id, None)
            if card is None and self._cards:
                # Defensive: resolve the oldest unresolved card if ids drift.
                oldest = next(iter(self._cards))
                card = self._cards.pop(oldest)
            if card is not None:
                card.resolve(summary, error=error)
            else:
                self._fullscreen_ui.append_fragment_lines([[(_RESULT_STYLE, "  ⎿ "), *summary]])
            if show_diff:
                self.show_diff(diff)
        else:
            mark = "[red]✗[/red]" if error else "[green]✓[/green]"
            plain = "".join(text for _style, text in summary)
            self._console.print(
                f"    {mark} [dim]{plain} · {data.get('duration_ms', 0):.0f} ms[/dim]"
            )
            if show_diff:
                from velune.execution.diff_preview import DiffPreview

                DiffPreview(self._console).render_diff(diff)
        if name == "todo_write":
            self._show_checklist(data)

    def _show_checklist(self, data: dict[str, Any]) -> None:
        """Render the model's checklist under its card. Display only: never raises."""
        try:
            items = _todo_items(data)
            if not items:
                return
            styles = {
                "completed": "class:conversation.tool.result",
                "in_progress": "class:conversation.tool.name",
                "pending": "class:conversation.tool.result",
            }
            from velune.tools.todo import MARKS

            if self._fullscreen_ui is not None:
                self._fullscreen_ui.append_fragment_lines(
                    [[(styles[i.status], f"     {MARKS[i.status]} {i.content}")] for i in items]
                )
            else:
                from rich.markup import escape

                for i in items:
                    style = "bold" if i.status == "in_progress" else "dim"
                    self._console.print(
                        f"      [{style}]{MARKS[i.status]} {escape(i.content)}[/{style}]"
                    )
        except Exception as exc:
            _log.debug("Checklist render failed (non-fatal): %s", exc)

    def _on_tool_denied(self, data: dict[str, Any]) -> None:
        name = str(data.get("name") or "")
        call_id = str(data.get("id") or "")
        self._stats.tools_denied += 1
        self._pending_diffs.pop(call_id, None)
        self._targets.pop(call_id, None)
        self._emit_trace("tool.denied", call_id, {"run_id": self._run_id, "name": name})
        verb = _TOOL_VERBS.get(name, name)
        if self._fullscreen_ui is not None:
            self._fullscreen_ui.append_fragment_lines(
                [
                    [
                        ("class:conversation.tool.warn", "✗ "),
                        ("class:conversation.tool.name", verb),
                        (_RESULT_STYLE, " — denied"),
                    ]
                ]
            )
        else:
            self._console.print(f"  [yellow]✗ {verb} denied[/yellow]")

    def compute_mutation_diff(self, name: str, arguments: Any) -> FileDiff | None:
        """FileDiff for a file-mutation call, from pre-write disk state.

        Must run before the tool touches disk (tool_start / approval time).
        Any failure returns None — the card simply renders without a diff.
        """
        try:
            args = arguments if isinstance(arguments, dict) else {}
            file_path = args.get("file_path")
            if not isinstance(file_path, str) or not file_path:
                return None
            from velune.execution.diff_preview import FileDiff, compute_file_diff
            from velune.execution.path_guard import resolve_in_workspace

            workspace = self._workspace or Path.cwd()
            if name == "edit_file":
                from velune.tools.filesystem.edit import EditFile

                planned = EditFile(workspace=workspace).preview(args)
                if planned is None:
                    return None  # invalid edit: the tool reports why when it runs
                path, proposed = planned
                return compute_file_diff(path, proposed)
            path = resolve_in_workspace(file_path, workspace, label=name)
            if name == "create_file":
                return FileDiff(path, "", "", is_new_file=True, is_deletion=False)
            proposed = args.get("content", "") if name == "write_file" else ""
            if not isinstance(proposed, str):
                return None
            return compute_file_diff(path, proposed)
        except Exception:
            return None

    def _diff_fragments(self, diff: FileDiff) -> list[list[tuple[str, str]]]:
        from velune.cli.rendering.diff_fragments import render_diff_fragments

        try:
            width = max(40, int(self._fullscreen_ui._width()))
        except Exception:
            width = 100
        return render_diff_fragments(diff, width)

    def show_diff(self, diff: FileDiff) -> None:
        """Add a diff to the transcript, laid out again if the terminal is resized."""
        from velune.cli.rendering.diff_fragments import render_diff_fragments

        self._fullscreen_ui.append_fragment_lines(
            self._diff_fragments(diff),
            render=lambda width: render_diff_fragments(diff, max(40, width)),
        )

    def note(self, markup: str) -> None:
        self.pause_status()
        self._console.print(f"  {markup}")

    # ── Streaming text ───────────────────────────────────────────────

    def _render_delta(self, text: str) -> None:
        if not text:
            return
        self.last_turn_streamed = True

        if self._fullscreen_ui is not None:
            self._stream_text += text
            self._fullscreen_ui.update_assistant(self._stream_text)
            return

        if self._live is None:
            self.pause_status()
            try:
                from velune.cli.rendering import MarkdownLiveStream

                # Finished blocks go to scrollback once; only the tail is redrawn.
                self._live = MarkdownLiveStream(
                    self._console, min_interval=self._MIN_UPDATE_INTERVAL
                )
            except Exception:
                self._live = None
                return
        try:
            self._live.append(text)
        except Exception:
            pass

    def _finish_live(self) -> None:
        if self._fullscreen_ui is not None:
            # Always call update_assistant, even with empty text — a tool-only
            # turn (content_delta never fired) must overwrite the fullscreen
            # UI's own `_stream_text`, which `begin_assistant()` seeded with a
            # thinking-word placeholder ("Cooking…", "Mapping…", …). Skipping
            # this call when self._stream_text is empty (the previous
            # behavior) left that placeholder in place, and
            # finish_assistant()'s final render then displayed it as though
            # it were the actual response — a silently empty turn rendered as
            # a permanently "stuck" thinking word. update_assistant("", ...)
            # renders the fullscreen UI's own empty-response fallback instead.
            self._fullscreen_ui.update_assistant(self._stream_text, final=True)
            self._fullscreen_ui.finish_assistant()
            self._stream_text = ""
            return
        if self._live is not None:
            try:
                self._live.finish()
            except Exception:
                pass
        self._live = None

    # ── Spinner ──────────────────────────────────────────────────────

    def _start_status(self, label: str) -> None:
        self.pause_status()
        try:
            self._status = self._console.status(label)
            self._status.start()
        except Exception:
            self._status = None

    def pause_status(self) -> None:
        if self._status is not None:
            try:
                self._status.stop()
            except Exception:
                pass
            self._status = None

    def close(self) -> None:
        self._finish_live()
        self.pause_status()
        # Interrupt/teardown: any card still spinning resolves as interrupted
        # so the next turn starts from a settled transcript.
        for card in list(self._cards.values()):
            try:
                card.cancel("Interrupted")
            except Exception:
                pass
        self._cards.clear()
        self._pending_diffs.clear()
        self._targets.clear()
        if self._fullscreen_ui is not None:
            self._fullscreen_ui.cancel_live_cards()
