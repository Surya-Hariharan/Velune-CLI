"""``/connect`` as the one place to find and connect local models.

Covers the pieces added for external-drive support: the folder browser opening on
the drive list (and surviving a drive that will not answer), the opt-in launcher
that serves a store on another drive, `/connect ollama <path>` routing, and the
old ``/model`` subcommands pointing at ``/connect``.
"""

from __future__ import annotations

import pytest

from velune.cli.interactive.widgets import dir_browser
from velune.providers import ollama_manager
from velune.providers.ollama_manager import OllamaManager


class _Console:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def print(self, *args, **_kw) -> None:
        self.lines.append(" ".join(str(a) for a in args))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


# ── folder browser ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _fresh_drive_cache(monkeypatch):
    monkeypatch.setattr(dir_browser, "_drive_cache", None)


def test_browser_opens_on_the_drive_list_not_the_home_folder():
    assert dir_browser.DirBrowserWidget()._current is None


def test_drive_list_survives_probes_that_fail(monkeypatch):
    def boom():
        raise OSError("drive not ready")

    monkeypatch.setattr(dir_browser, "_partition_roots", boom)
    monkeypatch.setattr(dir_browser, "_probe_letters", lambda: [])
    assert isinstance(dir_browser._list_drives(), list)  # no exception, no hang


def test_drive_rows_lead_with_home_then_each_drive(monkeypatch, tmp_path):
    monkeypatch.setattr(dir_browser, "_list_drives", lambda: [tmp_path])
    rows = dir_browser.drive_rows()
    assert rows[0][1].startswith("~")
    assert rows[1][0] == str(tmp_path)
    assert rows[1][2].startswith("drive")


def test_a_hung_call_is_abandoned_instead_of_freezing_the_picker():
    import time

    started = time.monotonic()
    result = dir_browser._call_with_timeout(lambda: time.sleep(5), 0.1, "gave-up")
    assert result == "gave-up"
    assert time.monotonic() - started < 2


def test_a_folder_holding_a_store_is_flagged(tmp_path):
    outer = tmp_path / "Ollama"
    (outer / "models" / "manifests").mkdir(parents=True)
    (outer / "models" / "blobs").mkdir()
    from velune.providers.ollama_store import OllamaModelStore

    rows = dir_browser.browse_rows(tmp_path, OllamaModelStore.is_valid_root)
    meta = {label: m for _id, label, m in rows}
    assert meta["Ollama/"] == "contains an Ollama store"


# ── serving a store on another drive ─────────────────────────────────────────


@pytest.fixture
def _no_started(monkeypatch):
    monkeypatch.setattr(ollama_manager, "_started_proc", None)


@pytest.mark.asyncio
async def test_start_serving_refuses_when_a_daemon_is_already_running(monkeypatch, _no_started):
    async def running(self):
        return True

    monkeypatch.setattr(OllamaManager, "is_running", running)
    manager = OllamaManager()
    try:
        result = await manager.start_serving("E:/models")
    finally:
        await manager.close()
    assert not result.ok and not result.started
    assert "already running" in result.message
    assert ollama_manager._started_proc is None


class _FakeProc:
    pid = 987654

    def __init__(self) -> None:
        self.terminated = False

    def poll(self):
        return None

    def terminate(self) -> None:
        self.terminated = True


@pytest.mark.asyncio
async def test_start_serving_points_ollama_at_the_store_and_stops_only_its_own(
    monkeypatch, _no_started
):
    states = iter([False, True])  # not running before launch, answering after

    async def running(self):
        return next(states)

    seen: dict = {}
    proc = _FakeProc()

    def fake_popen(argv, **kw):
        seen["argv"], seen["env"] = argv, kw["env"]
        return proc

    monkeypatch.setattr(OllamaManager, "is_running", running)
    monkeypatch.setattr(ollama_manager, "ollama_executable", lambda: "ollama")
    monkeypatch.setattr(ollama_manager.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ollama_manager.atexit, "register", lambda *_a: None)
    monkeypatch.setattr(
        "velune.providers.endpoints.ollama_socket_address", lambda: ("127.0.0.1", 11434)
    )
    manager = OllamaManager()
    try:
        result = await manager.start_serving("E:/models")
    finally:
        await manager.close()
    assert result.ok and result.started
    assert seen["argv"] == ["ollama", "serve"]
    from pathlib import Path

    assert seen["env"]["OLLAMA_MODELS"] == str(Path("E:/models"))

    assert ollama_manager.stop_started_server() is True
    assert proc.terminated
    assert ollama_manager.stop_started_server() is False  # nothing left to stop


def test_nothing_is_stopped_that_velune_did_not_start(monkeypatch, _no_started):
    assert ollama_manager.stop_started_server() is False


@pytest.mark.asyncio
async def test_start_serving_will_not_start_a_remote_host(monkeypatch, _no_started):
    async def running(self):
        return False

    monkeypatch.setattr(OllamaManager, "is_running", running)
    monkeypatch.setattr(
        "velune.providers.endpoints.ollama_socket_address", lambda: ("10.0.0.5", 11434)
    )
    manager = OllamaManager()
    try:
        result = await manager.start_serving("E:/models")
    finally:
        await manager.close()
    assert not result.ok and "remote host" in result.message


# ── /connect routing ─────────────────────────────────────────────────────────


def test_local_providers_are_in_the_connect_picker_group():
    from velune.cli import provider_ui

    row = provider_ui._row("ollama")
    assert row.group == "Local"
    assert provider_ui._row("anthropic").group == "Cloud"


@pytest.mark.asyncio
async def test_connect_ollama_outside_the_repl_says_where_to_run_it():
    from velune.cli import provider_ui

    console = _Console()
    await provider_ui.ProviderPalette(console=console, container=None).run("ollama")
    assert "inside the Velune REPL" in console.text


@pytest.mark.asyncio
async def test_connect_ollama_with_a_path_passes_the_path_on(monkeypatch):
    from velune.cli import provider_ui
    from velune.cli.handlers import local_connect, providers

    got: dict = {}

    async def fake_connect_local(repl, pid, arg=""):
        got.update(pid=pid, arg=arg)

    monkeypatch.setattr(local_connect, "connect_local", fake_connect_local)

    class _Repl:
        console = _Console()
        container = None
        _pending_prompt_text = ""

    await providers.cmd_login(_Repl(), r"ollama E:\Ollama\models")
    assert got == {"pid": "ollama", "arg": r"E:\Ollama\models"}
    assert _Repl._pending_prompt_text == ""  # the path is not chat text
    assert provider_ui  # imported for the patch target above


@pytest.mark.asyncio
async def test_connect_ollama_path_registers_a_store_on_another_drive(monkeypatch, tmp_path):
    from velune.cli.handlers import local_connect, model_local

    seen: dict = {}

    async def fake_register(repl, raw):
        seen["raw"] = raw

    monkeypatch.setattr(model_local, "cmd_model_register", fake_register)
    await local_connect.connect_local(object(), "ollama", str(tmp_path))
    assert seen["raw"] == str(tmp_path)


# ── /model is the switcher only ──────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sub", ["discover", "connect", "locate", "locations", "register", "recheck", "relocate"]
)
async def test_old_model_subcommands_point_at_connect(sub):
    from velune.cli.handlers.model import cmd_model

    class _Repl:
        console = _Console()

    repl = _Repl()
    await cmd_model(repl, f"{sub} E:/whatever")
    assert "/connect" in repl.console.text and "moved" in repl.console.text
