"""``delegate``: hand a self-contained research question to a read-only subagent.

The subagent runs its own bounded tool loop with the same model, but only with
tools that read: files, search, code navigation and git history. It cannot
write, run commands, use the network or delegate again, and its calls go
through the same permission gate as the parent's (so reading a secrets file
still asks). Only its final answer returns to the parent conversation, which
keeps long explorations ("where is auth handled, and how?") from filling the
main context window.

A delegate is built per chat turn with :func:`with_delegate`, bound to that
turn's provider, model and permission context; the shared registry (used by
council runs and background jobs) never contains it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from velune.tools.base.tool import BaseTool

_log = logging.getLogger("velune.tools.delegate")

# Tools a subagent may use: they only read, locally.
READ_ONLY_TOOLS = frozenset(
    {
        "read_file",
        "read_directory",
        "grep_files",
        "find_files",
        "semantic_code_search",
        "symbol_search",
        "go_to_definition",
        "find_references",
        "git_status",
        "git_diff",
        "git_log",
        "git_blame",
        "git_branch",
    }
)

MAX_TURNS = 8
TIMEOUT_S = 180.0
MAX_ANSWER_CHARS = 12_000
_MAX_RESULT_CHARS = 8_000

_SYSTEM = (
    "You are a research subagent working for another assistant inside a code workspace. "
    "Answer the task using only the read-only tools you have (reading files, searching, "
    "code navigation, git history). You cannot change anything. Be efficient: search before "
    "reading whole files. Finish with a concise answer that cites file paths and line numbers, "
    "quotes only the code that matters, and says clearly what you could not determine."
)


def read_only_registry(parent: Any):
    """A registry holding only the parent's read-only tools (never ``delegate``)."""
    from velune.tools.base.registry import ToolRegistry

    child = ToolRegistry()
    if parent is None:
        return child
    for name in parent.list_tools():
        if name in READ_ONLY_TOOLS:
            tool = parent.get(name)
            if tool is not None:
                child._tools[name] = tool
    return child


class Delegate(BaseTool):
    def __init__(
        self,
        provider: Any = None,
        model_id: str = "",
        ctx: Any = None,
        parent_registry: Any = None,
        *,
        max_turns: int = MAX_TURNS,
        timeout: float = TIMEOUT_S,
        on_usage: Callable[[Any], None] | None = None,
    ) -> None:
        self._on_usage = on_usage
        self._provider = provider
        self._model_id = model_id
        self._ctx = ctx
        self._registry = read_only_registry(parent_registry)
        self._max_turns = max_turns
        self._timeout = timeout

    def get_name(self) -> str:
        return "delegate"

    def get_description(self) -> str:
        return (
            "Give a self-contained research question to a read-only subagent and get back its "
            "findings. Use it for broad exploration that would take many reads or searches "
            "(e.g. 'find every place that validates tokens and explain the flow'), so the "
            "details stay out of this conversation. The subagent cannot change files or run "
            "commands. Write the task so it stands alone: it does not see this conversation."
        )

    def get_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "The question, with every detail the subagent needs",
                }
            },
            "required": ["task"],
        }

    def describe_actions(self, args: dict[str, Any], boundary: Any) -> list[Any]:
        from velune.permissions.actions import Action, ActionType

        return [Action(ActionType.READ, "<delegate>", "read-only research subagent")]

    async def execute(self, task: str = "", **_: Any) -> str:
        task = str(task or "").strip()
        if not task:
            raise ValueError("task is empty")
        if self._provider is None or not self._model_id:
            raise RuntimeError("delegate is unavailable: no model is bound to this turn")
        if not self._registry.list_tools():
            raise RuntimeError("delegate is unavailable: the read-only tools are not loaded yet")

        from velune.core.types.inference import InferenceRequest
        from velune.orchestration.tool_loop import ToolLoopRunner, approve_readonly_only

        runner = ToolLoopRunner(
            self._provider,
            self._registry,
            approver=approve_readonly_only,
            ctx=self._ctx,
            max_turns=self._max_turns,
            max_result_chars=_MAX_RESULT_CHARS,
        )
        request = InferenceRequest(
            model_id=self._model_id,
            messages=[
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": task},
            ],
            temperature=0.2,
        )
        try:
            result = await asyncio.wait_for(runner.run(request), timeout=self._timeout)
        except asyncio.CancelledError:
            raise
        except (TimeoutError, asyncio.TimeoutError) as exc:  # distinct classes on 3.10
            raise RuntimeError(
                f"the subagent did not finish within {self._timeout:.0f} seconds"
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"the subagent failed: {type(exc).__name__}: {exc}") from exc
        finally:
            if self._on_usage is not None:  # what a failed run spent counts too
                self._on_usage(runner.usage)

        answer = (result.content or "").strip()
        calls = len(result.invocations)
        if not answer:
            reason = "ran out of turns" if result.stop_reason == "max_turns" else "returned no text"
            return f"The subagent {reason} after {calls} tool calls without a final answer."
        if len(answer) > MAX_ANSWER_CHARS:
            answer = answer[:MAX_ANSWER_CHARS] + "\n[... subagent answer truncated ...]"
        return f"{answer}\n\n(subagent: {calls} tool calls, {result.turns} turns)"


def with_delegate(
    registry: Any,
    provider: Any,
    model_id: str,
    ctx: Any,
    on_usage: Callable[[Any], None] | None = None,
):
    """A per-turn copy of *registry* with a ``delegate`` bound to this turn. Never raises."""
    if registry is None:
        return registry
    try:
        from velune.tools.base.registry import ToolRegistry

        turn = ToolRegistry()
        turn._tools = dict(registry._tools)
        turn._tools["delegate"] = Delegate(provider, model_id, ctx, registry, on_usage=on_usage)
        return turn
    except Exception as exc:
        _log.debug("delegate not offered this turn: %s", exc)
        return registry
