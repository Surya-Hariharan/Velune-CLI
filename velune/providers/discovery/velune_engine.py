"""Models the Velune engine can serve."""

from __future__ import annotations

from velune.core.types.model import ModelDescriptor
from velune.providers import engine_manager


class VeluneEngineDiscovery:
    """Lists the engine's models. Looking for models never starts the engine.

    Velune starts it when one of them is used, so the last known list stays usable.
    """

    provider_id = "velune-engine"

    def __init__(self) -> None:
        self.last_error: str | None = None

    async def discover(self) -> list[ModelDescriptor]:
        self.last_error = None
        if not engine_manager.is_installed():
            self.last_error = "The Velune engine is not installed"
            return []
        from velune.providers.adapters.velune_engine import VeluneEngineProvider, descriptor

        if not engine_manager.is_running():
            return [descriptor(item) for item in engine_manager.saved_model_list()]
        provider = VeluneEngineProvider()
        try:
            return await provider.list_models()
        finally:
            await provider.shutdown()
