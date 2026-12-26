"""``/connect velune-engine``: pick a mixture-of-experts model and download it.

Models Ollama already has need no download: choosing one with ``/model`` runs it here.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from velune.cli import design
from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.providers import engine_manager

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.providers.engine_models import EngineModel

_PROVIDER = "velune-engine"
_GB = 1e9


async def connect_engine(repl: VeluneREPL) -> None:
    from velune.cli.handlers.model import activate_model
    from velune.cli.interactive import BACK, CANCEL, Option, run_with_status, single_select
    from velune.providers.engine_models import EngineModels

    if issue := engine_manager.installation_issue():
        from rich.markup import escape

        repl.console.print(
            f"[{design.WARN}]{escape(issue)}.[/{design.WARN}] "
            f"[{design.MUTED}]{engine_manager.HOW_TO_GET}[/{design.MUTED}]"
        )
        return
    if engine_manager.native_enabled():
        from velune.providers.native_engine import native_models

        local = await native_models()
        if not local:
            repl.console.print(
                "No local LFM2 MoE model found. Set VELUNE_NATIVE_MODEL to an absolute GGUF path."
            )
            return
        picked = await single_select(
            "Choose a local model",
            [
                Option(m.model_id, m.display_name, f"{m.context_length} tokens, laptop profile")
                for m in local
            ],
            filterable=True,
            palette=True,
            frame_title="Velune Engine",
        )
        if picked in (BACK, CANCEL):
            return
        selected = next(m for m in local if m.model_id == picked)
        registry = repl._require("runtime.model_registry", "model registry")
        if registry is not None:
            registry.register(selected)
            await activate_model(repl, selected)
        return
    try:
        connection = await run_with_status(
            engine_manager.ensure_running(),
            pending="Starting the Velune engine…",
            ok="Engine ready",
            fail="The engine did not start",
        )
        async with EngineModels(connection) as engine:
            models = await run_with_status(
                engine.fitting(),
                pending="Checking which models fit this computer…",
                ok=lambda found: f"{len(found)} mixture-of-experts models fit this computer",
                fail="No catalog model fits this computer",
            )
            if not models:
                return
            models.sort(key=lambda model: not model.installed)
            picked = await single_select(
                "Choose a model",
                [Option(model.model_id, model.name, _summary(model)) for model in models],
                subtitle="Speeds are estimates for this computer",
                filterable=True,
                palette=True,
                frame_title="Velune Engine",
            )
            if picked in (BACK, CANCEL):
                return
            model = next(item for item in models if item.model_id == picked)
            if not model.installed and not await _download(repl, engine, model):
                return
    except (InferenceError, ProviderConnectionError) as exc:
        repl.console.print(f"[{design.DANGER}]{exc}[/{design.DANGER}]")
        return

    registry = repl._require("runtime.model_registry", "model registry")
    if registry is None:
        return
    await registry.refresh_provider(_PROVIDER)
    found = [
        item
        for item in registry.list_all()
        if item.provider_id == _PROVIDER and item.model_id == picked
    ]
    if found:
        await activate_model(repl, found[0])
    else:
        repl.console.print(
            f"[{design.WARN}]{model.name} is downloaded, but the engine does not list it yet. "
            f"Run /connect {_PROVIDER} again in a moment.[/{design.WARN}]"
        )


def _summary(model: EngineModel) -> str:
    parts = [f"{model.download_bytes / _GB:.1f} GB"]
    if model.tokens_per_second:
        parts.append(f"about {model.tokens_per_second:.0f} tokens/s")
    parts.append(f"{model.context_length // 1024}K context")
    if model.streamed:
        parts.append("uses RAM and disk too")
    return ("downloaded · " if model.installed else "") + " · ".join(parts)


async def _download(repl: VeluneREPL, engine, model: EngineModel) -> bool:
    from velune.cli.interactive import confirm, run_with_status

    size = model.download_bytes / _GB
    free = shutil.disk_usage(engine_manager.engine_home()).free / _GB
    if free < size * 1.05:
        repl.console.print(
            f"[{design.DANGER}]{model.name} needs {size:.1f} GB and only {free:.1f} GB is free."
            f"[/{design.DANGER}]"
        )
        return False
    question = f"Download {model.name} ({size:.1f} GB) from Hugging Face?"
    if await confirm(question, hint=f"Saved in {engine_manager.engine_home()}") is not True:
        return False

    done = 0.0

    def progress(completed: int, total: int) -> None:
        nonlocal done
        done = completed / total

    async def run() -> bool:
        await engine.download(model, progress)
        return True

    return await run_with_status(
        run(),
        pending=lambda: f"Downloading {model.name}: {done:.0%} of {size:.1f} GB",
        ok=f"{model.name} downloaded",
        fail="Download failed",
    )
