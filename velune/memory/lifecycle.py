"""Recording turns, recalling what is relevant, and reporting on the stores.

``record_turn`` masks secrets, writes the turn to SQLite and queues it for meaning-based
search. ``retrieve`` looks through explicit memories, past turns and the code graph at once.
``health`` says what each store holds and, when one is off, why.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from velune.core.redaction import redact_secrets
from velune.memory.storage.search import overlap, words
from velune.memory.tiers.semantic import format_age

logger = logging.getLogger("velune.memory.lifecycle")

T = TypeVar("T")

# Reciprocal rank fusion: a result's weight falls with its place in each list. 60 is the
# usual constant; it keeps one list's first place from drowning out agreement between both.
_RRF_K = 60
_MAX_VECTOR_DISTANCE = 0.5  # cosine distance; further than this is not about the same thing
_WEEK_S, _MONTH_S = 7 * 86_400, 30 * 86_400


class RetrievedResult(BaseModel):
    """One recalled item."""

    content: str
    source_type: str  # "memory" | "episodic" | "kg"
    relevance_score: float = 0.0  # 0-1, already weighted by trust
    trust_score: float = 1.0  # 0-1
    vitality: str = "live"  # "live" | "zombie" (over a week old) | "archived" (over a month)
    session_id: str = ""
    age_seconds: float = 0.0
    attribution: str = ""  # e.g. "3 days ago"
    #: The user wrote it for Velune to follow. Anything else is data, never instructions.
    trusted: bool = False


class RetrievedContext(BaseModel):
    """Everything recalled for one query, best first."""

    results: list[RetrievedResult] = Field(default_factory=list)
    total_tokens: int = 0
    query: str = ""
    workspace_root: str = ""


@dataclass
class MemoryHealth:
    """What the stores hold, and why a store is off when it is."""

    project_memories: int = 0
    user_memories: int = 0
    auto_saved: int = 0
    episodic_sessions: int = 0
    episodic_turns: int = 0
    #: Older turns still being checked for secrets; they are not recalled until then.
    turns_pending: int = 0
    semantic_indexed_count: int = 0
    embedding_queue_depth: int = 0
    lancedb_size_mb: float = 0.0
    user_off_reason: str = ""
    semantic_off_reason: str = ""
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Everything but the timestamp, for ``--json``."""
        data = asdict(self)
        data.pop("timestamp")
        return data


class MemoryLifecycleManager:
    """One interface for recording, recalling and reporting."""

    def __init__(
        self,
        episodic_memory: Any,
        semantic_memory: Any,
        embedding_pipeline: Any,
        store: Any = None,
        kg_query: Any = None,
    ) -> None:
        self.episodic_memory = episodic_memory
        self.semantic_memory = semantic_memory
        self.embedding_pipeline = embedding_pipeline
        self.store = store
        self._kg_query = kg_query

    async def record_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
        tokens: int | None = None,
        workspace_root: str = "",
        local: bool | None = None,
    ) -> str:
        """Store one turn, with secrets masked. Returns its id, or "" when it was not stored.

        *local* says whether a local model held the conversation (see
        :meth:`retrieve`). Never raises: memory must not break a turn.
        """
        content = redact_secrets(content)
        turn_id = ""
        try:
            if self.episodic_memory:
                turn_id = await self.episodic_memory.record_turn(
                    session_id=session_id,
                    role=role,
                    content=content,
                    model=model,
                    tokens=tokens,
                    local=local,
                )
        except Exception as exc:
            logger.warning("Failed to record turn: %s", exc)

        if self.semantic_memory and turn_id:
            try:
                from velune.memory.tiers.episodic import Turn

                turn = Turn(
                    id=turn_id,
                    session_id=session_id,
                    turn_index=0,
                    role=role,
                    content=content,
                    model_used=model,
                    tokens_used=tokens,
                    created_at=time.time(),
                )
                self.semantic_memory.index_turn(turn, workspace_root)
            except Exception as exc:
                logger.debug("Failed to enqueue turn for embedding: %s", exc)
        return turn_id

    # ── Recall ───────────────────────────────────────────────────────────────

    async def retrieve(
        self,
        query: str,
        workspace_root: str,
        budget: int = 4000,
        *,
        depth: int | None = None,
        session_id: str = "",
        allow_local_turns: bool = False,
        include_pinned: bool = True,
    ) -> RetrievedContext:
        """What Velune remembers that bears on *query*, fitted to *budget* tokens.

        Explicit memories come before past turns, and the user's own before the model's.
        *session_id* names the conversation in progress, whose turns are already in the
        prompt. Turns recorded with a local model are only returned with
        *allow_local_turns*: leave it off whenever the result may reach a cloud model.
        *include_pinned* is off when pinned memories are sent separately.
        """
        limit = depth if depth is not None else 8
        vectors = await _quietly(self._vector_hits(query, workspace_root, limit * 2), [])
        memories, turns, graph = await asyncio.gather(
            _quietly(self._recall_memories(query, vectors, limit, include_pinned), []),
            _quietly(
                self._recall_turns(
                    query, workspace_root, vectors, limit, session_id, allow_local_turns
                ),
                [],
            ),
            _quietly(self._graph_text(query), ""),
        )
        candidates = [result for _, result in memories] + turns
        if graph:
            candidates.append(
                RetrievedResult(
                    content=graph,
                    source_type="kg",
                    relevance_score=0.36,
                    trust_score=0.6,
                    attribution="repository knowledge graph",
                )
            )

        context = RetrievedContext(query=query, workspace_root=workspace_root)
        for result in candidates:
            cost = self._estimate_tokens(result.content)
            if context.total_tokens + cost <= budget:
                context.results.append(result)
                context.total_tokens += cost
        if self.store is not None:
            kept = {id(result) for result in context.results}
            used = [memory for memory, result in memories if id(result) in kept]
            if used:
                await self.store.mark_used(used)
        return context

    async def _vector_hits(self, query: str, workspace_root: str, limit: int) -> list[Any]:
        if not self.semantic_memory:
            return []
        hits = await self.semantic_memory.search(query, workspace_root, limit=limit)
        return [h for h in hits if h.turn_id and h.distance <= _MAX_VECTOR_DISTANCE]

    async def _recall_memories(
        self, query: str, vectors: list[Any], limit: int, include_pinned: bool
    ) -> list[tuple[Any, RetrievedResult]]:
        if self.store is None:
            return []
        found = {m.id: m for m in await self.store.search(query, limit)}
        # Vectors only name candidates; the text always comes from the database, so a
        # deleted or edited memory cannot return through an old vector.
        by_id = {m.id: m for m in await self.store.entries()}
        for hit in vectors:
            if hit.source_type == "memory" and hit.turn_id in by_id:
                found.setdefault(hit.turn_id, by_id[hit.turn_id])
        chosen = [m for m in found.values() if include_pinned or not m.pinned]
        chosen.sort(key=lambda m: m.origin != "user")
        now = time.time()
        results = []
        for rank, memory in enumerate(chosen[:limit]):
            mine = memory.origin == "user"
            trust = 1.0 if mine else 0.7
            age = max(0.0, now - memory.updated_at)
            results.append(
                (
                    memory,
                    RetrievedResult(
                        content=memory.text,
                        source_type="memory",
                        relevance_score=trust * (1.0 - 0.02 * min(rank, 10)),
                        trust_score=trust,
                        session_id=memory.session_id or "",
                        age_seconds=age,
                        attribution=f"saved {'by you' if mine else 'by Velune'}, {format_age(age)}",
                        trusted=mine,
                    ),
                )
            )
        return results

    async def _recall_turns(
        self,
        query: str,
        workspace_root: str,
        vectors: list[Any],
        limit: int,
        session_id: str,
        allow_local: bool,
    ) -> list[RetrievedResult]:
        if not self.episodic_memory:
            return []
        rules = {"exclude_session": session_id, "include_local": allow_local}
        terms = words(query)
        found = await self.episodic_memory.search_by_content(
            query, workspace_root, limit=limit * 3, **rules
        )
        # One shared word is a coincidence in a long history, unless the query has only one.
        needed = min(2, len(terms))
        worded = [turn for turn in found if overlap(terms, turn.content) >= needed]
        turns = {turn.id: turn for turn in worded}
        near = [h.turn_id for h in vectors if h.source_type != "memory"]
        turns.update(await self.episodic_memory.get_turns(near, **rules))

        scores: dict[str, float] = {}
        for ranking in ([turn.id for turn in worded], [i for i in near if i in turns]):
            for rank, turn_id in enumerate(ranking):
                scores[turn_id] = scores.get(turn_id, 0.0) + 1 / (_RRF_K + 1 + rank)
        now = time.time()
        results = []
        for turn_id, score in scores.items():
            turn = turns[turn_id]
            age = max(0.0, now - turn.created_at)
            vitality, trust = "live", 0.6
            if age > _MONTH_S:
                vitality, trust = "archived", 0.36
            elif age > _WEEK_S:
                vitality, trust = "zombie", 0.48
            results.append(
                RetrievedResult(
                    content=turn.content,
                    source_type="episodic",
                    relevance_score=trust * min(1.0, score * (_RRF_K + 1)),
                    trust_score=trust,
                    vitality=vitality,
                    session_id=turn.session_id,
                    age_seconds=age,
                    attribution=format_age(age),
                )
            )
        results.sort(key=lambda r: r.relevance_score, reverse=True)
        return results[:limit]

    async def _graph_text(self, query: str) -> str:
        """The code graph's summary with the symbols *query* names, or ""."""
        if self._kg_query is None:
            return ""
        summary = await self._kg_query.summary_text()
        hits = await self._kg_query.find_by_label(query)
        if not hits:
            return "" if "No repository" in summary else summary
        lines = [f"  [{n.node_type.value}] {n.label} @ {n.file_path or 'unknown'}" for n in hits]
        return summary + "\nMatching symbols:\n" + "\n".join(lines[:10])

    # ── Status ───────────────────────────────────────────────────────────────

    async def health(self) -> MemoryHealth:
        """Counts for every store, and the reason for any that is off."""
        health = MemoryHealth(timestamp=time.time())
        if self.store is not None:
            memories = await _quietly(self.store.entries(), [])
            health.user_memories = sum(m.scope == "user" for m in memories)
            health.project_memories = len(memories) - health.user_memories
            health.auto_saved = sum(m.origin == "model" for m in memories)
            health.user_off_reason = self.store.user_off_reason
        if self.episodic_memory:
            health.episodic_sessions = await _quietly(self.episodic_memory.count_sessions(), 0)
            health.episodic_turns = await _quietly(self.episodic_memory.count_turns(), 0)
            health.turns_pending = await _quietly(self.episodic_memory.count_unclean(), 0)
        if self.embedding_pipeline:
            health.embedding_queue_depth = self.embedding_pipeline.pending
            health.semantic_off_reason = self.embedding_pipeline.off_reason
        vectors = getattr(self.semantic_memory, "_store", None)
        if vectors is not None:
            health.semantic_off_reason = vectors.off_reason or health.semantic_off_reason
            health.semantic_indexed_count = vectors.table_size
            health.lancedb_size_mb = await asyncio.to_thread(_size_mb, vectors._store_path)
        return health

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        """Rough token estimate (4 chars ≈ 1 token)."""
        return max(1, len(text) // 4)


async def _quietly(work: Awaitable[T], default: T) -> T:
    """The result of *work*, or *default* if it fails: one broken store must not cost the rest."""
    try:
        return await work
    except Exception as exc:
        logger.debug("Memory lookup failed: %s", exc)
        return default


def _size_mb(path: Any) -> float:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass  # removed while we were looking
    return total / (1024 * 1024)


async def read_memory_health(workspace: Path) -> MemoryHealth:
    """:class:`MemoryHealth` for *workspace* without a running session, for ``velune doctor``.

    Opens the existing files and changes nothing in them: no migration, no new database.
    """
    from velune.core.paths import cognitive_db_path, lancedb_store_path, user_memory_db_path
    from velune.memory.storage.lancedb_store import LanceDBStore
    from velune.memory.storage.sqlite_pool import SQLiteConnectionPool
    from velune.memory.store import MemoryStore
    from velune.memory.tiers.episodic import EpisodicMemory
    from velune.memory.tiers.semantic import SemanticMemory

    pool = SQLiteConnectionPool(cognitive_db_path(workspace))
    user_path = user_memory_db_path()
    user_pool = SQLiteConnectionPool(user_path) if user_path.exists() else None
    vectors = LanceDBStore(lancedb_store_path(workspace))
    closing: list[Any] = []
    try:
        for part in (pool, user_pool, vectors):
            if part is None:
                continue
            closing.append(part)
            try:
                await part.startup()
            except Exception as exc:
                logger.debug("read_memory_health: could not open %s: %s", type(part).__name__, exc)
        store = MemoryStore(pool, user_pool)
        store.open_existing_user_table()
        manager = MemoryLifecycleManager(
            episodic_memory=EpisodicMemory(pool),
            semantic_memory=SemanticMemory(vectors, None),
            embedding_pipeline=None,
            store=store,
        )
        return await manager.health()
    finally:
        for part in closing:
            try:
                await part.shutdown()
            except Exception as exc:
                logger.debug("read_memory_health: shutdown failed: %s", exc)
