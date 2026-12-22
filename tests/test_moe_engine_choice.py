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
