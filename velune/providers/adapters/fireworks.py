"""Fireworks.AI provider adapter — OpenAI-compatible REST API."""

from __future__ import annotations

from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities
from velune.providers.adapters.openai import OpenAIProvider
from velune.providers.keystore import get_key

FIREWORKS_MODELS: list[ModelDescriptor] = [
    ModelDescriptor(
        model_id="accounts/fireworks/models/kimi-k2-instruct-0905",
        display_name="Kimi K2 Instruct",
        provider_id="fireworks",
        context_length=131072,
        capabilities={
            "coding": CapabilityLevel.EXPERT,
            "reasoning": CapabilityLevel.EXPERT,
            "planning": CapabilityLevel.EXPERT,
            "summarization": CapabilityLevel.ADVANCED,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.ADVANCED,
            "long_context": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        tags=["cloud", "fireworks"],
    ),
    ModelDescriptor(
        model_id="accounts/fireworks/models/llama-v3p3-70b-instruct",
        display_name="Llama 3.3 70B Instruct",
        provider_id="fireworks",
        context_length=131072,
        capabilities={
            "coding": CapabilityLevel.ADVANCED,
            "reasoning": CapabilityLevel.ADVANCED,
            "planning": CapabilityLevel.ADVANCED,
            "summarization": CapabilityLevel.ADVANCED,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.ADVANCED,
            "long_context": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        cost_per_1k_tokens=0.0009,
        tags=["cloud", "fireworks"],
    ),
]


class FireworksProvider(OpenAIProvider):
    """Fireworks.AI — fast, cheap open-model inference."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://api.fireworks.ai/inference/v1",
    ) -> None:
        self._api_key = api_key or get_key("fireworks")
        if hasattr(self._api_key, "get_secret_value"):
            self._api_key = self._api_key.get_secret_value()
        self._base_url = base_url
        self.client = None
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=131072,
        )

    @property
    def provider_id(self) -> str:
        return "fireworks"

    async def list_models(self) -> list[ModelDescriptor]:
        return await self._reconciled(FIREWORKS_MODELS)
