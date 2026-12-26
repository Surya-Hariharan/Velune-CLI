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
        if issue := engine_manager.installation_issue():
            self.last_error = issue
            return []
        if engine_manager.native_enabled():
            from velune.providers.native_engine import native_models

            return await native_models()
        from velune.providers.adapters.velune_engine import VeluneEngineProvider, descriptor

        if not engine_manager.is_running():
            return [descriptor(item) for item in engine_manager.saved_model_list()]
        provider = VeluneEngineProvider()
        try:
            return await provider.list_models()
        finally:
            await provider.shutdown()
