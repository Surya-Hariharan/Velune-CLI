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
        "parameterization": {
            "architecture": "dense" if name == "Plain" else "mixtureOfExperts",
            "totalParameters": 1,
        },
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
        self.local: list[dict] = []
        self.local_verdicts: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        self.calls.append(f"{request.method} {path}")
        if path == "/explore":
            return httpx.Response(
                200, json={"models": [_item("Big"), _item("Huge"), _item("Plain")]}
            )
        if path in ("/local-models", "/local-models/refresh"):
            return httpx.Response(200, json={"models": self.local})
        if path == "/model-assessments":
            entries = [
                _assessed("Big", FITS),
                _assessed("Huge", {"_tag": "DoesNotFit"}),
                _assessed("Plain", FITS),
                *self.local_verdicts,
            ]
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


async def test_only_mixture_of_experts_models_that_fit_are_offered(connect):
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


# ── Ollama's own files ──────────────────────────────────────────────────────


def _local(model_id: str, path) -> dict:
    files = [{"path": str(path), "sizeBytes": 1}]
    return {
        "modelId": model_id,
        "displayName": model_id,
        "files": files,
        "state": {"_tag": "Ready"},
    }


@pytest.fixture
def ollama_store(tmp_path, monkeypatch):
    """One MoE and one ordinary model in an Ollama folder; returns their files."""
    from tests.test_local_model_identification import write_gguf
    from velune.providers import ollama_locations

    root = tmp_path / "ollama"
    (root / "blobs").mkdir(parents=True)
    files = {}
    for name, experts in (("moe", 64), ("plain", 0)):
        kv = {"general.architecture": "x", "x.expert_count": experts}
        files[name] = write_gguf(root / "blobs" / f"sha256-{name}", kv)
        tag = root / "manifests" / "registry.ollama.ai" / "library" / name
        tag.mkdir(parents=True)
        layer = {
            "mediaType": "application/vnd.ollama.image.model",
            "digest": f"sha256:{name}",
            "size": 1,
        }
        (tag / "latest").write_text(json.dumps({"layers": [layer]}), encoding="utf-8")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(ollama_locations, "DEFAULT_LOCATIONS_PATH", tmp_path / "locations.json")
    monkeypatch.setattr(ollama_locations, "_default_roots", lambda: [])
    monkeypatch.setenv("OLLAMA_MODELS", str(root))
    return files


def _ollama_model(name: str):
    from velune.core.types.model import ModelDescriptor

    return ModelDescriptor(
        model_id=f"{name}:latest",
        provider_id="ollama",
        display_name=name,
        context_length=8192,
        capabilities={},
        is_local=True,
    )


def test_only_the_file_decides_what_is_a_mixture_of_experts(ollama_store):
    from velune.providers.engine_select import moe_file

    assert moe_file(_ollama_model("moe")) == ollama_store["moe"]
    assert moe_file(_ollama_model("plain")) is None
    cloud = _ollama_model("moe").model_copy(update={"provider_id": "openai"})
    assert moe_file(cloud) is None


def test_a_remote_ollama_never_uses_this_computers_files(ollama_store, monkeypatch):
    from velune.providers.engine_select import moe_file

    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.20:11434")
    assert moe_file(_ollama_model("moe")) is None


async def test_the_engine_runs_ollamas_file_in_place(connect, ollama_store):
    engine, fake = connect({"_tag": "Completed"})
    fake.local = [_local("local:abc", ollama_store["moe"])]
    fake.local_verdicts = [{**_assessed("x", FITS), "subject": {"modelId": "local:abc"}}]
    async with engine:
        model, reason = await engine.model_for_file(ollama_store["moe"])
        assert await engine.moe_ids() >= {"local:abc", "hf:org/Big"}
    assert reason == ""
    assert (model.provider_id, model.model_id) == ("velune-engine", "local:abc")
    assert model.context_length == 131_072
    root = str(ollama_store["moe"].parent.parent)
    assert fake.config["roots"] == [{"kind": "Ollama", "path": root, "enabled": True}]
    assert not any("downloads" in call for call in fake.calls)


async def test_a_model_the_engine_cannot_run_says_why(connect, ollama_store):
    engine, fake = connect({"_tag": "Completed"})
    fake.local = [_local("local:abc", ollama_store["moe"])]
    fake.local_verdicts = [
        {**_assessed("x", {"_tag": "Unsupported"}), "subject": {"modelId": "local:abc"}}
    ]
    async with engine:
        model, reason = await engine.model_for_file(ollama_store["moe"])
        assert model is None and "does not support" in reason
        fake.local = []
        model, reason = await engine.model_for_file(ollama_store["moe"])
        assert model is None and "cannot read" in reason


async def test_selected_model_survives_restart_without_a_full_scan(
    connect, ollama_store, monkeypatch
):
    from velune.providers import engine_models
    from velune.providers.discovery.velune_engine import VeluneEngineDiscovery
    from velune.providers.engine_select import engine_choice

    async def ready():
        return engine_manager.EngineConnection("http://127.0.0.1:1", "test")

    engine, fake = connect({"_tag": "Completed"})
    fake.local = [_local("local:abc", ollama_store["moe"])]
    fake.local_verdicts = [{**_assessed("x", FITS), "subject": {"modelId": "local:abc"}}]
    monkeypatch.setattr(engine_manager, "installation_issue", lambda: None)
    monkeypatch.setattr(engine_manager, "ensure_running", ready)
    monkeypatch.setattr(engine_models, "EngineModels", lambda _connection: engine)
    engine_manager.save_model_list([{"id": "other", "context_length": 4096}])
    choice = await engine_choice(_ollama_model("moe"), ollama_store["moe"])
    assert choice.model.model_id == "local:abc"
    discovered = await VeluneEngineDiscovery().discover()
    assert [m.model_id for m in discovered] == ["other", "local:abc"]
    assert not engine_manager.is_running()


async def test_without_the_engine_ollama_keeps_the_model(ollama_store, tmp_path, monkeypatch):
    from velune.providers.engine_select import engine_choice

    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path / "none"))
    choice = await engine_choice(_ollama_model("moe"), ollama_store["moe"])
    assert choice.model is None and "not installed" in choice.reason


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ({"_tag": "Assessing"}, "timed out"),
        ({"_tag": "Dropped"}, "no serving profile"),
        (
            _assessed("x", {"_tag": "Unsupported", "detail": "unknown tokenizer"})["state"],
            "unknown tokenizer",
        ),
        (
            _assessed(
                "x", {"_tag": "DoesNotFit", "limitingResource": "VRAM", "deficitBytes": 4096}
            )["state"],
            "VRAM (short by 4,096 bytes)",
        ),
    ],
)
async def test_engine_explains_local_rejection(connect, ollama_store, monkeypatch, state, message):
    monkeypatch.setattr("velune.providers.engine_models._ASSESS_TIMEOUT_S", 0)
    engine, fake = connect({"_tag": "Completed"})
    fake.local = [_local("local:abc", ollama_store["moe"])]
    fake.local_verdicts = [{"subject": {"modelId": "local:abc"}, "state": state}]
    async with engine:
        model, reason = await engine.model_for_file(ollama_store["moe"])
    assert model is None and message in reason


def test_starting_the_engine_keeps_added_models_and_other_folders(
    tmp_path, ollama_store, monkeypatch
):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path / "engine"))
    (tmp_path / "engine").mkdir()
    mine = {"kind": "Folder", "path": "D:/models", "enabled": True}
    old = {"kind": "Ollama", "path": "E:/gone", "enabled": True}
    engine_manager.write_json(
        engine_manager.models_config_path(), {"roots": [mine, old], "added": [{"path": "a"}]}
    )
    engine_manager._write_models_config()
    saved = json.loads(engine_manager.models_config_path().read_text(encoding="utf-8"))
    root = str(ollama_store["moe"].parent.parent)
    assert saved["roots"] == [mine, {"kind": "Ollama", "path": root, "enabled": True}]
    assert saved["added"] == [{"path": "a"}]
