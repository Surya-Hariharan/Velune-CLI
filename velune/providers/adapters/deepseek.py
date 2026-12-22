"""DeepSeek provider adapter — OpenAI-compatible API."""

from __future__ import annotations

from pydantic import SecretStr

from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._health import models_health
from velune.providers.adapters.openai import OpenAIProvider


def _deepseek(model_id: str, name: str, level: CapabilityLevel) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        display_name=name,
        provider_id="deepseek",
        context_length=1_000_000,
        capabilities={
            "coding": CapabilityLevel.EXPERT,
            "reasoning": level,
            "planning": level,
            "summarization": CapabilityLevel.ADVANCED,
            "instruction_following": CapabilityLevel.ADVANCED,
            "tool_use": CapabilityLevel.ADVANCED,
            "long_context": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        tags=["cloud", "deepseek"],
    )


DEEPSEEK_MODELS: list[ModelDescriptor] = [
    _deepseek("deepseek-v4-pro", "DeepSeek V4 Pro", CapabilityLevel.EXPERT),
    _deepseek("deepseek-flash", "DeepSeek Flash", CapabilityLevel.ADVANCED),
]


class DeepSeekProvider(OpenAIProvider):
    """DeepSeek provider — uses an OpenAI-compatible REST API."""

    # With tools, DeepSeek rejects a follow-up that drops the reasoning.
    REPLAY_FIELD = "reasoning_content"

    def __init__(
        self, api_key: str | SecretStr | None = None, base_url: str = "https://api.deepseek.com/v1"
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=1000000,
        )

    @property
    def provider_id(self) -> str:
        return "deepseek"

    async def list_models(self) -> list[ModelDescriptor]:
        await self.initialize()
        return await self._reconciled(DEEPSEEK_MODELS)

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        raise NotImplementedError("DeepSeek provider does not support embeddings.")

    async def health_check(self) -> ProviderHealth:
        return await models_health(self, rejected=ProviderHealth.UNAVAILABLE)
