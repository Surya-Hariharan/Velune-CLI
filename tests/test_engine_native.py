"""Opt-in check of a real Ollama GGUF and installed engine, without generation."""

import os

import pytest

from velune.core.types.model import ModelDescriptor
from velune.providers import engine_manager
from velune.providers.engine_models import EngineModels
from velune.providers.engine_select import engine_choice, moe_file


@pytest.mark.skipif(
    not os.getenv("VELUNE_TEST_MOE_MODEL"), reason="requires an installed engine and local MoE"
)
async def test_native_moe_assessment():
    name = os.environ["VELUNE_TEST_MOE_MODEL"]
    model = ModelDescriptor(
        model_id=name,
        provider_id="ollama",
        display_name=name,
        context_length=4096,
        capabilities={},
        is_local=True,
    )
    assert engine_manager.installation_issue() is None
    path = moe_file(model)
    assert path is not None, f"No local MoE GGUF found for {name}"
    assert not engine_manager.is_running()
    try:
        choice = await engine_choice(model, path)
        assert choice.model is not None, choice.reason
        assert choice.model.provider_id == "velune-engine"
        async with EngineModels(await engine_manager.ensure_running()) as client:
            snapshot = await client._call("GET", "/model-assessments")
        profiles = [
            profile
            for entry in snapshot["models"]["entries"]
            if entry["subject"]["modelId"] == choice.model.model_id
            for profile in entry["state"].get("profiles", [])
            if profile["_tag"] == "Fits"
        ]
        assert profiles
        for profile in profiles:
            print(name, profile["residency"]["_tag"], profile["served"]["contextLength"])
    finally:
        engine_manager.stop()
    assert not engine_manager.is_running()
