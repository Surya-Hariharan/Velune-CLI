"""Choosing an Ollama mixture-of-experts model runs it on the engine; others stay in Ollama."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from velune.cli.handlers.model import activate_model
from velune.core.types.model import ModelDescriptor
from velune.models.identity import shown_name
from velune.providers import engine_manager, engine_select
from velune.providers.engine_select import EngineChoice


def _model(provider: str, model_id: str) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        provider_id=provider,
        display_name=model_id,
        context_length=8192,
        capabilities={},
        is_local=True,
    )


@pytest.fixture
def repl(monkeypatch, tmp_path):
    monkeypatch.setenv(engine_manager.ENGINE_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(engine_manager, "is_installed", lambda: True)
    saved: list[tuple[str, str]] = []
    unloaded: list[str] = []

    async def unload(model_id: str) -> None:
        unloaded.append(model_id)

    services = {
        "runtime.provider_registry": SimpleNamespace(
            get=lambda _pid: SimpleNamespace(_inner=SimpleNamespace(unload=unload))
        ),
        "runtime.model_registry": SimpleNamespace(register=lambda _m: None),
        "runtime.workspace": tmp_path,
        "runtime.config_path": None,
    }
    monkeypatch.setattr(
        "velune.cli.model_prefs.save_active_model", lambda p, m, **_k: saved.append((p, m))
    )
    monkeypatch.setattr("velune.cli.model_prefs.add_recent", lambda _m: None)
    monkeypatch.setattr(
        "velune.providers.default_provider.set_default_provider", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        engine_select, "moe_file", lambda m: tmp_path if "moe" in m.model_id else None
    )
    return SimpleNamespace(
        console=Console(record=True, width=200, quiet=True),
        container=SimpleNamespace(get=services.__getitem__, get_optional=services.get),
        runtime=SimpleNamespace(config=SimpleNamespace(providers=SimpleNamespace(moe_engine=True))),
        active_model=None,
        saved=saved,
        unloaded=unloaded,
    )


def _choose(monkeypatch, choice: EngineChoice) -> list[str]:
    asked: list[str] = []

    async def engine_choice(model, _path):
        asked.append(model.model_id)
        return choice

    monkeypatch.setattr(engine_select, "engine_choice", engine_choice)
    return asked


async def test_an_engine_model_is_shown_by_name_but_saved_by_id(repl, monkeypatch):
    engine_model = _model("velune-engine", "local:lfm2moe-q4_k_m:d009")
    engine_model.display_name = "lfm2.5:8b"
    repl.console = Console(record=True, width=200, file=io.StringIO())
    _choose(monkeypatch, EngineChoice(engine_model))
    await activate_model(repl, _model("ollama", "moe"))
    shown = repl.console.export_text()
    assert "Active model: lfm2.5:8b" in shown
    assert "local:lfm2moe" not in shown
    assert repl.saved == [("velune-engine", "local:lfm2moe-q4_k_m:d009")]


def test_only_engine_models_are_renamed():
    cloud = _model("groq", "llama-3.3-70b-versatile")
    cloud.display_name = "Llama 3.3 70B"
    assert shown_name(cloud) == "llama-3.3-70b-versatile"


async def test_a_moe_model_moves_to_the_engine_and_frees_ollama(repl, monkeypatch):
    repl.active_model = _model("ollama", "plain")
    _choose(monkeypatch, EngineChoice(_model("velune-engine", "local:abc")))
    await activate_model(repl, _model("ollama", "moe"))
    assert repl.active_model.provider_id == "velune-engine"
    assert repl.saved == [("velune-engine", "local:abc")]
    assert repl.unloaded == ["plain"]


async def test_ollama_keeps_it_when_the_engine_cannot(repl, monkeypatch):
    monkeypatch.setattr(engine_manager, "is_installed", lambda: False)
    repl.active_model = _model("ollama", "plain")
    _choose(monkeypatch, EngineChoice(reason="the Velune engine is not installed"))
    await activate_model(repl, _model("ollama", "moe"))
    assert repl.saved == [("ollama", "moe")]
    assert not repl.unloaded


async def test_release_precedes_assessment_even_if_model_does_not_fit(repl, monkeypatch):
    repl.active_model = _model("ollama", "plain")
    observed = []

    async def check(_model, _path):
        observed.extend(repl.unloaded)
        return EngineChoice(reason="insufficient memory")

    monkeypatch.setattr(engine_select, "engine_choice", check)
    await activate_model(repl, _model("ollama", "moe"))
    assert observed == repl.unloaded == ["plain"]
    assert repl.saved == [("ollama", "moe")]


async def test_a_failing_check_never_blocks_the_switch(repl, monkeypatch):
    async def broken(_model, _path):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine_select, "engine_choice", broken)
    await activate_model(repl, _model("ollama", "moe"))
    assert repl.saved == [("ollama", "moe")]


@pytest.mark.parametrize("content", ["{}", "{broken"])
async def test_protected_selection_keeps_previous_model(repl, monkeypatch, tmp_path, content):
    (tmp_path / "resources.json").write_text(content)
    previous = repl.active_model = _model("ollama", "plain")
    _choose(monkeypatch, EngineChoice(reason="insufficient memory"))
    await activate_model(repl, _model("ollama", "moe"))
    assert repl.active_model is previous
    assert not repl.saved


def test_noninteractive_protected_selection_refuses_fallback(repl, monkeypatch, tmp_path):
    import typer

    from velune.cli.commands.models import _pick_server

    (tmp_path / "resources.json").write_text("{}")
    _choose(monkeypatch, EngineChoice(reason="insufficient memory"))
    with pytest.raises(typer.BadParameter, match="Strict limits"):
        _pick_server(repl, _model("ollama", "moe"))


async def test_ordinary_models_and_the_off_switch_never_ask_the_engine(repl, monkeypatch):
    asked = _choose(monkeypatch, EngineChoice(_model("velune-engine", "x")))
    await activate_model(repl, _model("ollama", "plain"))
    repl.runtime.config.providers.moe_engine = False
    await activate_model(repl, _model("ollama", "moe"))
    assert asked == []
    assert repl.saved == [("ollama", "plain"), ("ollama", "moe")]


async def test_the_engine_stops_when_another_model_is_chosen(repl, monkeypatch):
    stopped: list[bool] = []
    monkeypatch.setattr(engine_manager, "is_running", lambda: True)
    monkeypatch.setattr(engine_manager, "stop", lambda: stopped.append(True))
    _choose(monkeypatch, EngineChoice(_model("velune-engine", "local:abc")))
    await activate_model(repl, _model("ollama", "moe"))
    assert stopped == []
    await activate_model(repl, _model("ollama", "plain"))
    assert stopped == [True]


@pytest.fixture
def placement(repl, tmp_path, monkeypatch):
    from velune.providers import engine_resources as resources

    blob = tmp_path / "weights"
    blob.write_bytes(b"gguf")
    monkeypatch.setattr(engine_select, "moe_file", lambda model: blob)
    monkeypatch.setattr(
        "velune.providers.endpoints.ollama_base_url", lambda: "http://127.0.0.1:11434"
    )
    models = []

    def probe(url, **kwargs):
        assert url == "http://127.0.0.1:11434/api/ps"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"models": models})

    monkeypatch.setattr("httpx.get", probe)
    devices = {}
    monkeypatch.setattr(resources, "sample_gpus", lambda **kw: devices)
    return models, devices, blob


async def test_fully_resident_ollama_model_is_not_unloaded(repl, placement, monkeypatch):
    models, _, _ = placement
    models.append({"name": "moe", "size": 8192, "size_vram": 8192})
    asked = _choose(monkeypatch, EngineChoice(reason="unexpected"))
    repl.active_model = _model("ollama", "moe")
    await activate_model(repl, repl.active_model)
    assert repl.saved == [("ollama", "moe")]
    assert not asked and not repl.unloaded


def test_cold_fit_and_partial_placement(repl, placement, monkeypatch):
    from velune.cli.commands.models import _pick_server
    from velune.providers.engine_resources import Device, Memory

    models, devices, blob = placement
    model = _model("ollama", "moe")
    asked = _choose(monkeypatch, EngineChoice(_model("velune-engine", "local:abc")))
    devices["a"] = Device(Memory(8 << 30, 7 << 30), None)
    assert _pick_server(repl, model)[0] is model
    assert not asked
    models.append({"name": "moe", "size": 8192, "size_vram": 4096})
    assert _pick_server(repl, model)[0].provider_id == "velune-engine"
    assert asked == ["moe"]
    models.clear()
    devices["a"] = devices["b"] = Device(Memory(8 << 30, 2 << 30), None)
    assert not engine_select.fast_ollama_route(model, blob)


@pytest.mark.parametrize("policy", ["{}", "{broken", '{"strict":false}'])
def test_custom_profile_wins_over_placement(repl, placement, tmp_path, policy):
    models, _, blob = placement
    models.append({"name": "moe", "size": 8192, "size_vram": 8192})
    (tmp_path / "resources.json").write_text(policy)
    assert not engine_select.fast_ollama_route(_model("ollama", "moe"), blob)


def test_no_placement_probe_for_a_remote_server(repl, placement, monkeypatch):
    monkeypatch.setattr("velune.providers.endpoints.ollama_base_url", lambda: "https://example.com")
    assert not engine_select.fast_ollama_route(_model("ollama", "moe"), placement[2])


def test_headless_selection_respects_disconnects(repl, placement, monkeypatch):
    import typer

    from velune.cli.commands.models import _pick_server

    asked = _choose(monkeypatch, EngineChoice(reason="unexpected"))
    model = _model("ollama", "moe")
    monkeypatch.setattr("velune.providers.connections.disconnected", lambda p: p == "velune-engine")
    assert _pick_server(repl, model)[0] is model
    monkeypatch.setattr("velune.providers.connections.disconnected", lambda p: p == "ollama")
    with pytest.raises(typer.BadParameter):
        _pick_server(repl, model)
    assert not asked
