"""Provider for the Velune engine, the local server Velune starts itself."""

from __future__ import annotations

import httpx

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.tls import ssl_context
from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers import engine_manager
from velune.providers.adapters.lmstudio import LMStudioProvider
from velune.providers.engine_resources import EnergyWindow

PROVIDER_ID = "velune-engine"


class VeluneEngineProvider(LMStudioProvider):
    """Chat with mixture-of-experts models spread over GPU memory, RAM and disk.

    The engine serves the same chat format as LM Studio, with tool calls checked against their
    schema as they are written. It loads a model on that model's first request.
    """

    LABEL = "Velune engine"
    #: The first request reads many GB from disk and prepares the GPU before any token.
    FIRST_CHUNK_TIMEOUT_S = 900.0

    def __init__(self) -> None:
        super().__init__(base_url="")
        self._connection: engine_manager.EngineConnection | None = None
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=262_144,
        )

    @property
    def provider_id(self) -> str:
        return PROVIDER_ID

    def _energy_window(self) -> EnergyWindow | None:
        return engine_manager.energy_window()

    async def initialize(self) -> None:
        """Start the engine if needed and point the client at it."""
        connection = await engine_manager.ensure_running()
        if self.client is not None and connection == self._connection:
            return
        await self.shutdown()  # the engine restarted: new port and token
        self._connection = connection
        self.client = httpx.AsyncClient(
            verify=ssl_context(),
            base_url=f"{connection.origin}/v1",
            headers=connection.headers,
            timeout=httpx.Timeout(30.0, read=self.FIRST_CHUNK_TIMEOUT_S),
            trust_env=False,  # a system proxy must never see loopback traffic or the token
        )

    async def authenticate(self) -> None:
        """The engine is local; its token is made when it starts."""

    async def reconnect(self) -> None:
        await self.shutdown()
        await self.initialize()

    async def list_models(self) -> list[ModelDescriptor]:
        """Mixture-of-experts models on this computer that fit it, with the context of each."""
        from velune.providers.engine_models import EngineModels

        await self.initialize()
        assert self.client is not None and self._connection is not None
        async with EngineModels(self._connection) as engine:
            moe = await engine.moe_ids()
        try:
            response = await self.client.get("/models")
            response.raise_for_status()
            items = response.json().get("data", [])
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderConnectionError(f"Velune engine connection error: {exc}") from exc
        items = [item for item in items if item["id"] in moe]
        engine_manager.save_model_list(items)
        return [descriptor(item) for item in items]

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        raise InferenceError("The Velune engine does not create embeddings.")

    async def health_check(self) -> ProviderHealth:
        """Report on the engine without starting it."""
        if not engine_manager.is_running():
            return ProviderHealth.UNAVAILABLE
        return await super().health_check()


def descriptor(item: dict) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=item["id"],
        display_name=item.get("name") or item["id"],
        provider_id=PROVIDER_ID,
        context_length=item["context_length"],
        capabilities=ModelCapabilityProfile(
            coding=CapabilityLevel.INTERMEDIATE,
            reasoning=CapabilityLevel.INTERMEDIATE,
            planning=CapabilityLevel.INTERMEDIATE,
            summarization=CapabilityLevel.INTERMEDIATE,
            instruction_following=CapabilityLevel.INTERMEDIATE,
            tool_use=CapabilityLevel.INTERMEDIATE,
        ),
        is_local=True,
        tags=["local"],
    )


def create_provider():
    if engine_manager.native_enabled():
        from velune.providers.native_engine import NativeEngineProvider

        return NativeEngineProvider()
    return VeluneEngineProvider()
