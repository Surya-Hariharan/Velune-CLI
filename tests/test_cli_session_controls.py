"""Offline CLI behaviour for disconnect, startup, model sync and foreground cancellation."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from rich.console import Console

from velune.cli import model_prefs
from velune.cli.fullscreen import FullscreenREPLUI
from velune.cli.handlers import model, providers, settings
from velune.cli.interrupts import InterruptController
from velune.cli.repl import VeluneREPL
from velune.cli.sessions import SessionStore
from velune.models.registry import ModelCapabilityRegistry
from velune.providers.connections import disconnected, set_connected
from velune.providers.ollama_store import OllamaModelStore
from velune.providers.registry import ProviderRegistry


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(model_prefs, "DEFAULT_PREFS_PATH", tmp_path / "prefs.json")
    return tmp_path


def test_checkpoint_resumes_only_completed_session_in_same_workspace_and_provider(home):
    store = SessionStore(home / "sessions")
    ws = str(home / "work")
    messages = [{"role": "user", "content": "question"}, {"role": "assistant", "content": "answer"}]
    store.save(messages, workspace=ws, model_id="tiny", session_id="abc")
    store.remember_current(ws, "abc", "ollama/tiny")
    restarted = SessionStore(store.root)
    assert restarted.current(ws, "ollama/tiny") == "abc"
    assert restarted.current(ws, "cloud/tiny") is None
    assert restarted.current(str(home / "other"), "ollama/tiny") is None
    restarted.save(messages[:1], workspace=ws, model_id="tiny", session_id="abc")
    assert restarted.current(ws, "ollama/tiny") is None
    restarted._checkpoint_path(ws).write_text("malformed")
    assert restarted.current(ws, "ollama/tiny") is None


async def test_disconnect_persists_without_erasing_keys_or_favorites(home, monkeypatch):
    from velune.providers import keystore

    monkeypatch.setattr(keystore, "has_key", lambda name: True)
    registry = ProviderRegistry()
    adapter = AsyncMock()
    registry.register("openai", adapter)
    model_prefs.save_active_model("openai", "example")
    model_prefs.toggle_favorite("example")
    repl = SimpleNamespace(
        active_model=SimpleNamespace(provider_id="openai"),
        console=Mock(),
        container={"runtime.provider_registry": registry},
    )
    await providers.cmd_disconnect(repl, "cloud openai")
    adapter.shutdown.assert_awaited_once()
    assert repl.active_model is None
    assert model_prefs.load_active_model() is None
    assert "example" in model_prefs.load_favorites()
    assert disconnected("openai") and ProviderRegistry().get("openai") is None
    assert not registry.check_provider_available("openai")
    set_connected("openai", True)
    assert registry.check_provider_available("openai")


async def test_service_disconnect_delegates():
    repl = SimpleNamespace(_cmd_mcp=AsyncMock(), _cmd_resource=AsyncMock())
    await providers.cmd_disconnect(repl, "mcp docs")
    await providers.cmd_disconnect(repl, "resource docker")
    repl._cmd_mcp.assert_awaited_once_with("disconnect docs")
    repl._cmd_resource.assert_awaited_once_with("disconnect docker")


async def test_mcp_disconnect_survives_restart_until_manual_reconnect(home):
    from velune.cli.handlers.mcp import cmd_mcp
    from velune.mcp.registry import MCPServerRegistry, ServerConfig

    registry = MCPServerRegistry(workspace=home)
    registry.register(ServerConfig(name="docs"))
    repl = SimpleNamespace(console=Mock(), _mcp_registry=registry)
    await cmd_mcp(repl, "disconnect docs")
    restarted = MCPServerRegistry(workspace=home)
    restarted.register(ServerConfig(name="docs"))
    restarted.connect = AsyncMock(return_value=True)
    assert await restarted.connect_all() == {}
    restarted.connect.assert_not_called()
    repl._mcp_registry = restarted
    await cmd_mcp(repl, "connect docs")
    assert await restarted.connect_all() == {"docs": True}


async def test_connect_ollama_offers_models_directly(home, monkeypatch):
    from velune.cli import interactive
    from velune.cli.handlers import local_connect

    entry = SimpleNamespace(provider_id="ollama", model_id="tiny", metadata={})
    registry = SimpleNamespace(list_all=lambda: [entry])
    repl = SimpleNamespace(console=Mock(), container={"runtime.model_registry": registry})
    select = AsyncMock(return_value="model:0")
    activate = AsyncMock()
    monkeypatch.setattr(local_connect, "_refresh", AsyncMock())
    monkeypatch.setattr(interactive, "single_select", select)
    monkeypatch.setattr(model, "activate_model", activate)
    set_connected("ollama", False)
    await local_connect.connect_local(repl, "ollama")
    assert not disconnected("ollama")
    assert [o.id for o in select.await_args.args[1]] == ["model:0", "browse", "path", "locations"]
    activate.assert_awaited_once_with(repl, entry)


@pytest.mark.parametrize("remove_blob", [False, True])
async def test_sync_detects_new_and_deleted_manifest_without_daemon(home, monkeypatch, remove_blob):
    from velune.providers.ollama_locations import OllamaLocationRegistry

    root = home / "store"
    tag = root / "manifests/registry.ollama.ai/library/tiny/latest"
    tag.parent.mkdir(parents=True)
    blob = root / "blobs/sha256-xyz"
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF")
    monkeypatch.setattr(
        OllamaLocationRegistry, "active_stores", lambda self: [OllamaModelStore(root)]
    )
    registry = ModelCapabilityRegistry()
    registry._replace([])
    registry._registry_cache = None
    repl = SimpleNamespace(container={"runtime.model_registry": registry}, active_model=None)
    assert not await model.sync_local_models(repl)
    tag.write_text(
        json.dumps(
            {
                "layers": [
                    {
                        "mediaType": "application/vnd.ollama.image.model",
                        "digest": "sha256:xyz",
                        "size": 4,
                    }
                ]
            }
        )
    )
    assert await model.sync_local_models(repl)
    repl.active_model = registry.get("tiny:latest", "ollama")
    assert repl.active_model is not None
    model_prefs.save_active_model("ollama", "tiny:latest")
    assert not await model.sync_local_models(repl)
    (blob if remove_blob else tag).unlink()
    assert await model.sync_local_models(repl)
    assert registry.get("tiny:latest", "ollama") is None
    assert repl.active_model is None
    assert model_prefs.load_active_model() is None


async def test_stop_bypasses_queue_and_preserves_unrelated_work():
    control = InterruptController()
    repl = SimpleNamespace(_interrupts=control)
    queue = asyncio.Queue()
    screen = SimpleNamespace(
        _on_stop=lambda: VeluneREPL._stop_foreground(repl), _queue=queue, invalidate=Mock()
    )
    ready = asyncio.Event()
    finished = asyncio.Event()

    async def foreground():
        async with control.foreground():
            try:
                ready.set()
                await asyncio.Event().wait()
            finally:
                finished.set()

    active = asyncio.create_task(foreground())
    await ready.wait()
    FullscreenREPLUI.submit(screen, " /STOP ")
    with pytest.raises(asyncio.CancelledError):
        await active
    assert finished.is_set() and queue.empty() and not control.has_foreground
    assert control.consume_user_cancelled()
    assert not screen._on_stop()


async def test_config_only_displays_essential_fields():
    console = Console(record=True, width=120)
    config = SimpleNamespace(
        theme=SimpleNamespace(active="dusk"), model_dump=lambda: {"key": "secret-value"}
    )
    repl = SimpleNamespace(
        runtime=SimpleNamespace(config=config, config_path=None, workspace="project"),
        console=console,
        active_model=SimpleNamespace(provider_id="ollama", model_id="tiny:latest"),
    )
    await settings.cmd_config(repl, "")
    text = console.export_text()
    assert all(label in text for label in ("project", "ollama", "tiny:latest", "dusk"))
    assert "secret-value" not in text
