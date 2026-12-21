"""Integration tests for recorded history: storage, the terminal commands, and failures.

Real, file-backed SQLite, without mocks. Recall and deletion are in tests/test_memory_store.py.

Run with: pytest tests/integration/test_memory_persistence.py -v -m integration
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from tests.async_run import run_with_deadline
from velune.cli.commands.memory import memory_cmd
from velune.cli.context import CLIContext
from velune.core.runtime import RuntimeContext
from velune.kernel.config import VeluneConfig
from velune.kernel.lifecycle import LifecycleCoordinator
from velune.kernel.registry import ServiceContainer
from velune.memory.lifecycle import MemoryLifecycleManager
from velune.memory.storage.sqlite_pool import SQLiteConnectionPool
from velune.memory.store import MemoryStore
from velune.memory.tiers.episodic import EpisodicMemory

pytestmark = pytest.mark.integration


def test_memory_commands_use_live_episodic_store_and_preserve_legacy_access(tmp_path):
    pool = SQLiteConnectionPool(tmp_path / "cognitive.db")
    episodic = EpisodicMemory(pool)

    async def seed():
        await pool.startup()
        try:
            await episodic.initialize()
            for session in ("selected", "other"):
                await episodic.start_session(str(tmp_path), "local", "normal", session_id=session)
                await episodic.record_turn(session, "user", f"live {session}", tokens=10)
            assert (await episodic.inspect_turns("selected"))[0][1:] == (
                "selected",
                "user",
                "live selected",
            )
            assert await episodic.count_turns() == 2
            await episodic.end_session("selected")
            await episodic.set_session_summary("selected", "a summary to clear")
            async with pool.write() as conn:
                await conn.execute(
                    "CREATE TABLE conversation_turns (id INTEGER PRIMARY KEY, session_id TEXT, "
                    "role TEXT, content TEXT, timestamp REAL, metadata TEXT)"
                )
                await conn.execute(
                    "INSERT INTO conversation_turns VALUES "
                    "(1, 'selected', 'user', 'legacy selected', 1, '{}'), "
                    "(2, 'legacy-only', 'user', 'legacy retained', 2, '{}')"
                )
                await conn.execute("CREATE TABLE execution_steps (session_id TEXT)")
                await conn.execute("INSERT INTO execution_steps VALUES ('selected'), ('other')")
                await conn.execute(
                    "INSERT INTO memory_tags (turn_id, tag) "
                    "SELECT id, 'test-tag' FROM turns WHERE session_id = 'selected'"
                )
            assert await episodic.count_turns() == 4
        finally:
            await pool.shutdown()

    run_with_deadline(seed())
    runner = CliRunner()

    def invoke(*args):
        container = ServiceContainer()
        lifecycle = LifecycleCoordinator()
        lifecycle.register("sqlite_pool", pool)
        store = MemoryStore(pool, None, episodic=episodic)
        lifecycle.register("memory_store", store)
        container.register_instance("runtime.memory_store", store)
        container.register_instance("runtime.lifecycle", lifecycle)
        container.register_instance("runtime.episodic_session_memory", episodic)
        runtime = RuntimeContext(tmp_path, None, VeluneConfig(), Console(), "velune", container)
        ctx = CLIContext(tmp_path, None, False, runtime, json_mode=True)
        result = runner.invoke(memory_cmd, args, obj=ctx)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    def history(*args):
        return [row["content"] for row in invoke("list", "--history", *args)["turns"]]

    before = history()
    assert set(before[:2]) == {"live other", "live selected"}
    assert before[2:] == ["legacy retained", "legacy selected"]
    assert history("--session", "selected", "--limit", "1") == ["live selected"]

    forget = ("forget", "session", "--session", "selected", "--yes")
    assert invoke(*forget) == {"deleted": 1, "vectors_removed": True}
    assert invoke(*forget)["deleted"] == 0
    assert history("--session", "selected") == []
    assert history() == ["live other", "legacy retained"]
    assert not pool.is_healthy

    async def verify_clear():
        async with pool.read() as conn:
            session = await conn.execute(
                "SELECT summary, total_tokens FROM sessions WHERE id = 'selected'"
            )
            assert tuple(await session.fetchone()) == (None, 0)
            tags = await conn.execute("SELECT COUNT(*) FROM memory_tags")
            assert (await tags.fetchone())[0] == 0
            steps = await conn.execute("SELECT session_id FROM execution_steps")
            assert [row[0] for row in await steps.fetchall()] == ["other"]

    run_with_deadline(verify_clear())


async def test_cancelled_sqlite_write_rolls_back_before_shutdown(tmp_path):
    db_path = tmp_path / "cognitive.db"
    pool = SQLiteConnectionPool(db_path)
    await pool.startup()
    episodic = EpisodicMemory(pool)
    try:
        await episodic.initialize()
        await episodic.start_session(str(tmp_path), "local", "normal", session_id="session")
        await episodic.record_turn("session", "user", "keep this turn")
        with pytest.raises(asyncio.CancelledError):
            async with pool.write() as conn:
                await conn.execute("DELETE FROM turns WHERE session_id = ?", ("session",))
                raise asyncio.CancelledError
    finally:
        await pool.shutdown()

    assert [turn.content for turn in await episodic.get_session_history("session")] == [
        "keep this turn"
    ]


async def _make_manager(db_path: Path) -> tuple[MemoryLifecycleManager, SQLiteConnectionPool]:
    pool = SQLiteConnectionPool(db_path)
    await pool.startup()
    episodic = EpisodicMemory(pool)
    await episodic.initialize()
    return MemoryLifecycleManager(episodic, None, None), pool


async def test_record_turn_against_a_session_that_was_never_started_does_not_raise(tmp_path):
    """Regression guard: on a fresh `velune` launch, the REPL's synchronous
    `_start_episodic_session()` can race Tier-1's background bootstrap (see
    `VeluneREPL.on_warm_complete`) and fall back to a session id with no row
    in `sessions`. `EpisodicMemory.record_turn()`'s INSERT then fails its
    `turns.session_id` foreign key — this must be caught and logged, not
    raised, and it must not hand back a turn id for a write that never
    happened (the old behavior queued that fake id for embedding, which
    could then never succeed either — see `MemoryLifecycleManager.record_turn`'s
    `if self.semantic_memory and turn_id:` guard)."""
    manager, pool = await _make_manager(tmp_path / "cognitive.db")
    try:
        turn_id = await manager.record_turn(
            session_id="never-started", role="user", content="hello"
        )
        assert turn_id == "", "a failed write must not report a fake turn id"

        turns = await manager.episodic_memory.get_session_history("never-started")
        assert turns == []
    finally:
        await pool.shutdown()
