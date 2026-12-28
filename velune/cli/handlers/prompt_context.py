"""Turn-level context assembly for the REPL chat path.

Replaces the ad-hoc mention/retrieval/budget concatenation that used to live
inline in ``VeluneREPL._handle_prompt`` with a single call into the
canonical :class:`~velune.context.assembler.ContextAssembler`, fed by the
subsystems the architecture was designed around but which the live prompt
path never reached: :class:`~velune.cognition.intent.IntentClassifier`
(budget/priority bias), :class:`~velune.memory.lifecycle.MemoryLifecycleManager`
(explicit memories, past turns and the code graph), and
:class:`~velune.repository.cognition.RepositoryCognitionService`'s cached
snapshot (repository structure + architectural drift).

Mentions and hook-injected system messages are handled by the caller
(``_handle_prompt``) exactly as before this module existed — they are
conversational turns, not retrieved context, so they flow into
``WORKING_MEMORY`` via ``repl._conversation`` rather than through here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from velune.cognition.intent import IntentClassifier, IntentType
from velune.context.assembler import ContextAssembler
from velune.context.budget import ContextBudget
from velune.context.sections import ContextAssemblyReport, ContextChunk, ContextSection
from velune.context.token_counter import estimate_tokens

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.core.types.model import ModelDescriptor

_log = logging.getLogger("velune.cli.handlers.prompt_context")

_RETRIEVAL_TIMEOUT_S = 2.0

# Tier-1 subsystems the turn path degrades without. Waited on briefly so a
# prompt typed during warm-up gets real context instead of silent emptiness.
_WARM_GATED_KEYS = ("runtime.retrieval", "runtime.memory_lifecycle")
_WARMUP_WAIT_S = 3.0
_REPO_SNAPSHOT_BASE_TOKENS = 2500
_REPO_SNAPSHOT_BIASED_TOKENS = 4000
# More changed lines than this and the summary is sent afresh instead.
_MAX_SUMMARY_CHANGES = 40

# Intents whose turn benefits most from deep retrieval, so they use the
# session mode's full retrieval_depth rather than a half-depth default.
_DEEP_RETRIEVAL_INTENTS = frozenset({IntentType.EXPLAIN, IntentType.QUESTION, IntentType.DEBUG})
_REPO_HEAVY_INTENTS = frozenset({IntentType.REFACTOR, IntentType.REVIEW})

# How much of the retrieval/working-memory split ContextBudget gives to
# retrieval, per intent — mirrors the existing repo_snapshot_budget/depth
# bias above rather than introducing a new mechanism. Intents needing more
# retrieved material get a larger share; DEBUG (needs conversational
# continuity — "what did we just try?") gets less. Unlisted intents keep
# ContextBudget's original fixed 0.55 default.
_RETRIEVAL_BUDGET_BIAS: dict[IntentType, float] = {
    IntentType.SEARCH: 0.7,
    IntentType.DEPENDENCY_ANALYSIS: 0.7,
    IntentType.ARCHITECTURE: 0.65,
    IntentType.REFACTOR: 0.6,
    IntentType.REVIEW: 0.6,
    IntentType.DEBUG: 0.45,
}


# Small local models treat a list of tools as a demand to use one, and some wrap
# their answer in a made-up tool call.
_LOCAL_MODEL_INSTRUCTIONS = (
    "\nReply to the user in plain text. Call a tool only when the request needs the "
    "workspace, a command or the web; answer greetings, questions about yourself and "
    "general questions directly. Never write your reply as JSON unless asked for JSON."
)


async def build_turn_context(
    repl: VeluneREPL, text: str, model: ModelDescriptor, reserved_tokens: int = 0
) -> tuple[list[dict], ContextAssemblyReport, IntentType, float]:
    """Assemble the message list for one chat turn via ``ContextAssembler``.

    ``text`` is the already mention-resolved, hook-transformed user prompt,
    and ``repl._conversation`` already has that turn appended (see
    ``_handle_prompt``). *reserved_tokens* is the part of the window the tool
    definitions take. Returns ``(messages, report, intent, confidence)``.
    """
    intent, confidence = IntentClassifier().classify_with_confidence(text)
    mode_config = repl._mode_manager.config
    workspace = Path(repl.container.get("runtime.workspace") or ".")

    await _await_memory_subsystems(repl)

    retrieval_bias = _RETRIEVAL_BUDGET_BIAS.get(intent, 0.55)
    budget = ContextBudget.for_chat(
        repl._mode_manager.current,
        model.context_length,
        retrieval_bias=retrieval_bias,
        reserved_tokens=reserved_tokens,
        local=bool(getattr(model, "is_local", False)),
    )
    repo_snapshot_budget = (
        _REPO_SNAPSHOT_BIASED_TOKENS
        if intent in _REPO_HEAVY_INTENTS
        else _REPO_SNAPSHOT_BASE_TOKENS
    )

    base_depth = max(1, mode_config.retrieval_depth)
    depth = base_depth if intent in _DEEP_RETRIEVAL_INTENTS else max(1, base_depth // 2)

    chunks: list[ContextChunk] = []

    # ── SYSTEM_PROMPT (always present, never trimmed) ────────────────────
    from velune.cli.handlers.tool_chat import is_small_talk

    system_text = (
        f"Velune session — mode: {repl._mode_manager.current.value}, model: {model.model_id}."
    )
    # A local model gets no tools for a bare greeting (see run_tool_chat), so it is
    # not told about them either: it would describe them instead of saying hello.
    local = bool(getattr(model, "is_local", False))
    if not (local and is_small_talk(text)):
        system_text += _execution_mode_instructions(repl, workspace)
    if local:
        system_text += _LOCAL_MODEL_INSTRUCTIONS
    # Project instructions (VELUNE.md / AGENTS.md / CLAUDE.md) ride in the
    # system prompt: never trimmed, and present on the plain streaming path too.
    from velune.context.instructions import load_project_instructions

    instructions = load_project_instructions(workspace)
    if instructions:
        system_text += "\n\n" + instructions.text
    pinned = await pinned_memories(repl.container)
    if pinned:
        system_text += "\n\n" + pinned
    chunks.append(
        ContextChunk(
            section=ContextSection.SYSTEM_PROMPT,
            content=system_text,
            token_count=estimate_tokens(system_text),
            source="session",
            trust_score=1.0,
            priority=1.0,
        )
    )

    # The four retrieval sources below are independent (none reads another's
    # output and none mutates `repl`), so they run concurrently instead of
    # serially: per-turn retrieval overhead becomes the *slowest* source rather
    # than the *sum* of all four. Each coroutine already guards itself and
    # returns empty on any failure, so gather never raises here. Results are
    # spliced back in the original section order to keep chunk ordering stable.
    #   - RETRIEVED_CONTEXT: hybrid file/code retrieval, planned by intent
    #   - RETRIEVED_CONTEXT: memories, past turns and the code graph
    #   - REPOSITORY_SNAPSHOT / ARCHITECTURAL_DRIFT
    hybrid_chunks, memory_chunks, repo_chunks = await asyncio.gather(
        _retrieve_hybrid(repl, text, depth, intent, confidence),
        retrieve_memory_context(
            repl.container,
            text,
            workspace,
            depth,
            budget.retrieval_allocation,
            session_id=str(getattr(repl, "_episodic_session_id", None) or ""),
            allow_local_turns=local,
            include_pinned=False,
        ),
        _repository_snapshot_chunks(repl, repo_snapshot_budget),
    )
    chunks.extend(hybrid_chunks)
    chunks.extend(memory_chunks)
    chunks.extend(repo_chunks)

    # ── WORKING_MEMORY: prior conversation turns ─────────────────────────
    conversation = repl._conversation
    if mode_config.context_compression and conversation:
        from velune.context.extractive import compress_conversation

        conversation = compress_conversation(
            conversation, max_tokens=mode_config.max_context_tokens
        )
        repl._conversation = conversation

    # The just-appended current turn becomes its own CURRENT_PROMPT chunk
    # below — excluding it here avoids sending the same text twice.
    history = (
        conversation[:-1]
        if conversation and conversation[-1].get("role") == "user"
        else conversation
    )
    for msg in history:
        content = msg.get("content", "")
        if not content:
            continue
        chunks.append(
            ContextChunk(
                section=ContextSection.WORKING_MEMORY,
                content=content,
                token_count=estimate_tokens(content),
                source=f"conversation:{msg.get('role', 'unknown')}",
                trust_score=1.0,
                priority=0.5,
                metadata={"role": msg.get("role", "unknown")},
            )
        )

    # ── CURRENT_PROMPT (always present, never trimmed, always last) ──────
    chunks.append(
        ContextChunk(
            section=ContextSection.CURRENT_PROMPT,
            content=text,
            token_count=estimate_tokens(text),
            source="user",
            trust_score=1.0,
            priority=1.0,
        )
    )

    assembled_context, report = ContextAssembler().assemble(chunks, budget, model)

    messages: list[dict] = []
    if assembled_context:
        messages.append({"role": "system", "content": assembled_context})
    messages.append({"role": "user", "content": text})

    return messages, report, intent, confidence


async def _await_memory_subsystems(repl: VeluneREPL) -> None:
    """Give Tier-1 memory/retrieval a brief chance to finish warming.

    Retrieval, memory, and repository cognition are warmed in the
    background so the prompt is interactive immediately. Every helper below
    degrades to an empty list when its subsystem is missing, and does so at
    ``debug`` level — so a prompt typed during the warm-up window silently got
    no memory, no retrieval, and no repository context, indistinguishable from
    "nothing relevant was found".

    ``ServiceContainer.wait_ready`` was built for exactly this and had no
    callers. The wait is short and only ever pays out on the first turn or two
    of a cold start; after that every key is already registered and each call
    returns immediately.
    """
    container = repl.container
    waiter = getattr(container, "wait_ready", None)
    if waiter is None:
        return

    pending = [key for key in _WARM_GATED_KEYS if not container.is_ready(key)]
    if not pending:
        return

    started = time.monotonic()
    results = await asyncio.gather(
        *(waiter(key, timeout=_WARMUP_WAIT_S) for key in pending),
        return_exceptions=True,
    )
    waited = time.monotonic() - started

    missing = [key for key, ok in zip(pending, results, strict=False) if ok is not True]
    if missing:
        _log.info(
            "Proceeding with reduced context after %.1fs: %s still warming.",
            waited,
            ", ".join(sorted(missing)),
        )
    else:
        _log.debug("Tier-1 memory subsystems became ready after %.2fs.", waited)


async def _retrieve_hybrid(
    repl: VeluneREPL, text: str, top_k: int, intent: IntentType, confidence: float
) -> list[ContextChunk]:
    """Query HybridRetriever, planning the fusion strategy from *intent* rather
    than always using the same fixed weights regardless of what's being asked."""
    try:
        retrieval = repl.container.get("runtime.retrieval")
    except Exception:
        return []
    if not retrieval:
        return []
    try:
        planner = (
            repl.container.get("runtime.retrieval_planner")
            if repl.container.has("runtime.retrieval_planner")
            else None
        )
        if planner is None:
            from velune.retrieval.planner import RetrievalPlanner

            planner = RetrievalPlanner()

        result = await asyncio.wait_for(
            planner.plan_and_retrieve(retrieval, intent, confidence, text, namespace=None),
            timeout=_RETRIEVAL_TIMEOUT_S,
        )
        # top_k from the planner's intent-tuned strategy takes priority; still
        # respect the caller's depth as an upper bound so mode_config.retrieval_depth
        # (OPTIMUS/NORMAL/GODLY) continues to cap retrieval breadth as before.
        if result.hits and top_k:
            result.hits = result.hits[:top_k]
    except Exception as exc:
        _log.debug("Hybrid retrieval failed (non-fatal): %s", exc)
        return []
    if not result or not result.hits:
        return []

    chunks: list[ContextChunk] = []
    for hit in result.hits:
        content = hit.document.content
        if not content:
            continue
        chunks.append(
            ContextChunk(
                section=ContextSection.RETRIEVED_CONTEXT,
                content=content,
                token_count=estimate_tokens(content),
                source=f"hybrid_retrieval:{hit.source.value}",
                trust_score=max(0.0, min(1.0, hit.score)),
                priority=0.5,
            )
        )
    return chunks


_MEMORY_SOURCE_LABELS = {
    "memory": "saved_memory",
    "episodic": "past_session",
    "kg": "knowledge_graph",
}
_MEMORY_SOURCE_PRIORITY = {"memory": 0.8, "episodic": 0.4, "kg": 0.6}


async def pinned_memories(container: Any) -> str:
    """The memories the user pinned, for the system prompt, or "" when there are none."""
    try:
        store = container.get("runtime.memory_store")
        if not store or not await store.wait_until_ready():
            return ""
        return (await store.pinned())[0]
    except Exception as exc:
        _log.debug("Pinned memories unavailable (non-fatal): %s", exc)
        return ""


async def retrieve_memory_context(
    container: object,
    text: str,
    workspace: Path,
    depth: int = 3,
    budget_tokens: int = 2000,
    *,
    session_id: str = "",
    allow_local_turns: bool = False,
    include_pinned: bool = True,
) -> list[ContextChunk]:
    """What Velune remembers that bears on *text*, as context chunks.

    Takes the DI container rather than the REPL, so ``velune ask`` recalls exactly what a
    chat turn does. See ``MemoryLifecycleManager.retrieve`` for the options; in particular
    *allow_local_turns* must stay off unless only local models will see the result.

    What the user saved is passed on as it is. Everything else (past replies, what the model
    saved, the code graph) can carry text from files or web pages, so it is marked as data.
    """
    from velune.swarm.setup import wrap_untrusted

    try:
        manager = container.get("runtime.memory_lifecycle")  # type: ignore[attr-defined]
    except Exception:
        return []
    if not manager:
        return []

    try:
        retrieved = await manager.retrieve(
            text,
            workspace_root=str(workspace),
            budget=budget_tokens,
            depth=depth,
            session_id=session_id,
            allow_local_turns=allow_local_turns,
            include_pinned=include_pinned,
        )
    except Exception as exc:
        _log.debug("MemoryLifecycleManager retrieval failed (non-fatal): %s", exc)
        return []

    chunks: list[ContextChunk] = []
    for result in retrieved.results:
        if not result.content:
            continue
        label = _MEMORY_SOURCE_LABELS.get(result.source_type, result.source_type)
        if result.trusted:
            content = f"The user asked you to remember: {result.content}"
        else:
            content = wrap_untrusted(container, f"{label} ({result.attribution})", result.content)
        chunks.append(
            ContextChunk(
                section=ContextSection.RETRIEVED_CONTEXT,
                content=content,
                token_count=estimate_tokens(content),
                source=label,
                trust_score=max(0.0, min(1.0, result.trust_score)),
                priority=_MEMORY_SOURCE_PRIORITY.get(result.source_type, 0.5),
                metadata={"vitality": result.vitality, "attribution": result.attribution},
            )
        )
    return chunks


async def _repository_snapshot_chunks(
    repl: VeluneREPL, max_snapshot_tokens: int
) -> list[ContextChunk]:
    """Cheap Repository Brain participation — reads the incremental pipeline cache.

    Uses ``RepositoryCognitionService.get_snapshot_fresh()``, which merges the
    dependency edges + API connection map that the background
    ``RepositoryIntelligenceEngine`` maintains incrementally onto the file/symbol
    snapshot. The plain ``get_snapshot()`` returns ``edges=[]`` and no
    ``api_map``, so those context sections rendered empty on every chat turn —
    the incremental cognition was computed but never surfaced. This does no
    per-turn reindexing: it's a cache read + merge, with a one-time full
    ``index()`` only on true cold start (then seeded for the fast path).
    """
    # The read is bounded by a timeout: on a cold cache it falls through to a
    # full repository index, and the first prompt in an unindexed repo must not
    # wait for the whole tree. The background auto-index warms the cache anyway,
    # so a timeout costs this turn some context, not the feature.
    from velune.swarm.setup import repository_texts, wrap_untrusted

    wrapped, wrapped_drift = await repository_texts(repl.container, max_snapshot_tokens)
    wrapped, changes = _keep_summary(repl, wrapped)
    chunks: list[ContextChunk] = []
    if changes:
        changes = wrap_untrusted(repl.container, "repository_changes", changes)
        chunks.append(
            ContextChunk(
                section=ContextSection.REPOSITORY_CHANGES,
                content=changes,
                token_count=estimate_tokens(changes),
                source="repository_cognition",
                trust_score=0.9,
                priority=0.6,
            )
        )
    if wrapped:
        chunks.append(
            ContextChunk(
                section=ContextSection.REPOSITORY_SNAPSHOT,
                content=wrapped,
                token_count=estimate_tokens(wrapped),
                source="repository_cognition",
                trust_score=0.9,
                priority=0.6,
            )
        )
    if wrapped_drift:
        chunks.append(
            ContextChunk(
                section=ContextSection.ARCHITECTURAL_DRIFT,
                content=wrapped_drift,
                token_count=estimate_tokens(wrapped_drift),
                source="repository_cognition",
                trust_score=1.0,
                priority=1.0,
            )
        )
    return chunks


@dataclass
class _SentSummary:
    """The repository summary this conversation started with."""

    workspace: str
    text: str
    history_length: int


def _keep_summary(repl: Any, current: str) -> tuple[str, str]:
    """The summary to send, and the lines that changed since it was first sent.

    The summary sits in front of the conversation, so a new version of it (one more
    uncommitted file is enough) would make a local engine read the whole conversation
    again. The first version is kept, and changes are sent after the history. It is
    replaced when that costs nothing (the history was cleared or compacted, or the
    workspace changed) or when too much of it is out of date.
    """
    workspace = str(repl.container.get("runtime.workspace") or "")
    length = len(repl._conversation)
    sent = getattr(repl, "_sent_summary", None)
    if (
        isinstance(sent, _SentSummary)
        and sent.workspace == workspace
        and length >= sent.history_length
    ):
        if not current:  # it could not be read in time this turn
            return sent.text, ""
        old, new = sent.text.splitlines(), current.splitlines()
        known, present = set(old), set(new)
        added = [line for line in new if line not in known]
        gone = [line for line in old if line not in present]
        if len(added) + len(gone) <= min(_MAX_SUMMARY_CHANGES, len(old) // 2):
            sent.history_length = length
            parts = []
            if added:
                parts.append("Now in the repository summary:\n" + "\n".join(added))
            if gone:
                parts.append("No longer in it:\n" + "\n".join(gone))
            return sent.text, "\n".join(parts)
    repl._sent_summary = _SentSummary(workspace, current, length) if current else None
    return current, ""


def _execution_mode_instructions(repl: Any, workspace: Path) -> str:
    """Tell the model what the current execution mode lets it do.

    Guidance only: what is actually allowed is enforced in code by the
    permission gate at the tool layer, whatever the model decides to try.
    """
    from velune.permissions import ExecutionMode

    mode = getattr(repl, "_execution_mode", None)
    if not isinstance(mode, ExecutionMode):
        return ""
    common = (
        f" Workspace: {workspace}. For files and folders use the filesystem tools "
        "(write_file, create_directory, delete_directory, move_path, delete_file) rather "
        "than shell commands; execute_command has no shell, so builtins such as mkdir, "
        "del or pipes are unavailable. For work with 3 or more steps, keep a checklist "
        "with todo_write and update it as you go. For related edits in one file, use "
        "edit_file with additional_edits. After changes, run relevant checks. Inspect "
        "failures before retrying. Report which checks ran and any that remain unverified."
    )
    if mode is ExecutionMode.AUTO:
        common += (
            " Outside the workspace nothing may be changed in AUTO: if the user wants that, "
            "tell them to switch to MANUAL (Shift+Tab) and ask again."
        )
    else:
        common += (
            " If the user asks for a location outside the workspace, still call the tool "
            "with the full path: Velune asks the user to allow it — never refuse or tell "
            "them to do it themselves."
        )
    plans = getattr(repl, "_plan_manager", None)
    if mode is ExecutionMode.PLAN and not (plans is not None and plans.executing):
        return (
            "\nExecution mode: PLAN. Investigate with read-only tools, then write a plan "
            "with the write_plan tool and stop. Do not change project files — those "
            "tools are refused until the user approves the plan." + common
        )
    if mode is ExecutionMode.PLAN:
        return (
            "\nExecution mode: PLAN (executing the approved plan). Carry out the plan's "
            "steps; changes outside the plan's files will require the user's approval." + common
        )
    if mode is ExecutionMode.AUTO:
        return (
            "\nExecution mode: AUTO. You may create, modify and delete files and run "
            "commands inside the workspace without asking; work step by step, run the "
            "tests, and fix failures before reporting. High-risk actions will still ask the "
            "user." + common
        )
    return (
        "\nExecution mode: MANUAL. Read and analyze freely; every change you make with a "
        "tool is shown to the user for approval first, so propose changes with the "
        "tools rather than asking for permission in text." + common
    )
