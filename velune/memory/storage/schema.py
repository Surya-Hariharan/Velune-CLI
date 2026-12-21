"""The ``memories`` table and the full-text indexes, shared by the project and user databases."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

logger = logging.getLogger("velune.memory.storage.schema")

KINDS = ("fact", "preference", "convention", "decision")
MAX_TEXT_CHARS = 2000

MEMORIES_TABLE = f"""
CREATE TABLE IF NOT EXISTS memories (
    seq          INTEGER PRIMARY KEY,
    id           TEXT    NOT NULL UNIQUE,
    kind         TEXT    NOT NULL CHECK (kind IN ('fact', 'preference', 'convention', 'decision')),
    text         TEXT    NOT NULL CHECK (length(text) BETWEEN 1 AND {MAX_TEXT_CHARS}),
    pinned       INTEGER NOT NULL DEFAULT 0,
    origin       TEXT    NOT NULL DEFAULT 'user' CHECK (origin IN ('user', 'model')),
    session_id   TEXT,
    text_hash    TEXT    NOT NULL UNIQUE,
    created_at   REAL    NOT NULL,
    updated_at   REAL    NOT NULL,
    last_used_at REAL,
    use_count    INTEGER NOT NULL DEFAULT 0
)
"""


async def ensure_search_index(
    conn: Any, *, table: str, column: str, content: str, key: str, only_if: str = "1"
) -> bool:
    """Create the full-text index over ``table.column`` with triggers that keep it current.

    *content* is the table or view the index reads its text from, *key* its integer key and
    *only_if* a condition (``{row}`` is the trigger's row) for rows that belong in the index.
    Returns False when this SQLite has no FTS5; callers then search with ``LIKE``. Triggers
    left by a build that had it are removed, or every write to *table* would fail.
    """
    fts = f"{table}_fts"
    new, old = only_if.format(row="new"), only_if.format(row="old")
    rowid = "seq" if key == "seq" else "rowid"
    add = f"INSERT INTO {fts}(rowid, {column}) SELECT new.{rowid}, new.{column} WHERE {new};"  # noqa: S608  # nosec B608
    drop = (
        f"INSERT INTO {fts}({fts}, rowid, {column}) "  # noqa: S608  # nosec B608
        f"SELECT 'delete', old.{rowid}, old.{column} WHERE {old};"
    )
    triggers = {
        f"{fts}_insert": f"AFTER INSERT ON {table} BEGIN {add} END",
        f"{fts}_delete": f"AFTER DELETE ON {table} BEGIN {drop} END",
        # One trigger for both steps: SQLite does not promise an order between two, and
        # adding the new text before dropping the old would leave the row out of the index.
        f"{fts}_update": f"AFTER UPDATE ON {table} BEGIN {drop} {add} END",
    }
    marks = ",".join("?" * len(triggers))
    cursor = await conn.execute(
        f"SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ({marks})",  # noqa: S608  # nosec B608
        tuple(triggers),
    )
    complete = (await cursor.fetchone())[0] == len(triggers)
    try:
        await conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {fts} USING fts5({column}, "
            f"content='{content}', content_rowid='{key}', tokenize='porter unicode61')"
        )
        await conn.execute(f"SELECT rowid FROM {fts} LIMIT 1")  # noqa: S608  # nosec B608
    except sqlite3.OperationalError as exc:
        logger.info("Full-text search unavailable (%s); searching %s with LIKE.", exc, table)
        for name in triggers:
            await conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        return False
    if not complete:
        for name, body in triggers.items():
            await conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} {body}")
        # Rows written while the triggers were missing are not in the index yet.
        await conn.execute(f"INSERT INTO {fts}({fts}) VALUES ('rebuild')")  # noqa: S608  # nosec B608
    return True


async def scrub_deleted(pool: Any, *indexes: str) -> None:
    """Make deleted text unrecoverable from the database files, as far as SQLite allows.

    ``secure_delete`` (set by the pool) zeroes freed pages; this also merges the search
    index, which otherwise keeps deleted words until its next merge, and empties the WAL.
    """
    try:
        async with pool.write() as conn:
            for fts in indexes:
                await conn.execute(f"INSERT INTO {fts}({fts}) VALUES ('optimize')")  # noqa: S608  # nosec B608
    except sqlite3.OperationalError as exc:
        logger.debug("Could not merge the search index: %s", exc)
    try:
        async with pool.write() as conn:
            await conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError as exc:
        logger.debug("Could not empty the WAL: %s", exc)
