"""Mistral AI provider adapter."""

from __future__ import annotations

from collections.abc import AsyncIterator

from pydantic import SecretStr

from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._health import models_health
from velune.providers.adapters.openai import OpenAIProvider

MISTRAL_MODELS: list[ModelDescriptor] = [
    ModelDescriptor(
        model_id="mistral-large-latest",
        display_name="Mistral Large",
        provider_id="mistral",
        context_length=128000,
        capabilities={
            "coding": CapabilityLevel.EXPERT,
            "reasoning": CapabilityLevel.EXPERT,
            "planning": CapabilityLevel.ADVANCED,
            "summarization": CapabilityLevel.EXPERT,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.EXPERT,
            "long_context": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        cost_per_1k_tokens=0.002,
    ),
    ModelDescriptor(
        model_id="mistral-small-latest",
        display_name="Mistral Small",
        provider_id="mistral",
        context_length=32000,
        capabilities={
            "coding": CapabilityLevel.ADVANCED,
            "reasoning": CapabilityLevel.ADVANCED,
            "planning": CapabilityLevel.INTERMEDIATE,
            "summarization": CapabilityLevel.ADVANCED,
            "instruction_following": CapabilityLevel.ADVANCED,
            "tool_use": CapabilityLevel.INTERMEDIATE,
            "long_context": CapabilityLevel.INTERMEDIATE,
        },
        is_local=False,
        cost_per_1k_tokens=0.0002,
    ),
    ModelDescriptor(
        model_id="codestral-latest",
        display_name="Codestral",
        provider_id="mistral",
        context_length=32000,
        capabilities={
            "coding": CapabilityLevel.EXPERT,
            "reasoning": CapabilityLevel.ADVANCED,
            "planning": CapabilityLevel.INTERMEDIATE,
            "summarization": CapabilityLevel.INTERMEDIATE,
            "instruction_following": CapabilityLevel.ADVANCED,
            "tool_use": CapabilityLevel.INTERMEDIATE,
            "long_context": CapabilityLevel.INTERMEDIATE,
        },
        is_local=False,
        cost_per_1k_tokens=0.0003,
        tags=["code"],
    ),
]


class MistralProvider(OpenAIProvider):
    """Mistral AI provider — La Plateforme REST API (OpenAI-compatible wire format)."""

    def __init__(
        self, api_key: str | SecretStr | None = None, base_url: str = "https://api.mistral.ai/v1"
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=True,
            max_context_window=128000,
        )

    @property
    def provider_id(self) -> str:
        return "mistral"

    @staticmethod
    def _any_tool(request: InferenceRequest) -> InferenceRequest:
        """Mistral calls a forced tool call "any"."""
        if request.tool_choice != "required":
            return request
        return request.model_copy(update={"tool_choice": "any"})

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        return await super().infer(self._any_tool(request))

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        async for chunk in super().stream(self._any_tool(request)):
            yield chunk

    async def list_models(self) -> list[ModelDescriptor]:
        await self.initialize()
        return list(MISTRAL_MODELS)

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        return await super().embed(texts, model_id or "mistral-embed")

    async def health_check(self) -> ProviderHealth:
        return await models_health(self, rejected=ProviderHealth.UNAVAILABLE)
