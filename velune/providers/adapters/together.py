"""Together.AI provider adapter — OpenAI-compatible REST API."""

from __future__ import annotations

from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities
from velune.providers.adapters.openai import OpenAIProvider
from velune.providers.keystore import get_key

TOGETHER_MODELS: list[ModelDescriptor] = [
    ModelDescriptor(
        model_id="moonshotai/Kimi-K3.1-Pro",
        display_name="Kimi K3.1 Pro",
        provider_id="together",
        context_length=32768,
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
        tags=["cloud", "together"],
    ),
    ModelDescriptor(
        model_id="zai-org/GLM-5.3-Flash",
        display_name="GLM 5.3 Flash",
        provider_id="together",
        context_length=32768,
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
        tags=["cloud", "together"],
    ),
    ModelDescriptor(
        model_id="deepseek-ai/DeepSeek-V4.1-Flash",
        display_name="DeepSeek V4.1 Flash",
        provider_id="together",
        context_length=32768,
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
        tags=["cloud", "together"],
    ),
    ModelDescriptor(
        model_id="Qwen/Qwen3.5-9B",
        display_name="Qwen 3.5 9B",
        provider_id="together",
        context_length=32768,
        capabilities={
            "coding": CapabilityLevel.INTERMEDIATE,
            "reasoning": CapabilityLevel.INTERMEDIATE,
            "planning": CapabilityLevel.INTERMEDIATE,
            "summarization": CapabilityLevel.ADVANCED,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.ADVANCED,
            "long_context": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        tags=["cloud", "together"],
    ),
]


class TogetherProvider(OpenAIProvider):
    """Together.AI — 50+ open models via OpenAI-compatible inference."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://api.together.xyz/v1",
    ) -> None:
        self._api_key = api_key or get_key("together")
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
        return "together"

    async def list_models(self) -> list[ModelDescriptor]:
        return await self._reconciled(TOGETHER_MODELS)
