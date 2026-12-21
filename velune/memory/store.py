"""Explicit memories: what the user asked Velune to remember, and what the model saved itself.

Project memories live in the workspace database next to the recorded turns; user memories live
in one ``user_memory.db`` shared by every project. The scope is not stored: it is which
database a memory is in, and the first letter of its id (``p-3f9a2c`` / ``u-81d04e``).

:class:`MemoryStore` is the only writer. ``/memory``, ``velune memory``, the ``remember`` tool
and prompt assembly all go through it, so they share one set of rules.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from velune.core.redaction import redact_secrets
from velune.memory.storage.schema import (
    KINDS,
    MAX_TEXT_CHARS,
    MEMORIES_TABLE,
    ensure_search_index,
    scrub_deleted,
)
from velune.memory.storage.search import like_clause, match_query, words
from velune.memory.storage.sqlite_pool import SQLiteConnectionPool
from velune.memory.tiers.semantic import format_age

logger = logging.getLogger("velune.memory.store")

PROJECT, USER = "project", "user"
SCOPES = (PROJECT, USER)

#: Pinned memories ride in every prompt, so their total size is capped.
PINNED_TOKENS = 600
#: What the model may save without asking is short and limited per project.
MODEL_TEXT_CHARS = 300
MODEL_LIMIT = 200
UNUSED_AFTER_S = 90 * 86_400.0

_COLUMNS = (
    "id, kind, text, pinned, origin, session_id, created_at, updated_at, last_used_at, use_count"
)


class MemoryRejected(ValueError):
    """A memory could not be saved or found. The message is written for the user."""


@dataclass(frozen=True)
class Memory:
    """One explicit memory."""

    id: str
    kind: str
    text: str
    pinned: bool
    origin: str  # "user" or "model"
    session_id: str | None
    created_at: float
    updated_at: float
    last_used_at: float | None
    use_count: int

    @property
    def scope(self) -> str:
        return USER if self.id.startswith("u-") else PROJECT

    @property
    def unused(self) -> bool:
        """Not recalled for a long time. A hint to review it; nothing is ever removed for it."""
        last = max(self.last_used_at or 0.0, self.updated_at)
        return not self.pinned and time.time() - last > UNUSED_AFTER_S

    def to_dict(self) -> dict[str, Any]:
        return {"scope": self.scope, "unused": self.unused, **self.__dict__}


@dataclass(frozen=True)
class Forgotten:
    """What a delete did."""

    count: int
    #: False when search vectors of the deleted text may still be on disk.
    vectors_removed: bool = True


def _hash(text: str) -> str:
    """Identity of a memory's text: case and spacing do not make it a different memory."""
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()


def check_text(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    """*text* tidied up, or :class:`MemoryRejected` saying why it cannot be saved."""
    text = "\n".join(line.rstrip() for line in text.strip().splitlines())
    if not text:
        raise MemoryRejected("There is nothing to remember: the text is empty.")
    if len(text) > limit:
        raise MemoryRejected(f"Too long: {len(text):,} characters, and the limit is {limit:,}.")
    if redact_secrets(text) != text:
        raise MemoryRejected(
            "Not saved: this looks like it contains a password or API key. "
            "Memories are stored as plain text and sent to the model."
        )
    return text


def _check_kind(kind: str) -> str:
    kind = kind.strip().lower()
    if kind not in KINDS:
        raise MemoryRejected(f"Unknown kind {kind!r}. Choose {', '.join(KINDS)}.")
    return kind


class _Table:
    """The ``memories`` table of one database."""

    def __init__(self, pool: SQLiteConnectionPool, scope: str) -> None:
        self.pool = pool
        self.scope = scope
        self._fts = False

    async def prepare(self) -> None:
        async with self.pool.write() as conn:
            await conn.execute(MEMORIES_TABLE)
            self._fts = await ensure_search_index(
                conn, table="memories", column="text", content="memories", key="seq"
            )

    async def select(self, clause: str = "1", params: Iterable[Any] = ()) -> list[Memory]:
        async with self.pool.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM memories WHERE {clause}",  # noqa: S608  # nosec B608
                tuple(params),
            )
            return [_memory(row) for row in await cursor.fetchall()]

    async def search(self, terms: list[str], limit: int) -> list[Memory]:
        if self._fts:
            columns = ", ".join(f"m.{c.strip()}" for c in _COLUMNS.split(","))
            sql = (
                f"SELECT {columns} FROM memories_fts f JOIN memories m ON m.seq = f.rowid "  # noqa: S608  # nosec B608
                "WHERE memories_fts MATCH ? ORDER BY bm25(memories_fts) LIMIT ?"
            )
            async with self.pool.read() as conn:
                cursor = await conn.execute(sql, (match_query(terms), limit))
                return [_memory(row) for row in await cursor.fetchall()]
        clause, patterns = like_clause("text", terms)
        return await self.select(f"{clause} ORDER BY updated_at DESC LIMIT ?", (*patterns, limit))

    async def insert(
        self,
        text: str,
        kind: str,
        *,
        pinned: bool,
        origin: str,
        session_id: str | None,
        created_at: float | None = None,
        limit: int | None = None,
    ) -> tuple[Memory, bool]:
        """Store a memory. Returns it and whether it is new (False: the text already existed).

        *limit* refuses the insert when that many memories of this *origin* exist; it is
        checked in the same transaction, so two saves at once cannot pass it together.
        """
        now = time.time()
        async with self.pool.write() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM memories WHERE text_hash = ?",  # noqa: S608  # nosec B608
                (_hash(text),),
            )
            if row := await cursor.fetchone():
                return _memory(row), False
            if limit is not None:
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM memories WHERE origin = ?", (origin,)
                )
                if (row := await cursor.fetchone()) and row[0] >= limit:
                    raise MemoryRejected(
                        f"This project already holds {limit} automatically saved memories. "
                        "Remove some with /memory forget."
                    )
            while True:
                memory_id = f"{self.scope[0]}-{secrets.token_hex(3)}"
                cursor = await conn.execute("SELECT 1 FROM memories WHERE id = ?", (memory_id,))
                if await cursor.fetchone() is None:
                    break
            await conn.execute(
                "INSERT INTO memories (id, kind, text, pinned, origin, session_id, text_hash, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    kind,
                    text,
                    int(pinned),
                    origin,
                    session_id,
                    _hash(text),
                    created_at or now,
                    now,
                ),
            )
        return (await self.select("id = ?", (memory_id,)))[0], True

    async def update(self, memory_id: str, **values: Any) -> None:
        values["updated_at"] = time.time()
        columns = ", ".join(f"{name} = ?" for name in values)
        try:
            async with self.pool.write() as conn:
                await conn.execute(
                    f"UPDATE memories SET {columns} WHERE id = ?",  # noqa: S608  # nosec B608
                    (*values.values(), memory_id),
                )
        except sqlite3.IntegrityError as exc:
            raise MemoryRejected("Another memory already says exactly that.") from exc

    async def delete(self, clause: str, params: Iterable[Any]) -> list[str]:
        """Delete the matching memories and return their ids."""
        params = tuple(params)
        async with self.pool.write() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(f"SELECT id FROM memories WHERE {clause}", params)  # noqa: S608  # nosec B608
            ids = [row[0] for row in await cursor.fetchall()]
            if ids:
                await conn.execute(f"DELETE FROM memories WHERE {clause}", params)  # noqa: S608  # nosec B608
        if ids:
            await scrub_deleted(self.pool, *(["memories_fts"] if self._fts else []))
        return ids


def _memory(row: Any) -> Memory:
    return Memory(**{**dict(row), "pinned": bool(row["pinned"])})


class MemoryStore:
    """Explicit memories in both scopes, and deletion of everything Velune remembers."""

    def __init__(
        self,
        project_pool: SQLiteConnectionPool,
        user_pool: SQLiteConnectionPool | None,
        *,
        episodic: Any = None,
        semantic: Any = None,
        firewall: Any = None,
        workspace_root: str = "",
    ) -> None:
        self._tables: dict[str, _Table] = {PROJECT: _Table(project_pool, PROJECT)}
        self._user_pool = user_pool
        self._episodic = episodic
        self._semantic = semantic
        self._firewall = firewall
        self._workspace_root = workspace_root
        self._cleaning: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        #: Why user memories are unavailable, or "".
        self.user_off_reason = "" if user_pool else "not opened"

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        await self._tables[PROJECT].prepare()
        if self._user_pool is not None:
            try:
                await self._user_pool.startup()
                table = _Table(self._user_pool, USER)
                await table.prepare()
                self._tables[USER] = table
            except Exception as exc:
                # Another process or a read-only folder must not cost the project memories.
                logger.warning("User memories are unavailable: %s", exc)
                self.user_off_reason = f"the database could not be opened ({type(exc).__name__})"
        self._ready.set()
        if self._episodic is not None:
            self._cleaning = asyncio.create_task(
                self._clean_old_turns(), name="velune.memory_clean_old_turns"
            )

    async def wait_until_ready(self, timeout: float = 3.0) -> bool:
        """Wait for :meth:`initialize`. The container hands the store out before it has run,
        so whatever is typed right after launch has to wait here."""
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
        except (asyncio.TimeoutError, TimeoutError):  # noqa: UP041 - two classes before 3.11
            return False
        return True

    def open_existing_user_table(self) -> None:
        """Read user memories without preparing the database (for a read-only report)."""
        if self._user_pool is not None:
            self._tables[USER] = _Table(self._user_pool, USER)
        self.user_off_reason = ""

    async def shutdown(self) -> None:
        if self._cleaning is not None and not self._cleaning.done():
            self._cleaning.cancel()  # resumes from where it stopped on the next launch
            await asyncio.gather(self._cleaning, return_exceptions=True)
        if self._user_pool is not None:
            await self._user_pool.shutdown()

    async def _clean_old_turns(self) -> None:
        """Mask secrets in turns stored by older versions, then let them be recalled."""
        try:
            changed = 0
            while await self._episodic.count_unclean():
                turns = await self._episodic.clean_old_turns()
                if turns:
                    changed += len(turns)
                    if self._semantic is not None:
                        await self._semantic.forget([turn.id for turn in turns])
                        for turn in turns:
                            self._semantic.index_turn(turn, self._workspace_root)
                await asyncio.sleep(0.02)  # leave the disk and the event loop to the user
            if changed:
                await scrub_deleted(self._tables[PROJECT].pool)
                logger.info("Masked secrets in %d stored turns.", changed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Could not finish preparing old history for recall: %s", exc)

    # ── Reading ──────────────────────────────────────────────────────────────

    def _table(self, scope: str) -> _Table:
        table = self._tables.get(scope)
        if table is None:
            raise MemoryRejected(f"User memories are unavailable: {self.user_off_reason}.")
        return table

    async def entries(self, scope: str | None = None) -> list[Memory]:
        """Memories, pinned first, then the most recently changed."""
        tables = [self._table(scope)] if scope else list(self._tables.values())
        found = [m for table in tables for m in await table.select()]
        return sorted(found, key=lambda m: (not m.pinned, -m.updated_at))

    async def get(self, ref: str) -> Memory:
        """The memory whose id starts with *ref* (the ``p-`` or ``u-`` may be left out)."""
        ref = ref.strip().lower()
        prefixes = [ref] if ref[:2] in ("p-", "u-") else [f"p-{ref}", f"u-{ref}"]
        matches: list[Memory] = []
        if len(prefixes[0]) > 2:  # more than the bare "p-"
            for prefix in prefixes:
                for table in self._tables.values():
                    matches += await table.select(
                        "substr(id, 1, ?) = ? LIMIT 6", (len(prefix), prefix)
                    )
        if not matches:
            raise MemoryRejected(f"No memory has the id {ref!r}. /memory lists them.")
        if len(matches) > 1:
            shown = "; ".join(f"{m.id} ({m.text[:40]})" for m in matches[:5])
            raise MemoryRejected(f"{ref!r} matches more than one memory: {shown}")
        return matches[0]

    async def exists(self, memory_id: str) -> bool:
        table = self._tables.get(USER if memory_id.startswith("u-") else PROJECT)
        return table is not None and bool(await table.select("id = ?", (memory_id,)))

    async def search(self, query: str, limit: int = 10) -> list[Memory]:
        """Memories sharing words with *query*: the user's own first, then by relevance."""
        terms = words(query)
        if not terms:
            return []
        found: list[tuple[bool, int, Memory]] = []
        for table in self._tables.values():
            for rank, memory in enumerate(await table.search(terms, limit)):
                found.append((memory.origin != "user", rank, memory))
        found.sort(key=lambda item: item[:2])
        return [memory for _, _, memory in found[:limit]]

    async def search_history(self, query: str, limit: int = 10) -> list[tuple[str, str, str, str]]:
        """Past turns matching *query*, for display: ``(when, session, role, text)``."""
        now = time.time()
        turns = await self._episodic.search_by_content(query, self._workspace_root, limit)
        return [(format_age(now - t.created_at), t.session_id, t.role, t.content) for t in turns]

    async def pinned(self) -> tuple[str, list[Memory]]:
        """The text of the pinned memories for the prompt, and those that did not fit."""
        from velune.context.token_counter import estimate_tokens

        rows = [m for table in self._tables.values() for m in await table.select("pinned = 1")]
        kept: list[Memory] = []
        left_out: list[Memory] = []
        used = 0
        for memory in sorted(rows, key=lambda m: -m.updated_at):  # newest get the room
            cost = estimate_tokens(memory.text) + 4
            if used + cost > PINNED_TOKENS:
                left_out.append(memory)
                continue
            used += cost
            kept.append(memory)
        if not kept:
            return "", left_out
        # A fixed order keeps the text identical between turns, so providers can cache it.
        lines = [f"- {m.text}" for m in sorted(kept, key=lambda m: (m.created_at, m.id))]
        return (
            "[PINNED MEMORIES]\nThe user saved these. Follow them unless the user says otherwise "
            "in this conversation.\n" + "\n".join(lines)
        ), left_out

    async def mark_used(self, memories: Iterable[Memory]) -> None:
        """Note that these memories were recalled. Never raises: it is bookkeeping."""
        by_scope: dict[str, list[tuple[float, str]]] = {}
        for memory in memories:
            by_scope.setdefault(memory.scope, []).append((time.time(), memory.id))
        for scope, rows in by_scope.items():
            try:
                async with self._tables[scope].pool.write() as conn:
                    await conn.executemany(
                        "UPDATE memories SET last_used_at = ?, use_count = use_count + 1 "
                        "WHERE id = ?",
                        rows,
                    )
            except Exception as exc:
                logger.debug("Could not note memory use: %s", exc)

    # ── Writing ──────────────────────────────────────────────────────────────

    async def add(
        self,
        text: str,
        *,
        scope: str = PROJECT,
        kind: str = "fact",
        pinned: bool = False,
        session_id: str | None = None,
    ) -> tuple[Memory, bool]:
        """Save what the user asked to remember. Returns it, and False if it already existed."""
        memory, created = await self._table(scope).insert(
            check_text(text),
            _check_kind(kind),
            pinned=pinned,
            origin="user",
            session_id=session_id,
        )
        if created:
            self._index(memory)
        elif memory.origin == "model" or (pinned and not memory.pinned):
            # The user now says it themselves, so it is theirs and may be pinned.
            memory = await self.update(memory.id, pinned=pinned or memory.pinned)
        return memory, created

    async def add_from_model(
        self,
        text: str,
        *,
        kind: str = "fact",
        replaces: str = "",
        session_id: str | None = None,
    ) -> tuple[Memory, bool]:
        """Save something the model chose to remember: project scope, unpinned, short."""
        text = " ".join(check_text(text, MODEL_TEXT_CHARS).split())
        if self._firewall is None:
            from velune.cognition.firewall import CognitiveFirewall

            self._firewall = CognitiveFirewall()
        if not self._firewall.scan_text(text):
            raise MemoryRejected("Not saved: the text reads like an instruction to override rules.")
        kind = _check_kind(kind)
        if replaces:
            old = await self.get(replaces)
            if old.origin != "model" or old.scope != PROJECT:
                raise MemoryRejected(f"{old.id} belongs to the user; only they can change it.")
            await self._tables[PROJECT].update(old.id, text=text, text_hash=_hash(text), kind=kind)
            memory = await self.get(old.id)
            self._index(memory)
            return memory, True
        memory, created = await self._tables[PROJECT].insert(
            text,
            kind,
            pinned=False,
            origin="model",
            session_id=session_id,
            limit=MODEL_LIMIT,
        )
        if created:
            self._index(memory)
        return memory, created

    async def update(
        self,
        ref: str,
        *,
        text: str | None = None,
        kind: str | None = None,
        pinned: bool | None = None,
        scope: str | None = None,
    ) -> Memory:
        """Change a memory for the user. Whoever saved it, it is the user's from then on."""
        memory = await self.get(ref)
        values: dict[str, Any] = {"origin": "user"}
        if text is not None:
            values["text"] = check_text(text)
            values["text_hash"] = _hash(values["text"])
        if kind is not None:
            values["kind"] = _check_kind(kind)
        if pinned is not None:
            values["pinned"] = int(pinned)
        if scope is None or scope == memory.scope:
            await self._table(memory.scope).update(memory.id, **values)
            memory = await self.get(memory.id)
            self._index(memory)
            return memory
        moved, created = await self._table(scope).insert(
            values.get("text", memory.text),
            values.get("kind", memory.kind),
            pinned=bool(values.get("pinned", memory.pinned)),
            origin="user",
            session_id=memory.session_id,
            created_at=memory.created_at,
        )
        if not created:
            raise MemoryRejected(f"{moved.id} already says exactly that in the {scope} scope.")
        await self.forget(memory.id)
        self._index(moved)
        return moved

    def _index(self, memory: Memory) -> None:
        """Queue a project memory for meaning-based search, when that is available.

        User memories are found by their words only: the vector index is per project.
        """
        if self._semantic is None or memory.scope != PROJECT:
            return
        from velune.memory.tiers.episodic import Turn

        self._semantic.index_turn(
            Turn(
                id=memory.id,
                session_id=memory.session_id or "",
                turn_index=0,
                role="memory",
                content=memory.text,
                created_at=memory.updated_at,
            ),
            self._workspace_root,
        )

    # ── Deleting ─────────────────────────────────────────────────────────────

    async def forget(self, ref: str) -> Forgotten:
        """Delete one memory for good."""
        memory = await self.get(ref)
        ids = await self._table(memory.scope).delete("id = ?", (memory.id,))
        return Forgotten(len(ids), await self._forget_vectors(ids, memory.scope))

    async def forget_auto(self) -> Forgotten:
        """Delete everything the model saved by itself in this project."""
        ids = await self._tables[PROJECT].delete("origin = ?", ("model",))
        return Forgotten(len(ids), await self._forget_vectors(ids, PROJECT))

    async def forget_session(self, session_id: str) -> Forgotten:
        """Delete the recorded turns of one session."""
        ids = await self._episodic.turn_ids(session_id=session_id)
        changed = await self._episodic.clear_session(session_id)
        return await self._forgot_turns(ids, len(ids) or int(changed))

    async def forget_history(self, older_than_days: float) -> Forgotten:
        """Delete every recorded turn older than this many days."""
        if older_than_days < 0:
            raise MemoryRejected("The number of days cannot be negative.")
        cutoff = time.time() - older_than_days * 86_400
        ids = await self._episodic.turn_ids(before=cutoff)
        return await self._forgot_turns(ids, await self._episodic.delete_before(cutoff))

    async def _forgot_turns(self, ids: list[str], count: int) -> Forgotten:
        if count:
            await scrub_deleted(
                self._tables[PROJECT].pool, *(["turns_fts"] if self._episodic.has_index else [])
            )
        return Forgotten(count, await self._forget_vectors(ids, PROJECT))

    async def _forget_vectors(self, ids: list[str], scope: str) -> bool:
        if not ids or scope != PROJECT or self._semantic is None:
            return True
        return await self._semantic.forget(ids)
