"""SQLite-backed episodic sessions and conversation turns."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from pydantic import BaseModel

from velune.core.redaction import redact_secrets
from velune.memory.storage.schema import MEMORIES_TABLE, ensure_search_index
from velune.memory.storage.search import like_clause, match_query, words
from velune.memory.storage.sqlite_pool import SQLiteConnectionPool

logger = logging.getLogger("velune.memory.tiers.episodic")

_V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS episodic_schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at REAL    NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id             TEXT    PRIMARY KEY,
    workspace_root TEXT    NOT NULL,
    started_at     REAL    NOT NULL,
    ended_at       REAL,
    model_used     TEXT,
    mode           TEXT,
    total_tokens   INTEGER DEFAULT 0,
    summary        TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    id           TEXT    PRIMARY KEY,
    session_id   TEXT    NOT NULL REFERENCES sessions(id),
    turn_index   INTEGER NOT NULL,
    role         TEXT    NOT NULL,
    content      TEXT    NOT NULL,
    model_used   TEXT,
    tokens_used  INTEGER,
    created_at   REAL    NOT NULL,
    embedding_id TEXT
);
CREATE TABLE IF NOT EXISTS memory_tags (
    turn_id TEXT NOT NULL REFERENCES turns(id),
    tag     TEXT NOT NULL,
    value   TEXT,
    PRIMARY KEY (turn_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_sessions_workspace ON sessions(workspace_root);
CREATE INDEX IF NOT EXISTS idx_sessions_started   ON sessions(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_turns_session      ON turns(session_id);
CREATE INDEX IF NOT EXISTS idx_turns_created      ON turns(created_at);
CREATE INDEX IF NOT EXISTS idx_turns_role         ON turns(role);
CREATE INDEX IF NOT EXISTS idx_tags_turn          ON memory_tags(turn_id);
CREATE INDEX IF NOT EXISTS idx_tags_tag           ON memory_tags(tag);
"""

# v2: explicit memories, and what recall needs to know about a stored turn.
#   is_local  recorded with a local model; NULL (rows from before v2) counts as local.
#   clean     secrets were masked before storing. Older rows are masked in the background
#             (``clean_old_turns``) and stay out of search and recall until then.
_V2_SCHEMA = (
    "ALTER TABLE turns ADD COLUMN is_local INTEGER",
    "ALTER TABLE turns ADD COLUMN clean INTEGER NOT NULL DEFAULT 0",
    "CREATE INDEX IF NOT EXISTS idx_turns_unclean ON turns(clean) WHERE clean = 0",
    "CREATE VIEW IF NOT EXISTS clean_turns AS "
    "SELECT rowid AS turn_key, content FROM turns WHERE clean = 1",
    MEMORIES_TABLE,
)

_MIGRATIONS: list[tuple[int, tuple[str, ...]]] = [
    (1, tuple(s.strip() for s in _V1_SCHEMA.split(";") if s.strip())),
    (2, _V2_SCHEMA),
]
_CLEAN_BATCH = 200
_TURN_COLUMNS = (
    "t.id, t.session_id, t.turn_index, t.role, t.content, t.model_used, t.tokens_used, "
    "t.created_at, t.embedding_id"
)

_LEGACY_TABLES = ("conversation_turns", "execution_steps")


async def _legacy_tables(conn: Any) -> set[str]:
    """Identify historical tables without creating them in new workspaces."""
    cursor = await conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?)",
        _LEGACY_TABLES,
    )
    return {row[0] for row in await cursor.fetchall()}


class Session(BaseModel):
    """A REPL session record from the episodic sessions table."""

    id: str
    workspace_root: str
    started_at: float
    ended_at: float | None = None
    model_used: str | None = None
    mode: str | None = None
    total_tokens: int = 0
    summary: str | None = None
    first_prompt: str | None = None  # populated via JOIN, not stored in sessions


class Turn(BaseModel):
    """A single conversation turn within an episodic session."""

    id: str
    session_id: str
    turn_index: int
    role: str
    content: str
    model_used: str | None = None
    tokens_used: int | None = None
    created_at: float
    embedding_id: str | None = None


class EpisodicMemory:
    """Persist sessions and turns in a versioned SQLite schema.

    Lifecycle
    ---------
    Call ``await memory.initialize()`` once (the module system does this via
    the ``lifecycle_key``).  Then:

    * ``start_session()`` at REPL startup
    * ``record_turn()`` per exchange
    * ``end_session()`` on graceful shutdown
    """

    def __init__(self, pool: SQLiteConnectionPool) -> None:
        self._pool = pool
        self._fts = False  # set by initialize(): False means LIKE search

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        await self._apply_migrations()

    async def _apply_migrations(self) -> None:
        async with self._pool.write() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS episodic_schema_version "
                "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)"
            )

        for version, statements in _MIGRATIONS:
            async with self._pool.write() as conn:
                # One transaction, taken before the version check: a crash leaves the old
                # schema whole, and a second process waits instead of migrating as well.
                await conn.execute("BEGIN IMMEDIATE")
                cursor = await conn.execute(
                    "SELECT 1 FROM episodic_schema_version WHERE version = ?", (version,)
                )
                if await cursor.fetchone():
                    continue
                for stmt in statements:
                    await conn.execute(stmt)
                await conn.execute(
                    "INSERT INTO episodic_schema_version (version, applied_at) VALUES (?, ?)",
                    (version, time.time()),
                )
            logger.info("EpisodicMemory: applied schema migration v%d", version)

        async with self._pool.write() as conn:
            self._fts = await ensure_search_index(
                conn,
                table="turns",
                column="content",
                content="clean_turns",
                key="turn_key",
                only_if="{row}.clean = 1",
            )

        logger.debug(
            "EpisodicMemory schema at version %d",
            max(v for v, _ in _MIGRATIONS),
        )

    @property
    def has_index(self) -> bool:
        """Whether turns are searched through the full-text index."""
        return self._fts

    # ── Session management ───────────────────────────────────────────────────

    async def start_session(
        self, workspace_root: str, model: str, mode: str, session_id: str | None = None
    ) -> str:
        """Create a new session row and return its ID.

        *session_id*, when given, is used verbatim instead of minting a
        fresh ``ses-<hex>`` id — callers should pass the canonical JSON
        ``SessionStore`` id (``VeluneREPL._session_id``) so this session's
        turns/summary/search-index rows are keyed by the same identifier the
        user actually sees in ``/session list`` and ``velune session list``,
        rather than an independently-generated id that can never be joined
        back to it. Without a shared key, this store and the JSON store are
        two unsynced records of the same live session.
        """
        session_id = session_id or f"ses-{uuid.uuid4().hex[:12]}"
        try:
            async with self._pool.write() as conn:
                await conn.execute(
                    "INSERT INTO sessions (id, workspace_root, started_at, model_used, mode) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (session_id, workspace_root, time.time(), model, mode),
                )
        except Exception as exc:
            logger.error("Failed to start episodic session: %s", exc)
        logger.debug("EpisodicMemory: started session %s", session_id)
        return session_id

    async def end_session(self, session_id: str) -> None:
        """Close the session, recording end time and summing token usage."""
        try:
            async with self._pool.write() as conn:
                cursor = await conn.execute(
                    "SELECT COALESCE(SUM(tokens_used), 0) FROM turns WHERE session_id = ?",
                    (session_id,),
                )
                row = await cursor.fetchone()
                total_tokens: int = row[0] if row else 0
                await conn.execute(
                    "UPDATE sessions SET ended_at = ?, total_tokens = ? WHERE id = ?",
                    (time.time(), total_tokens, session_id),
                )
        except Exception as exc:
            logger.error("Failed to end episodic session %s: %s", session_id, exc)
        logger.debug("EpisodicMemory: ended session %s", session_id)

    # ── Turn recording ───────────────────────────────────────────────────────

    async def record_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
        tokens: int | None = None,
        *,
        local: bool | None = None,
    ) -> str:
        """Persist a conversation turn, with secrets masked, and return its ID.

        *local* says whether a local model held the conversation; None means unknown.
        """
        content = redact_secrets(content)
        turn_id = f"trn-{uuid.uuid4().hex[:12]}"
        try:
            # The index must be derived inside the write transaction. Reading it
            # from a separate read connection first let two concurrent
            # record_turn calls — the user and assistant halves of one turn are
            # both fire-and-forget — observe the same COUNT and insert duplicate
            # turn_index values, which permanently corrupts ordering on replay.
            async with self._pool.write() as conn:
                await conn.execute(
                    "INSERT INTO turns "
                    "(id, session_id, turn_index, role, content, model_used, tokens_used, created_at, "
                    "is_local, clean) "
                    "SELECT ?, ?, COALESCE(MAX(turn_index) + 1, 0), ?, ?, ?, ?, ?, ?, 1 "
                    "FROM turns WHERE session_id = ?",
                    (
                        turn_id,
                        session_id,
                        role,
                        content,
                        model,
                        tokens,
                        time.time(),
                        None if local is None else int(local),
                        session_id,
                    ),
                )
        except Exception as exc:
            logger.error("Failed to record episodic turn: %s", exc)
            # Nothing was actually persisted under `turn_id` — callers (see
            # `MemoryLifecycleManager.record_turn`) key off truthiness of the
            # return value to decide whether to enqueue embedding/indexing
            # work for it, so handing back the id anyway would queue those
            # up for a turn that doesn't exist in `turns`, producing
            # embedding-pipeline retries that can never succeed.
            return ""
        return turn_id

    # ── Read operations ──────────────────────────────────────────────────────

    async def inspect_turns(
        self, session_id: str = "", limit: int = 10
    ) -> list[tuple[str, str, str, str]]:
        """Return the ID, session, role, and content for recent current and legacy turns."""
        query = """
            SELECT id, session_id, role, content
            FROM turns
            WHERE (? = '' OR session_id = ?)
            ORDER BY created_at DESC, id DESC LIMIT ?
        """
        async with self._pool.read() as conn:
            if "conversation_turns" in await _legacy_tables(conn):
                query = """
                    SELECT id, session_id, role, content FROM (
                        SELECT id, session_id, role, content, created_at FROM turns
                        UNION ALL
                        SELECT 'legacy-' || id, session_id, role, content, timestamp
                        FROM conversation_turns
                    )
                    WHERE (? = '' OR session_id = ?)
                    ORDER BY created_at DESC, id DESC LIMIT ?
                """
            cursor = await conn.execute(query, (session_id, session_id, limit))
            return [(row[0], row[1], row[2], row[3]) for row in await cursor.fetchall()]

    async def count_turns(self) -> int:
        """Count persisted conversation turns in this workspace's database."""
        async with self._pool.read() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM turns")
            current = await cursor.fetchone()
            count = int(current[0]) if current else 0
            if "conversation_turns" in await _legacy_tables(conn):
                cursor = await conn.execute("SELECT COUNT(*) FROM conversation_turns")
                legacy = await cursor.fetchone()
                count += int(legacy[0]) if legacy else 0
            return count

    async def clear_session(self, session_id: str) -> bool:
        """Clear one session's episodic history while retaining its session identity."""
        if not session_id:
            raise ValueError("A session ID is required.")
        async with self._pool.write() as conn:
            await conn.execute(
                "DELETE FROM memory_tags WHERE turn_id IN (SELECT id FROM turns WHERE session_id = ?)",
                (session_id,),
            )
            turns = await conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
            summary = await conn.execute(
                "UPDATE sessions SET summary = NULL, total_tokens = 0 "
                "WHERE id = ? AND (summary IS NOT NULL OR total_tokens <> 0)",
                (session_id,),
            )
            changed = turns.rowcount > 0 or summary.rowcount > 0
            legacy = await _legacy_tables(conn)
            if "conversation_turns" in legacy:
                old_turns = await conn.execute(
                    "DELETE FROM conversation_turns WHERE session_id = ?", (session_id,)
                )
                changed = changed or old_turns.rowcount > 0
            if "execution_steps" in legacy:
                steps = await conn.execute(
                    "DELETE FROM execution_steps WHERE session_id = ?", (session_id,)
                )
                changed = changed or steps.rowcount > 0
            return changed

    async def get_recent_turns(self, session_id: str, limit: int = 20) -> list[Turn]:
        """Return the *limit* most recent turns in chronological order."""
        turns: list[Turn] = []
        try:
            async with self._pool.read() as conn:
                cursor = await conn.execute(
                    "SELECT id, session_id, turn_index, role, content, "
                    "model_used, tokens_used, created_at, embedding_id "
                    "FROM turns WHERE session_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (session_id, limit),
                )
                rows = await cursor.fetchall()
            for row in reversed(rows):
                turns.append(_row_to_turn(row))
        except Exception as exc:
            logger.error("Failed to query recent turns: %s", exc)
        return turns

    async def get_session_history(self, session_id: str) -> list[Turn]:
        """Return all turns for a session in chronological order."""
        turns: list[Turn] = []
        try:
            async with self._pool.read() as conn:
                cursor = await conn.execute(
                    "SELECT id, session_id, turn_index, role, content, "
                    "model_used, tokens_used, created_at, embedding_id "
                    "FROM turns WHERE session_id = ? ORDER BY created_at ASC",
                    (session_id,),
                )
                rows = await cursor.fetchall()
            for row in rows:
                turns.append(_row_to_turn(row))
        except Exception as exc:
            logger.error("Failed to query session history: %s", exc)
        return turns

    async def search_by_content(
        self,
        query: str,
        workspace_root: str,
        limit: int = 10,
        *,
        exclude_session: str = "",
        include_local: bool = True,
    ) -> list[Turn]:
        """Past turns sharing significant words with *query*, best match first.

        With *include_local* off, turns recorded with a local model (or by a version that
        did not note it) are left out: the caller is about to send the result to a cloud.
        """
        terms = words(query)
        if not terms:
            return []
        where = (
            "s.workspace_root = ? AND t.clean = 1 AND t.session_id <> ? AND (? OR t.is_local = 0)"
        )
        scope = (workspace_root, exclude_session, int(include_local))
        if self._fts:
            sql = (
                f"SELECT {_TURN_COLUMNS} FROM (SELECT rowid AS k, rank AS r FROM turns_fts "  # noqa: S608  # nosec B608
                "WHERE turns_fts MATCH ? ORDER BY rank LIMIT ?) f "
                "JOIN turns t ON t.rowid = f.k JOIN sessions s ON s.id = t.session_id "
                f"WHERE {where} ORDER BY f.r LIMIT ?"
            )
            # Rank first, then read only the best rows: reading every match to filter it is
            # most of the cost in a long history. When the filters leave too few, look at all.
            turns: list[Turn] = []
            for best in (limit * 5, -1):
                turns = await self._select_turns(sql, (match_query(terms), best, *scope, limit))
                if len(turns) >= limit:
                    break
            return turns
        else:
            clause, patterns = like_clause("t.content", terms)
            sql = (
                f"SELECT {_TURN_COLUMNS} FROM turns t "  # noqa: S608  # nosec B608
                f"JOIN sessions s ON s.id = t.session_id WHERE {clause} AND {where} "
                "ORDER BY t.created_at DESC LIMIT ?"
            )
            params: tuple[Any, ...] = (*patterns, *scope, limit)
        return await self._select_turns(sql, params)

    async def get_turns(
        self, turn_ids: list[str], *, exclude_session: str = "", include_local: bool = True
    ) -> dict[str, Turn]:
        """The turns that still exist, by id, under the same rules as :meth:`search_by_content`."""
        if not turn_ids:
            return {}
        marks = ",".join("?" * len(turn_ids))
        turns = await self._select_turns(
            f"SELECT {_TURN_COLUMNS} FROM turns t WHERE t.id IN ({marks}) "  # noqa: S608  # nosec B608
            "AND t.clean = 1 AND t.session_id <> ? AND (? OR t.is_local = 0)",
            (*turn_ids, exclude_session, int(include_local)),
        )
        return {turn.id: turn for turn in turns}

    async def _select_turns(self, sql: str, params: tuple[Any, ...]) -> list[Turn]:
        try:
            async with self._pool.read() as conn:
                cursor = await conn.execute(sql, params)
                return [_row_to_turn(row) for row in await cursor.fetchall()]
        except Exception as exc:
            logger.error("Failed to search turns: %s", exc)
            return []

    async def turn_ids(self, *, session_id: str = "", before: float | None = None) -> list[str]:
        """Ids of the turns in one session, or of every turn recorded before a time."""
        clause, value = ("session_id = ?", session_id) if session_id else ("created_at < ?", before)
        if value is None:
            raise ValueError("Name a session or a time.")
        async with self._pool.read() as conn:
            cursor = await conn.execute(f"SELECT id FROM turns WHERE {clause}", (value,))  # noqa: S608  # nosec B608
            return [row[0] for row in await cursor.fetchall()]

    async def delete_before(self, cutoff: float) -> int:
        """Delete every turn recorded before *cutoff*; returns how many."""
        async with self._pool.write() as conn:
            await conn.execute(
                "DELETE FROM memory_tags WHERE turn_id IN (SELECT id FROM turns WHERE created_at < ?)",
                (cutoff,),
            )
            count = (
                await conn.execute("DELETE FROM turns WHERE created_at < ?", (cutoff,))
            ).rowcount
            # A summary retells the turns it was made from, so it goes with them.
            await conn.execute(
                "UPDATE sessions SET summary = NULL WHERE summary IS NOT NULL "
                "AND id NOT IN (SELECT session_id FROM turns)"
            )
            if "conversation_turns" in await _legacy_tables(conn):
                old = await conn.execute(
                    "DELETE FROM conversation_turns WHERE timestamp < ?", (cutoff,)
                )
                count += old.rowcount
            return count

    async def clean_old_turns(self) -> list[Turn]:
        """Mask secrets in one batch of turns stored before masking existed.

        Returns the batch's changed turns with their new text; call until
        :meth:`count_unclean` is 0. Only then are those turns searchable.
        """
        async with self._pool.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_TURN_COLUMNS} FROM turns t WHERE t.clean = 0 LIMIT ?",  # noqa: S608  # nosec B608
                (_CLEAN_BATCH,),
            )
            batch = [_row_to_turn(row) for row in await cursor.fetchall()]
        masked = await asyncio.to_thread(lambda: [redact_secrets(t.content) for t in batch])
        async with self._pool.write() as conn:
            await conn.executemany(
                "UPDATE turns SET content = ?, clean = 1 WHERE id = ?",
                [(text, turn.id) for text, turn in zip(masked, batch, strict=True)],
            )
        return [
            turn.model_copy(update={"content": text})
            for text, turn in zip(masked, batch, strict=True)
            if text != turn.content
        ]

    async def count_unclean(self) -> int:
        """Turns still waiting for :meth:`clean_old_turns`."""
        async with self._pool.read() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM turns WHERE clean = 0")
            return int(next(iter(await cursor.fetchall()))[0])

    async def count_sessions(self) -> int:
        """Sessions in this workspace's database that still have turns."""
        async with self._pool.read() as conn:
            cursor = await conn.execute("SELECT COUNT(DISTINCT session_id) FROM turns")
            return int(next(iter(await cursor.fetchall()))[0])

    async def list_recent_sessions(self, workspace_root: str, limit: int = 20) -> list[Session]:
        """Return the *limit* most recent sessions for *workspace_root*."""
        sessions: list[Session] = []
        try:
            async with self._pool.read() as conn:
                cursor = await conn.execute(
                    "SELECT s.id, s.workspace_root, s.started_at, s.ended_at, "
                    "s.model_used, s.mode, s.total_tokens, s.summary, "
                    "(SELECT content FROM turns "
                    " WHERE session_id = s.id AND role = 'user' "
                    " ORDER BY created_at ASC LIMIT 1) AS first_prompt "
                    "FROM sessions s "
                    "WHERE s.workspace_root = ? "
                    "ORDER BY s.started_at DESC LIMIT ?",
                    (workspace_root, limit),
                )
                rows = await cursor.fetchall()
            for row in rows:
                sessions.append(
                    Session(
                        id=row["id"],
                        workspace_root=row["workspace_root"],
                        started_at=row["started_at"],
                        ended_at=row["ended_at"],
                        model_used=row["model_used"],
                        mode=row["mode"],
                        total_tokens=row["total_tokens"] or 0,
                        summary=row["summary"],
                        first_prompt=row["first_prompt"],
                    )
                )
        except Exception as exc:
            logger.error("Failed to list recent sessions: %s", exc)
        return sessions

    async def get_session_summary(self, session_id: str) -> str | None:
        """Return the stored LLM-generated summary for *session_id*, or None."""
        try:
            async with self._pool.read() as conn:
                cursor = await conn.execute(
                    "SELECT summary FROM sessions WHERE id = ?", (session_id,)
                )
                row = await cursor.fetchone()
            return row["summary"] if row else None
        except Exception as exc:
            logger.error("Failed to get session summary: %s", exc)
            return None

    async def set_session_summary(self, session_id: str, summary: str) -> None:
        """Persist an LLM-generated summary for *session_id*."""
        try:
            async with self._pool.write() as conn:
                await conn.execute(
                    "UPDATE sessions SET summary = ? WHERE id = ?",
                    (summary, session_id),
                )
        except Exception as exc:
            logger.error("Failed to set session summary: %s", exc)


# ── Private helpers ───────────────────────────────────────────────────────────


def _row_to_turn(row: Any) -> Turn:
    return Turn(
        id=row["id"],
        session_id=row["session_id"],
        turn_index=row["turn_index"],
        role=row["role"],
        content=row["content"],
        model_used=row["model_used"],
        tokens_used=row["tokens_used"],
        created_at=row["created_at"],
        embedding_id=row["embedding_id"],
    )
