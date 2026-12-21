"""Every place that reports on memory shows the same numbers, and the real ones.

``/memory status``, ``velune memory status`` and ``velune doctor`` all use
``MemoryLifecycleManager.health()``. Two of its counts were always 0: one because the vector
store's ``table_size`` is a property and was called, the other because sessions were looked up
under an empty workspace. A callable mock hid the first, so these tests use real stores.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from rich.console import Console

from velune.cli.display.memory_view import MemoryDisplayView
from velune.memory.lifecycle import MemoryHealth, MemoryLifecycleManager, read_memory_health
from velune.memory.storage.lancedb_store import LanceDBStore
from velune.memory.storage.sqlite_pool import SQLiteConnectionPool
from velune.memory.store import MemoryStore
from velune.memory.tiers.episodic import EpisodicMemory
from velune.memory.tiers.semantic import SemanticMemory


def _health(**overrides) -> MemoryHealth:
    base = {"episodic_sessions": 2, "semantic_indexed_count": 17, "lancedb_size_mb": 4.2}
    return MemoryHealth(**{**base, **overrides})


async def test_health_counts_what_is_really_stored(tmp_path):
    pool = SQLiteConnectionPool(tmp_path / "c.db")
    await pool.startup()
    episodic = EpisodicMemory(pool)
    await episodic.initialize()
    await episodic.start_session(str(tmp_path), "m", "normal", session_id="s1")
    await episodic.record_turn("s1", "user", "hello")
    vectors = LanceDBStore(tmp_path / "vectors")
    vectors._table, vectors._degraded = [1, 2, 3], False  # only its length is read
    store = MemoryStore(pool, None)
    await store.initialize()
    await store.add("use pnpm")
    manager = MemoryLifecycleManager(episodic, SemanticMemory(vectors, None), None, store=store)
    try:
        health = await manager.health()
    finally:
        await pool.shutdown()
    assert (health.episodic_sessions, health.episodic_turns) == (1, 1)
    assert health.semantic_indexed_count == 3
    assert health.project_memories == 1


async def test_read_memory_health_never_raises_or_creates_the_user_database(tmp_path, monkeypatch):
    monkeypatch.setenv("VELUNE_DATA_HOME", str(tmp_path / "data"))
    health = await read_memory_health(tmp_path)
    assert (health.episodic_sessions, health.project_memories, health.user_memories) == (0, 0, 0)
    assert not (tmp_path / "data" / "user_memory.db").exists()


def test_status_says_why_a_store_is_off():
    out = io.StringIO()
    view = MemoryDisplayView(Console(file=out, width=140))
    view.render_status(
        _health(semantic_off_reason="Ollama is not connected"), auto_save=True, left_out=[]
    )
    assert "Ollama is not connected. Word search still works." in out.getvalue()


# ---------------------------------------------------------------------------
# doctor's _check_memory_health — same metrics, no direct file-size reimpl
# ---------------------------------------------------------------------------


@pytest.fixture
def existing_memory_store(tmp_path, monkeypatch):
    """A workspace that already has a memory store, in an isolated data dir.

    `_check_memory_health` is read-only and reports "no store yet" for folders
    Velune was never used in, so the tests below must give it a store to read —
    and must not depend on (or touch) the developer's real app-data directory,
    which is why they passed locally but failed on a clean CI checkout.
    """
    from velune.core.paths import COGNITIVE_DB_NAME, workspace_storage_dir

    monkeypatch.setenv("VELUNE_DATA_HOME", str(tmp_path / "data"))
    (workspace_storage_dir(Path.cwd()) / COGNITIVE_DB_NAME).touch()


def test_check_memory_health_uses_read_memory_health(monkeypatch, existing_memory_store):
    """_check_memory_health() imports read_memory_health locally on each
    call, so the patch has to target its source module — not a name cached
    on the doctor module — to actually take effect."""
    from velune.cli.commands import doctor as doctor_module

    async def fake_read(_workspace):
        return _health(episodic_sessions=5, semantic_indexed_count=9, lancedb_size_mb=1.5)

    monkeypatch.setattr("velune.memory.lifecycle.read_memory_health", fake_read)

    result = doctor_module._check_memory_health()
    assert result["status"] == "ok"
    assert "5 session(s)" in result["message"]
    assert "9 indexed" in result["message"]
    assert "1.5 MB" in result["message"]


def test_check_memory_health_degrades_on_error(monkeypatch, existing_memory_store):
    async def fake_read(_workspace):
        raise RuntimeError("disk full")

    monkeypatch.setattr("velune.memory.lifecycle.read_memory_health", fake_read)

    from velune.cli.commands import doctor as doctor_module

    result = doctor_module._check_memory_health()
    assert result["status"] == "warn"
    assert "disk full" in result["message"]
