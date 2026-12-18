"""Bounded, read-only search for Ollama model stores below a chosen folder.

``inspect_path`` only recognises a store at the folder itself or one level away.
When someone points ``/connect ollama`` at a drive or a parent folder
(``E:\\``, ``D:\\AI``), the stores may be several levels down, and there may be
more than one. This module finds them without ever being able to hang, loop or
crawl a whole disk:

* breadth-first and iterative, so shallow stores are found first and deep trees
  cannot hit the recursion limit;
* limits on depth, folders visited, results and wall-clock time;
* symlinks and Windows junctions are never followed (so a link loop or a link
  out of the tree is harmless), with a realpath guard as a second defence;
* an unreadable folder is counted and skipped, never fatal;
* a store is recorded and not descended into (its ``blobs/`` can be huge).

Nothing here writes, and nothing is read except directory listings.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from velune.providers.ollama_store import OllamaModelStore

DEFAULT_MAX_DEPTH = 4
DEFAULT_MAX_DIRS = 5000
DEFAULT_MAX_RESULTS = 20
DEFAULT_TIMEOUT = 8.0

_REPARSE_POINT = 0x400  # Windows FILE_ATTRIBUTE_REPARSE_POINT (junctions, mount points)

# Never worth searching, and often slow or protected.
_SKIP_NAMES = frozenset(
    {
        "$recycle.bin",
        "system volume information",
        "windows",
        "program files",
        "program files (x86)",
        "node_modules",
        ".git",
        "__pycache__",
    }
)


@dataclass
class StoreScan:
    """What a search found, and why it stopped if it did not finish."""

    stores: list[Path] = field(default_factory=list)
    dirs_scanned: int = 0
    inaccessible: int = 0
    skipped_links: int = 0
    #: ``None`` when the search completed; else "timeout", "dir_limit", "depth",
    #: "result_limit" or "cancelled" — some folders were not searched.
    stopped: str | None = None

    @property
    def complete(self) -> bool:
        return self.stopped is None

    def describe(self) -> str:
        """One line for the user: how much was searched and what was left out."""
        parts = [f"Searched {self.dirs_scanned} folder(s)"]
        notes = []
        if self.inaccessible:
            notes.append(f"{self.inaccessible} not readable")
        if self.skipped_links:
            notes.append(f"{self.skipped_links} link(s) skipped")
        if notes:
            parts.append(f"({', '.join(notes)})")
        reason = {
            "timeout": "stopped at the time limit",
            "dir_limit": "stopped at the folder limit",
            "depth": "folders deeper than the search depth were not searched",
            "result_limit": "stopped after enough stores were found",
            "cancelled": "cancelled",
        }.get(self.stopped or "")
        text = " ".join(parts)
        return f"{text}; {reason}." if reason else f"{text}."


def _key(path: str | os.PathLike[str]) -> str:
    try:
        text = os.path.realpath(path)
    except OSError:
        text = str(path)
    text = text.rstrip("\\/")
    return text.lower() if sys.platform in ("win32", "darwin") else text


def _is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        return bool(attrs & _REPARSE_POINT)
    except OSError:
        return True  # cannot tell, so do not follow


def find_stores(
    root: Path | str,
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_dirs: int = DEFAULT_MAX_DIRS,
    max_results: int = DEFAULT_MAX_RESULTS,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: threading.Event | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> StoreScan:
    """Search below *root* for Ollama stores (``manifests/`` + ``blobs/``)."""
    scan = StoreScan()
    start = Path(root).expanduser()
    deadline = clock() + timeout
    visited: set[str] = set()
    found: set[str] = set()
    queue: deque[tuple[Path, int]] = deque([(start, 0)])
    depth_cut = False

    while queue:
        if cancel is not None and cancel.is_set():
            scan.stopped = "cancelled"
            return scan
        if clock() > deadline:
            scan.stopped = "timeout"
            return scan
        if scan.dirs_scanned >= max_dirs:
            scan.stopped = "dir_limit"
            return scan

        path, depth = queue.popleft()
        key = _key(path)
        if key in visited:
            continue
        visited.add(key)
        scan.dirs_scanned += 1

        if OllamaModelStore.is_valid_root(path):
            if key not in found:
                found.add(key)
                scan.stores.append(path)
                if len(scan.stores) >= max_results:
                    scan.stopped = "result_limit"
                    return scan
            continue  # never search inside a store
        if depth >= max_depth:
            depth_cut = True
            continue

        try:
            with os.scandir(path) as it:
                children: list[Path] = []
                for entry in it:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            if entry.is_symlink() and entry.is_dir():
                                scan.skipped_links += 1
                            continue
                    except OSError:
                        scan.inaccessible += 1
                        continue
                    if entry.name.lower() in _SKIP_NAMES:
                        continue
                    if _is_link(entry):
                        scan.skipped_links += 1
                        continue
                    children.append(Path(entry.path))
        except OSError:
            scan.inaccessible += 1
            continue
        for child in sorted(children, key=lambda p: p.name.lower()):
            queue.append((child, depth + 1))

    if depth_cut:
        scan.stopped = "depth"
    return scan


async def discover_stores(
    root: Path | str, *, grace: float = 2.0, timeout: float = DEFAULT_TIMEOUT, **kwargs
) -> StoreScan:
    """:func:`find_stores` off the event loop, abandoned if a drive stops answering.

    The search itself checks its deadline between folders; this wrapper covers a
    single listing that never returns (a dead network or removable drive) by
    giving up after ``timeout + grace`` and leaving the daemon thread behind.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[StoreScan] = loop.create_future()
    cancel = threading.Event()

    def _deliver(value: StoreScan | BaseException) -> None:
        if future.done():
            return
        if isinstance(value, BaseException):
            future.set_exception(value)
        else:
            future.set_result(value)

    def _run() -> None:
        try:
            result: StoreScan | BaseException = find_stores(
                root, timeout=timeout, cancel=cancel, **kwargs
            )
        except BaseException as exc:  # delivered to the awaiting task, not lost
            result = exc
        try:
            loop.call_soon_threadsafe(_deliver, result)
        except RuntimeError:
            pass  # loop already closed

    threading.Thread(target=_run, daemon=True, name="ollama-store-scan").start()
    try:
        return await asyncio.wait_for(asyncio.shield(future), timeout + grace)
    except asyncio.TimeoutError:
        cancel.set()
        return StoreScan(stopped="timeout")
