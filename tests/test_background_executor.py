"""Background threads are bounded at exit, and connections never outlive a cancellation."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time

import pytest

from velune.core import background
from velune.core.background import DaemonExecutor, WorkStopped


def test_results_errors_and_queueing():
    pool = DaemonExecutor(max_workers=2)
    assert list(pool.map(lambda n: n * 2, range(20))) == [n * 2 for n in range(20)]
    with pytest.raises(ZeroDivisionError):
        pool.submit(lambda: 1 / 0).result(5)
    assert len(pool._workers) <= 2
    pool.shutdown()
    with pytest.raises(RuntimeError):
        pool.submit(print)


def test_shutdown_lets_short_work_finish_but_is_bounded():
    pool = DaemonExecutor(max_workers=2, drain_seconds=0.5)
    done = threading.Event()
    pool.submit(lambda: (time.sleep(0.1), done.set()))
    pool.submit(time.sleep, 30)
    start = time.monotonic()
    pool.shutdown()
    assert done.is_set()
    assert time.monotonic() - start < 3


def test_a_process_with_a_blocked_worker_ends():
    code = (
        "import asyncio, time\n"
        "from velune.kernel.entrypoint import run_async\n"
        "async def main():\n"
        "    t = asyncio.create_task(asyncio.to_thread(time.sleep, 60))\n"
        "    await asyncio.sleep(0.2)\n"
        "    t.cancel()\n"
        "run_async(main())\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=25)
    assert proc.returncode == 0, proc.stderr
    assert "Traceback" not in proc.stderr


def test_indexing_stops_and_keeps_the_previous_cache(tmp_path):
    from velune.repository.cognition import RepositoryCognitionService

    (tmp_path / "a.py").write_text("def a(): pass\n")
    service = RepositoryCognitionService(tmp_path)
    service.index(force=True)
    before = service.indexer.cache_path.read_bytes()
    (tmp_path / "b.py").write_text("def b(): pass\n")
    background.request_stop()
    with pytest.raises(WorkStopped):
        service.index(force=True)
    assert service.indexer.cache_path.read_bytes() == before


def test_the_fallback_never_ends_a_process_velune_does_not_own():
    assert background.force_exit_if_stuck(0, grace=0.0) is None


async def test_a_cancelled_read_closes_its_connection(tmp_path, monkeypatch):
    import aiosqlite

    from velune.memory.storage.sqlite_pool import SQLiteConnectionPool

    pool = SQLiteConnectionPool(tmp_path / "x.db")
    opened = []
    real_connect = aiosqlite.connect

    async def connect(*args, **kwargs):
        conn = await real_connect(*args, **kwargs)
        opened.append(conn)

        async def execute(*_a, **_k):
            await asyncio.sleep(60)

        conn.execute = execute
        return conn

    monkeypatch.setattr(aiosqlite, "connect", connect)

    async def use():
        async with pool.read():
            pass

    task = asyncio.create_task(use())
    while not opened:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert opened[0]._connection is None, "the cancelled read left its connection open"


@pytest.mark.parametrize(("body", "code"), [("pass", 0), ("raise RuntimeError('boom')", 1)])
def test_the_fallback_keeps_the_exit_code(body, code):
    """A stray non-daemon thread: the process still ends, reporting what really happened."""
    script = (
        "import threading, time, types\n"
        "from velune.core import background\n"
        "background.force_exit_if_stuck.__defaults__ = (1.0,)\n"
        "background.claim_process()\n"
        "import velune.cli.repl as repl\n"
        "from velune.kernel import entrypoint\n"
        "class Repl:\n"
        "    def __init__(self, _runtime): pass\n"
        "    async def run(self, **_k):\n"
        "        threading.Thread(target=time.sleep, args=(60,), name='stray').start()\n"
        f"        {body}\n"
        "repl.VeluneREPL = Repl\n"
        "container = types.SimpleNamespace(get=lambda _k: None, get_optional=lambda _k: None)\n"
        "entrypoint.launch(types.SimpleNamespace(container=container, env=None))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=40
    )
    assert "stray" in proc.stderr
    assert proc.returncode == code, proc.stderr
