"""Select a local server using MoE metadata, resource policy and GPU placement.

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


def fast_ollama_route(model: ModelDescriptor, path: Path) -> str:
    """Prefer full GPU placement when unprotected. Run this short probe off the UI thread."""
    import httpx

    from velune.providers import engine_resources
    from velune.providers.endpoints import ollama_base_url

    if model.provider_id != "ollama" or engine_manager.strict_resources():
        return ""
    try:
        url = ollama_base_url().rstrip("/")
        if urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1") or not path.is_file():
            return ""
        # A configured resource profile takes precedence, even if fallback is allowed.
        if engine_resources.ResourcePolicy.read(engine_manager.engine_home()) is not None:
            return ""
        size = path.stat().st_size
        if size <= 0:
            return ""
        response = httpx.get(f"{url}/api/ps", timeout=0.5, trust_env=False, follow_redirects=False)
        response.raise_for_status()
        payload = response.json()
        running = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(running, list):
            return ""
        for entry in running:
            if not isinstance(entry, dict):
                return ""
            if entry.get("name") != model.model_id:
                continue
            total = entry.get("size")
            gpu = entry.get("size_vram")
            if type(total) is int and type(gpu) is int and total > 0 and gpu == total:
                return "Ollama already holds this model entirely on the GPU."
            # Measured partial placement wins over an optimistic file-size estimate.
            return ""
        if running:
            return ""
        # Cold start estimate for a single device. Leave room for KV, scratch and other apps.
        required = size + max(1 << 30, size // 4)
        for device in engine_resources.sample_gpus(require_busy=False).values():
            memory = device.memory
            if (
                0 < memory.free <= memory.total
                and memory.free - memory.total * 15 // 100 >= required
            ):
                return "Ollama is likely to fit the model on one GPU with spare memory."
    except (OSError, ValueError, httpx.HTTPError, ProviderConnectionError) as exc:
        _log.debug("No placement evidence for %s: %s", model.model_id, exc)
    return ""


async def engine_choice(model: ModelDescriptor, path: Path) -> EngineChoice:
    """Ask the engine whether it can run the mixture-of-experts *model* stored at *path*."""
    from velune.providers.engine_models import EngineModels

    if issue := engine_manager.installation_issue():
        return EngineChoice(reason=issue)
    if engine_manager.native_enabled():
        import asyncio

        from velune.providers.native_engine import catalog

        for found, blob in await asyncio.to_thread(catalog):
            if blob == path.resolve() and found.display_name == model.model_id:
                return EngineChoice(found)
        return EngineChoice(reason="Native chat requires a registered LFM2 MoE GGUF")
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
