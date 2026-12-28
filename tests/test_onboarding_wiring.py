"""Regression tests for the onboarding package's public surface.

The `velune/cli/onboarding/__init__.py` re-exports below are exactly the
names `commands/setup.py` and `app.py` import — a
missing/renamed export here previously shipped as a silent `ImportError` on
every interactive first run because nothing exercised these import paths.
"""

from __future__ import annotations

import inspect

import pytest
from typer.testing import CliRunner

from velune.cli.app import create_app

runner = CliRunner()


@pytest.fixture
def app():
    return create_app(register="__all__")


def test_onboarding_public_names_importable():
    from velune.cli.onboarding import (
        _STAGE_NAMES,
        load_stage_progress,
        onboarding_state,
        run_onboarding,
    )

    assert isinstance(_STAGE_NAMES, tuple)
    assert len(_STAGE_NAMES) == 8
    assert callable(load_stage_progress)
    assert callable(onboarding_state)
    assert callable(run_onboarding)


def test_run_onboarding_signature():
    from velune.cli.onboarding import run_onboarding

    sig = inspect.signature(run_onboarding)
    params = list(sig.parameters)
    assert params[0] == "runtime"
    assert sig.parameters["start_stage"].default == 0


def test_run_onboarding_is_sync_wrapper_around_async_stages_run():
    from velune.cli.onboarding import run_onboarding, stages

    assert not inspect.iscoroutinefunction(run_onboarding)
    assert inspect.iscoroutinefunction(stages.run)


@pytest.mark.parametrize(
    ("provider", "configured", "state"),
    [
        ("ollama", [], "returning"),  # its server is stopped: still set up
        ("velune-engine", [], "returning"),
        ("groq", [], "fresh"),  # the key is gone
        ("groq", ["groq"], "returning"),
        (None, ["groq"], "partial"),
    ],
)
def test_a_saved_local_model_counts_as_set_up(monkeypatch, provider, configured, state):
    from velune.cli import model_prefs
    from velune.cli.onboarding import logic
    from velune.providers import keystore

    model = model_prefs.ModelPref(provider, "m") if provider else None
    monkeypatch.setattr(logic, "_read_progress_file", dict)
    monkeypatch.setattr(model_prefs, "load_active_model", lambda: model)
    monkeypatch.setattr(keystore, "list_configured_providers", lambda: configured)
    assert logic.onboarding_state() == state


def test_setup_continues_then_reopens_at_the_providers(monkeypatch):
    from velune.cli.commands import setup

    done = ["welcome", "detect_environment", "configure_providers"]
    monkeypatch.setattr(setup, "load_stage_progress", lambda: done)
    assert setup._start_stage(restart=False, stage=0) == 3
    assert setup._start_stage(restart=True, stage=0) == 0
    assert setup._start_stage(restart=False, stage=6) == 5
    monkeypatch.setattr(setup, "load_stage_progress", lambda: list(setup._STAGE_NAMES))
    assert setup._start_stage(restart=False, stage=0) == 2


def test_setup_command_rejects_non_interactive(app):
    # CliRunner's isolated stdin/stdout are never real TTYs, so the guard
    # added for spec item 4 (never hang on piped input) should fire.
    result = runner.invoke(app, ["setup"])
    assert result.exit_code != 0
    assert "interactive terminal" in result.output


def test_home_returns_in_another_folder_without_repeating_cancelled_setup(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from velune.cli import onboarding
    from velune.cli.app import _onboard
    from velune.cli.onboarding import logic

    monkeypatch.setattr(logic, "_PROGRESS_FILE", tmp_path / "progress.json")
    monkeypatch.setattr(onboarding, "onboarding_state", lambda: "fresh")
    wizard = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(onboarding, "run_onboarding", wizard)
    first = SimpleNamespace(show_home=False)
    with pytest.raises(KeyboardInterrupt):
        _onboard(first, tmp_path / "a")
    second = SimpleNamespace(show_home=False)
    _onboard(second, tmp_path / "b")
    wizard.assert_called_once_with(first)
    assert first.show_home and second.show_home
