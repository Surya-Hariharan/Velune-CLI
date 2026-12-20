"""The engine must stay private to Velune and never outlive it."""

from __future__ import annotations

import json
import sys

import httpx
import psutil
import pytest

from velune.core.errors.provider import ProviderConnectionError
from velune.providers import engine_manager
from velune.providers.adapters.velune_engine import VeluneEngineProvider
from velune.providers.discovery.velune_engine import VeluneEngineDiscovery
from velune.providers.retrying import RetryingProvider

# Stands in for the engine: same ready line, token check and shutdown command.
FAKE_ENGINE = """
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        allowed = self.headers.get("Authorization") == "Bearer " + os.environ["VELUNE_ENGINE_TOKEN"]
        moe = {"architecture": "mixtureOfExperts"}
        models = {
            "/v1/models": {"data": [
                {"id": "hf:a/b", "name": "B", "context_length": 65536},
                {"id": "hf:a/dense", "name": "Dense", "context_length": 65536},
            ]},
            "/api/v1/explore": {"models": [{"id": "hf:a/b", "parameterization": moe}]},
            "/api/v1/local-models": {"models": []},
        }
        body = models.get(self.path, {}) if allowed else {}
        data = json.dumps(body).encode()
        self.send_response(200 if allowed else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *args):
        pass

server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
with open(sys.argv[1], "w") as handle:
    json.dump(dict(os.environ), handle)
print("starting up")
print("VELUNE_ENGINE_READY " + json.dumps({"origin": ORIGIN % server.server_port}), flush=True)
sys.stdin.readline()
"""


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """Install the stand-in engine; returns a function that sets the address it reports."""
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(engine_manager, "is_installed", lambda: True)
    script = tmp_path / "fake_engine.py"

    def install(origin: str = "http://127.0.0.1:%d") -> None:
        script.write_text(FAKE_ENGINE.replace("ORIGIN", repr(origin)), encoding="utf-8")

    install()
    monkeypatch.setattr(
        engine_manager,
        "_command",
        lambda home: [sys.executable, str(script), str(home / "env.json")],
    )
    yield install
    engine_manager.stop()


async def test_engine_needs_its_token_and_stops_on_request(engine):
    connection = await engine_manager.ensure_running()
    assert connection.origin.startswith("http://127.0.0.1:")
    assert await engine_manager.ensure_running() is connection
    assert httpx.get(connection.origin, trust_env=False).status_code == 401
    assert (
        httpx.get(connection.origin, headers=connection.headers, trust_env=False).status_code == 200
    )

    pid = engine_manager._running.process.pid
    assert engine_manager.stop() is True
    assert not psutil.pid_exists(pid)
    assert engine_manager.stop() is False


async def test_engine_never_sees_api_keys_or_trace_settings(engine, tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "NGC_API_KEY", "HF_TOKEN", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        monkeypatch.setenv(name, "private")
    await engine_manager.ensure_running()
    seen = json.loads((tmp_path / "env.json").read_text())
    assert "private" not in seen.values()


async def test_engine_on_another_address_is_refused(engine):
    engine("http://0.0.0.0:%d")
    with pytest.raises(ProviderConnectionError):
        await engine_manager.ensure_running()
    assert not engine_manager.is_running()


async def test_missing_engine_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    with pytest.raises(ProviderConnectionError, match="not installed"):
        await engine_manager.ensure_running()


async def test_models_use_the_context_the_engine_serves(engine):
    provider = VeluneEngineProvider()
    models = await provider.list_models()
    assert [(m.model_id, m.context_length, m.is_local) for m in models] == [("hf:a/b", 65536, True)]

    engine_manager.stop()  # a restarted engine has a new port and token
    assert len(await provider.list_models()) == 1
    await provider.shutdown()


async def test_discovery_uses_the_last_list_without_starting_the_engine(engine):
    discovery = VeluneEngineDiscovery()
    assert await discovery.discover() == []

    provider = VeluneEngineProvider()
    await provider.list_models()
    await provider.shutdown()
    engine_manager.stop()
    assert [m.model_id for m in await discovery.discover()] == ["hf:a/b"]
    assert discovery.last_error is None
    assert not engine_manager.is_running()


def test_a_large_model_gets_time_to_load():
    assert RetryingProvider(VeluneEngineProvider())._first_chunk_timeout_s == 900.0
