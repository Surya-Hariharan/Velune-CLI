"""Which server runs an Ollama model: the Velune engine for mixture-of-experts models, else Ollama.

The engine reads the files Ollama already downloaded, so nothing is copied. Ordinary models stay in
Ollama: the engine's gain is keeping rarely used experts out of GPU memory, and they have none.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.types.model import ModelDescriptor
from velune.providers import engine_manager

_log = logging.getLogger("velune.providers.engine_select")


@dataclass(frozen=True, slots=True)
class EngineChoice:
    """The engine's version of an Ollama model, or why Ollama runs it instead."""

    model: ModelDescriptor | None = None
    reason: str = ""


def is_moe_file(path: Path | str) -> bool:
    """True if the model file itself says it is a mixture of experts."""
    try:
        stat = os.stat(path)
    except OSError:
        return False
    return _read_moe(str(path), stat.st_size, stat.st_mtime_ns)


@lru_cache(maxsize=256)
def _read_moe(path: str, _size: int, _mtime: int) -> bool:
    from velune.providers.local_import import read_gguf_metadata

    try:
        return "expert_count" in read_gguf_metadata(Path(path))
    except (OSError, ValueError) as exc:
        _log.debug("No expert count in %s: %s", path, exc)
        return False


def ollama_model_file(model: ModelDescriptor) -> Path | None:
    """The file of an Ollama model on this computer, or None (not found, or a remote server)."""
    from velune.providers.endpoints import ollama_base_url
    from velune.providers.ollama_locations import OllamaLocationRegistry

    if urlsplit(ollama_base_url()).hostname not in ("localhost", "127.0.0.1", "::1"):
        return None
    root = (model.metadata or {}).get("root")
    stores = OllamaLocationRegistry().active_stores()
    stores.sort(key=lambda store: str(store.root) != str(root))
    for store in stores:
        for stored in store.list_models():
            if stored.name == model.model_id and stored.model_path and stored.model_path.is_file():
                return stored.model_path
    return None


def moe_file(model: ModelDescriptor) -> Path | None:
    """The file of *model* if it is an Ollama mixture-of-experts model on this computer."""
    if model.provider_id != "ollama":
        return None
    path = ollama_model_file(model)
    return path if path is not None and is_moe_file(path) else None


async def engine_choice(model: ModelDescriptor, path: Path) -> EngineChoice:
    """Ask the engine whether it can run the mixture-of-experts *model* stored at *path*."""
    from velune.providers.engine_models import EngineModels

    if issue := engine_manager.installation_issue():
        return EngineChoice(reason=issue)
    try:
        async with EngineModels(await engine_manager.ensure_running()) as engine:
            found, reason = await engine.model_for_file(path)
    except (InferenceError, ProviderConnectionError) as exc:
        return EngineChoice(reason=str(exc).rstrip("."))
    if found is None:
        return EngineChoice(reason=reason)
    found.display_name = model.model_id
    # A direct selection can precede the first full /v1/models scan. Make the saved
    # default discoverable next launch without starting a server just to list it.
    try:
        items = engine_manager.saved_model_list()
        entry = {
            "id": found.model_id,
            "name": found.display_name,
            "context_length": found.context_length,
        }
        engine_manager.save_model_list(
            [item for item in items if item["id"] != found.model_id] + [entry]
        )
    except OSError as exc:
        _log.warning("Could not remember the selected engine model: %s", exc)
    return EngineChoice(found)
