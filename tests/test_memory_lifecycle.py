"""``MemoryLifecycleManager``: nothing it does may break a turn.

What it records and recalls is covered on real files in ``test_memory_store.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from velune.memory.lifecycle import MemoryLifecycleManager


async def test_a_turn_is_masked_stored_and_queued():
    episodic, semantic = MagicMock(), MagicMock()
    episodic.record_turn = AsyncMock(return_value="trn-1")
    manager = MemoryLifecycleManager(episodic, semantic, None)
    text = "password=hunter22 hello"
    assert await manager.record_turn("s", "user", text, model="m", tokens=1, local=True) == "trn-1"
    stored = episodic.record_turn.await_args.kwargs
    assert "hunter22" not in stored["content"] and stored["local"] is True
    assert "hunter22" not in semantic.index_turn.call_args[0][0].content


async def test_a_turn_that_was_not_stored_is_not_queued():
    episodic, semantic = MagicMock(), MagicMock()
    manager = MemoryLifecycleManager(episodic, semantic, None)
    for outcome in ({"return_value": ""}, {"side_effect": RuntimeError("disk full")}):
        episodic.record_turn = AsyncMock(**outcome)
        assert await manager.record_turn("s", "user", "hello") == ""
    semantic.index_turn.assert_not_called()


async def test_one_failing_store_does_not_cost_the_others():
    broken = MagicMock()
    broken.search_by_content = AsyncMock(side_effect=RuntimeError("boom"))
    semantic = SimpleNamespace(search=AsyncMock(side_effect=RuntimeError("boom")))
    graph = SimpleNamespace(
        summary_text=AsyncMock(return_value="Graph: 5 files"),
        find_by_label=AsyncMock(return_value=[]),
    )
    manager = MemoryLifecycleManager(broken, semantic, None, kg_query=graph)
    found = await manager.retrieve("auth flow", "/ws")
    assert [r.content for r in found.results] == ["Graph: 5 files"]


async def test_results_fit_the_budget_and_a_long_one_does_not_end_the_search():
    turns = [
        SimpleNamespace(id=str(i), content=text, session_id="s", created_at=9e12)
        for i, text in enumerate(["auth flow " * 200, "auth flow short"])
    ]
    episodic = MagicMock()
    episodic.search_by_content = AsyncMock(return_value=turns)
    episodic.get_turns = AsyncMock(return_value={})
    found = await MemoryLifecycleManager(episodic, None, None).retrieve("auth flow", "/ws", 50)
    assert [r.content for r in found.results] == ["auth flow short"]
    assert found.total_tokens <= 50
