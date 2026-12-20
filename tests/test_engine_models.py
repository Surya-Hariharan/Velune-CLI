"""Choosing and downloading models for the engine."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from velune.core.errors.provider import InferenceError
from velune.providers import engine_manager
from velune.providers.engine_models import EngineModels


def _item(name: str) -> dict:
    return {
        "id": f"hf:org/{name}",
        "displayName": name,
        "variantLabel": "Q2",
        "quant": {
            "repository": f"org/{name}",
            "path": f"{name}.gguf",
            "revision": "abc",
            "name": "Q2",
            "downloadBytes": 10_000_000_000,
        },
    }


def _assessed(name: str, profile: dict) -> dict:
    return {
        "subject": {"modelId": f"hf:org/{name}"},
        "state": {"_tag": "Assessed", "profiles": [profile]},
    }


FITS = {
    "_tag": "Fits",
    "served": {"contextLength": 131_072},
    "residency": {
        "_tag": "Streamed",
        "performance": {
            "_tag": "Estimated",
            "samples": [{"contextTokens": 4096, "estimatedTokensPerSecond": 21.5}],
        },
    },
}


class FakeEngine:
    def __init__(self, states: list[dict]) -> None:
        self.states = states
        self.config: dict = {"roots": [], "added": [], "hidden": [], "drafters": []}
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        self.calls.append(f"{request.method} {path}")
        if path == "/explore":
            return httpx.Response(200, json={"models": [_item("Big"), _item("Huge")]})
        if path == "/local-models":
            return httpx.Response(200, json={"models": []})
        if path == "/model-assessments":
            entries = [_assessed("Big", FITS), _assessed("Huge", {"_tag": "DoesNotFit"})]
            return httpx.Response(200, json={"models": {"_tag": "Available", "entries": entries}})
        if path == "/local-models/configuration":
            if request.method == "PUT":
                self.config = json.loads(request.content)
            return httpx.Response(200, json=self.config)
        if path == "/downloads" and request.method == "POST":
            return httpx.Response(200, json={"download": {"id": "d1"}})
        if path == "/downloads":
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return httpx.Response(200, json={"downloads": [{"id": "d1", "state": state}]})
        if path == "/downloads/d1/cancel":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"error": {"message": "no such route"}})


@pytest.fixture
def connect(tmp_path, monkeypatch):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    monkeypatch.setattr("velune.providers.engine_models._POLL_S", 0.01)

    def make(*states: dict) -> tuple[EngineModels, FakeEngine]:
        fake = FakeEngine(list(states))
        models = EngineModels(engine_manager.EngineConnection("http://127.0.0.1:1", "t"))
        models._client = httpx.AsyncClient(
            base_url="http://127.0.0.1:1/api/v1", transport=httpx.MockTransport(fake)
        )
        return models, fake

    return make


def _downloading(done: int) -> dict:
    return {"_tag": "Downloading", "completedBytes": done, "totalBytes": 100}


async def test_only_models_that_fit_are_offered(connect):
    engine, _ = connect({"_tag": "Completed"})
    async with engine:
        (model,) = await engine.fitting()
    assert (model.name, model.context_length, model.tokens_per_second) == ("Big Q2", 131_072, 21.5)
    assert model.streamed and not model.installed


async def test_download_reports_progress_and_is_remembered(connect):
    engine, fake = connect(_downloading(10), _downloading(60), {"_tag": "Completed"})
    seen = []
    async with engine:
        (model,) = await engine.fitting()
        await engine.download(model, lambda done, total: seen.append((done, total)))
    assert seen == [(10, 100), (60, 100)]
    saved = json.loads(engine_manager.models_config_path().read_text(encoding="utf-8"))
    assert saved == fake.config
    assert saved["added"] == [{"repository": "org/Big", "path": "Big.gguf", "revision": "abc"}]
    assert f"--local-models-config={engine_manager.models_config_path()}" in (
        engine_manager._command(engine_manager.engine_home())
    )


async def test_failed_download_says_why(connect):
    failure = {"_tag": "Failed", "failure": {"_tag": "InsufficientDiskSpace"}}
    engine, _ = connect(failure)
    async with engine:
        (model,) = await engine.fitting()
        with pytest.raises(InferenceError, match="not enough disk space"):
            await engine.download(model)


async def test_cancelling_stops_the_download(connect):
    engine, fake = connect(_downloading(10))
    async with engine:
        (model,) = await engine.fitting()
        task = asyncio.create_task(engine.download(model))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.calls[-1] == "POST /downloads/d1/cancel"
