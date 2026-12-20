"""Background threads that never keep the process alive.

Cancelling an asyncio task does not stop the thread it is waiting on, and some calls cannot be
interrupted at all: a DNS lookup on an unresponsive network takes as long as the resolver wants.
With the standard executor, ``asyncio.run`` and the interpreter both wait for such a thread, so
``/exit`` printed "Goodbye" and the process stayed.

Two pieces fix that:

* :class:`DaemonExecutor` runs ``asyncio.to_thread`` work on daemon threads. Closing it gives
  running work a short time to finish, then leaves it behind.
* A process-wide stop flag (:func:`request_stop`) that long loops check between steps, so work
  that *can* stop early does, at a point where nothing is half-written.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

_log = logging.getLogger("velune.core.background")

#: How long closing the executor waits for work that is still running.
DRAIN_SECONDS = 2.0

_stop = threading.Event()


class WorkStopped(Exception):
    """Raised inside background work because Velune is closing."""


def request_stop() -> None:
    """Ask long-running background work to stop at its next safe point."""
    _stop.set()


def clear_stop() -> None:
    """Forget an earlier stop request (a new session in the same process)."""
    _stop.clear()


def stop_requested() -> bool:
    return _stop.is_set()


def raise_if_stopping() -> None:
    if _stop.is_set():
        raise WorkStopped("Velune is closing")


class DaemonExecutor(ThreadPoolExecutor):
    """A thread pool whose threads are daemons and whose shutdown has a time limit.

    It subclasses ``ThreadPoolExecutor`` because asyncio accepts nothing else as its default
    executor, but starts its own threads: the standard ones are registered for a join at
    interpreter exit that cannot be limited.
    """

    def __init__(self, max_workers: int | None = None, drain_seconds: float = DRAIN_SECONDS):
        super().__init__(max_workers=max_workers, thread_name_prefix="velune-bg")
        self._limit: int = self._max_workers
        self._drain_seconds = drain_seconds
        self._work: queue.SimpleQueue[tuple[Future, Any, tuple, dict] | None] = queue.SimpleQueue()
        self._guard = threading.Lock()
        self._idle = threading.Semaphore(0)
        self._workers: list[threading.Thread] = []
        self._closed = False

    def submit(self, fn, /, *args, **kwargs) -> Future:
        with self._guard:
            if self._closed:
                raise RuntimeError("cannot schedule new futures after shutdown")
            future: Future = Future()
            self._work.put((future, fn, args, kwargs))
            if not self._idle.acquire(blocking=False) and len(self._workers) < self._limit:
                worker = threading.Thread(
                    target=self._run, name=f"velune-bg_{len(self._workers)}", daemon=True
                )
                self._workers.append(worker)
                worker.start()
            return future

    def _run(self) -> None:
        while (item := self._work.get()) is not None:
            future, fn, args, kwargs = item
            if future.set_running_or_notify_cancel():
                try:
                    result = fn(*args, **kwargs)
                except BaseException as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(result)
                    del result
            del item, future, fn, args, kwargs
            self._idle.release()

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._guard:
            self._closed = True
            if cancel_futures:
                while True:
                    try:
                        item = self._work.get_nowait()
                    except queue.Empty:
                        break
                    if item is not None:
                        item[0].cancel()
            for _ in self._workers:
                self._work.put(None)
        if not wait:
            return
        deadline = time.monotonic() + self._drain_seconds
        for worker in self._workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        left = [w.name for w in self._workers if w.is_alive()]
        if left:
            _log.info("Left %d background thread(s) behind at exit.", len(left))


# ---------------------------------------------------------------------------
# Emergency exit
# ---------------------------------------------------------------------------

#: How long the process may live after an orderly shutdown has finished.
EXIT_GRACE_SECONDS = 8.0

_owns_process = False


def claim_process() -> None:
    """Called by the ``velune`` entry point: this process exists only to run Velune."""
    global _owns_process
    _owns_process = True


def force_exit_if_stuck(code: int, grace: float = EXIT_GRACE_SECONDS) -> threading.Timer | None:
    """End the process if it is still alive *grace* seconds from now. A last resort.

    Call it only as the very last step, when the session is saved, every subsystem is closed and
    the terminal is restored: ``os._exit`` runs no cleanup at all. Orderly shutdown does not rely
    on it; it is here for a thread Velune does not control (a dependency's, say) that would
    otherwise keep the process alive for ever. Does nothing unless the ``velune`` entry point
    started this process, so a program that uses Velune as a library is never ended by it.
    """
    if not _owns_process:
        return None

    def _end() -> None:
        import contextlib
        import os
        import sys

        stuck = sorted(
            t.name
            for t in threading.enumerate()
            if t.is_alive() and not t.daemon and t is not threading.main_thread()
        )
        with contextlib.suppress(Exception):
            sys.stderr.write(
                "Velune finished, but something kept it running "
                f"({', '.join(stuck) or 'unknown'}); it was ended.\n"
            )
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        os._exit(code)

    timer = threading.Timer(grace, _end)
    timer.name = "velune-exit-fallback"
    timer.daemon = True
    timer.start()
    return timer
