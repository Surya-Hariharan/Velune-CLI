"""Bounded recursive discovery of Ollama stores below a chosen folder."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

import pytest

from tests.test_local_model_recovery import make_store
from velune.providers import ollama_store_scan as scan_mod
from velune.providers.ollama_store_scan import discover_stores, find_stores


def _names(scan, base: Path) -> list[str]:
    return [p.relative_to(base).as_posix() for p in scan.stores]


def test_nested_store_is_found_and_not_descended_into(tmp_path):
    make_store(tmp_path / "AI" / "tools" / "Ollama" / "models", ["phi3:mini"])
    scan = find_stores(tmp_path)
    assert _names(scan, tmp_path) == ["AI/tools/Ollama/models"]
    assert scan.complete


def test_multiple_stores_are_all_found_shallowest_first(tmp_path):
    make_store(tmp_path / "b" / "models", ["a:1"])
    make_store(tmp_path / "a" / "x" / "y" / "models", ["b:1"])
    make_store(tmp_path / "c", ["c:1"])
    scan = find_stores(tmp_path)
    assert _names(scan, tmp_path) == ["c", "b/models", "a/x/y/models"]


def test_the_root_itself_may_be_a_store(tmp_path):
    make_store(tmp_path, ["a:1"])
    assert find_stores(tmp_path).stores == [tmp_path]


def test_depth_limit_is_enforced_and_reported(tmp_path):
    make_store(tmp_path / "1" / "2" / "3" / "4", ["a:1"])  # depth 4: found
    make_store(tmp_path / "1" / "2" / "3" / "4x" / "5", ["a:1"])  # depth 5: not found
    scan = find_stores(tmp_path, max_depth=4)
    assert _names(scan, tmp_path) == ["1/2/3/4"]
    assert scan.stopped == "depth"


def test_folder_limit_stops_the_search(tmp_path):
    for i in range(10):
        (tmp_path / f"d{i}").mkdir()
    scan = find_stores(tmp_path, max_dirs=3)
    assert scan.stopped == "dir_limit" and scan.dirs_scanned == 3


def test_result_limit_stops_the_search(tmp_path):
    for i in range(4):
        make_store(tmp_path / f"s{i}", ["a:1"])
    scan = find_stores(tmp_path, max_results=2)
    assert len(scan.stores) == 2 and scan.stopped == "result_limit"


def test_timeout_returns_what_was_found_so_far(tmp_path):
    make_store(tmp_path / "a", ["a:1"])
    make_store(tmp_path / "b", ["a:1"])
    ticks = iter([0.0, 0.0])  # deadline set, root visited; every later check is past it
    scan = find_stores(tmp_path, timeout=5, clock=lambda: next(ticks, 99.0))
    assert scan.stopped == "timeout"
    assert scan.dirs_scanned == 1 and scan.stores == []


def test_cancel_event_stops_the_search(tmp_path):
    (tmp_path / "a").mkdir()
    event = threading.Event()
    event.set()
    assert find_stores(tmp_path, cancel=event).stopped == "cancelled"


def test_symlink_loop_terminates_and_is_not_followed(tmp_path):
    (tmp_path / "a").mkdir()
    try:
        os.symlink(tmp_path, tmp_path / "a" / "loop", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    make_store(tmp_path / "a" / "models", ["a:1"])
    scan = find_stores(tmp_path)
    assert _names(scan, tmp_path) == ["a/models"]
    assert scan.skipped_links >= 1


def test_a_link_out_of_the_tree_is_not_followed(tmp_path):
    outside = make_store(tmp_path / "outside" / "models", ["a:1"])
    inside = tmp_path / "inside"
    inside.mkdir()
    try:
        os.symlink(outside, inside / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    scan = find_stores(inside)
    assert scan.stores == [] and scan.skipped_links == 1


def test_unreadable_folder_is_counted_and_the_rest_still_searched(tmp_path, monkeypatch):
    make_store(tmp_path / "good" / "models", ["a:1"])
    (tmp_path / "locked").mkdir()
    real = os.scandir

    def flaky(path):
        if Path(path).name == "locked":
            raise PermissionError("denied")
        return real(path)

    monkeypatch.setattr(scan_mod.os, "scandir", flaky)
    scan = find_stores(tmp_path)
    assert _names(scan, tmp_path) == ["good/models"]
    assert scan.inaccessible == 1


def test_missing_root_is_empty_not_an_error(tmp_path):
    scan = find_stores(tmp_path / "nope")
    assert scan.stores == [] and scan.inaccessible == 1


def test_noise_folders_are_skipped_but_dot_ollama_is_searched(tmp_path):
    make_store(tmp_path / "node_modules" / "models", ["a:1"])
    make_store(tmp_path / "$RECYCLE.BIN" / "models", ["a:1"])
    make_store(tmp_path / ".ollama" / "models", ["a:1"])
    assert _names(find_stores(tmp_path), tmp_path) == [".ollama/models"]


def test_a_folder_with_no_store_has_a_plain_summary(tmp_path):
    (tmp_path / "x").mkdir()
    scan = find_stores(tmp_path)
    assert scan.stores == [] and scan.complete
    assert scan.describe().startswith("Searched 2 folder(s)")


@pytest.mark.asyncio
async def test_a_hung_listing_is_abandoned(tmp_path, monkeypatch):
    release = threading.Event()

    def hang(*_a, **_kw):
        release.wait(10)
        return stub_scan

    from velune.providers.ollama_store_scan import StoreScan

    stub_scan = StoreScan()
    monkeypatch.setattr(scan_mod, "find_stores", hang)
    started = time.monotonic()
    try:
        result = await discover_stores(tmp_path, timeout=0.1, grace=0.1)
    finally:
        release.set()
    assert result.stopped == "timeout" and result.stores == []
    assert time.monotonic() - started < 3


@pytest.mark.asyncio
async def test_discover_stores_runs_the_search(tmp_path):
    make_store(tmp_path / "x" / "models", ["a:1"])
    result = await asyncio.wait_for(discover_stores(tmp_path), 10)
    assert _names(result, tmp_path) == ["x/models"]


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows-only")
def test_a_junction_loop_is_not_followed(tmp_path):
    import subprocess

    (tmp_path / "a").mkdir()
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "a" / "loop"), str(tmp_path)],
        capture_output=True,
    )
    if made.returncode != 0:
        pytest.skip("cannot create a junction here")
    make_store(tmp_path / "a" / "models", ["a:1"])
    scan = find_stores(tmp_path)
    assert _names(scan, tmp_path) == ["a/models"]
    assert scan.skipped_links >= 1


# ── the /connect hook ────────────────────────────────────────────────────────


class _Console:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def print(self, *args, **_kw) -> None:
        self.lines.append(" ".join(str(a) for a in args))


class _Repl:
    def __init__(self) -> None:
        self.console = _Console()


@pytest.fixture
def hook(monkeypatch):
    from velune.cli.handlers import model_local

    registered: list[Path] = []

    async def fake_register_store(repl, inspection):
        registered.append(inspection.path)

    async def passthrough(coro, **_kw):
        return await coro

    monkeypatch.setattr(model_local, "_register_store", fake_register_store)
    monkeypatch.setattr("velune.cli.interactive.run_with_status", passthrough)
    return model_local, registered


@pytest.mark.asyncio
async def test_register_finds_a_nested_store_under_a_drive_like_folder(tmp_path, hook):
    model_local, registered = hook
    store = make_store(tmp_path / "AI" / "Ollama" / "models", ["phi3:mini"])
    repl = _Repl()
    await model_local.cmd_model_register(repl, str(tmp_path))
    assert registered == [store]
    assert "Nothing was registered" not in "\n".join(repl.console.lines)


@pytest.mark.asyncio
async def test_register_offers_a_choice_among_several_stores(tmp_path, hook, monkeypatch):
    model_local, registered = hook
    a = make_store(tmp_path / "a" / "models", ["a:1"])
    b = make_store(tmp_path / "b" / "models", ["b:1"])
    seen: dict = {}

    async def pick(title, options, **_kw):
        seen["ids"] = [o.id for o in options]
        return str(b)

    monkeypatch.setattr("velune.cli.interactive.single_select", pick)
    await model_local.cmd_model_register(_Repl(), str(tmp_path))
    assert str(a) in seen["ids"] and len(seen["ids"]) == 3  # two stores + "register all"
    assert registered == [b]


@pytest.mark.asyncio
async def test_register_all_registers_every_store(tmp_path, hook, monkeypatch):
    model_local, registered = hook
    a = make_store(tmp_path / "a" / "models", ["a:1"])
    b = make_store(tmp_path / "b" / "models", ["b:1"])

    async def pick(title, options, **_kw):
        return options[-1].id

    monkeypatch.setattr("velune.cli.interactive.single_select", pick)
    await model_local.cmd_model_register(_Repl(), str(tmp_path))
    assert registered == [a, b]


@pytest.mark.asyncio
async def test_no_store_found_keeps_the_old_message_and_says_what_was_searched(tmp_path, hook):
    model_local, registered = hook
    (tmp_path / "empty").mkdir()
    repl = _Repl()
    await model_local.cmd_model_register(repl, str(tmp_path))
    text = "\n".join(repl.console.lines)
    assert registered == []
    assert "Searched" in text and "Nothing was registered" in text


@pytest.mark.asyncio
async def test_direct_stores_and_files_never_trigger_a_scan(tmp_path, hook, monkeypatch):
    model_local, registered = hook

    def boom(*_a, **_kw):
        raise AssertionError("scan must not run")

    monkeypatch.setattr("velune.providers.ollama_store_scan.discover_stores", boom)
    store = make_store(tmp_path / "Ollama" / "models", ["a:1"])
    await model_local.cmd_model_register(_Repl(), str(store.parent))  # parent-of-store
    bad = tmp_path / "x.bin"
    bad.write_bytes(b"nope")
    await model_local.cmd_model_register(_Repl(), str(bad))  # unsupported file
    assert registered == [store]
