"""Hugging Face provider adapter — the Inference Providers router."""

from __future__ import annotations

import httpx
from pydantic import SecretStr

from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._health import models_health
from velune.providers.adapters._live_catalog import default_descriptor, get_json
from velune.providers.adapters.openai import OpenAIProvider

_ROUTER_URL = "https://router.huggingface.co"


def router_descriptor(item: dict) -> ModelDescriptor:
    """One ``/v1/models`` entry. The router picks the serving provider, so the
    context window is the smallest among those that can take the request."""
    served = [p for p in item.get("providers") or [] if isinstance(p, dict)]
    with_tools = [p for p in served if p.get("supports_tools")]
    windows = [p["context_length"] for p in with_tools or served if p.get("context_length")]
    window = min(windows) if windows else 8192
    descriptor = default_descriptor(item["id"], "huggingface", window)
    if with_tools:
        descriptor.capabilities.tool_use = CapabilityLevel.ADVANCED
    return descriptor


class HuggingFaceProvider(OpenAIProvider):
    """Hugging Face provider for Inference Providers (OpenAI-compatible)."""

    def __init__(
        self,
        api_key: str | SecretStr | None = None,
        base_url: str = "https://router.huggingface.co/v1",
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
        return "huggingface"

    async def list_models(self) -> list[ModelDescriptor]:
        await self.initialize()
        data = await get_json(
            f"{self._base_url}/models", {"Authorization": f"Bearer {self._api_key}"}
        )
        if not isinstance(data, dict):
            return []
        return [
            router_descriptor(m)
            for m in data.get("data", [])
            if isinstance(m, dict) and m.get("id")
        ]

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        """Batch embeddings generation using HF feature-extraction pipeline."""
        await self.initialize()
        assert self.client is not None
        try:
            response = await self.client.post(
                f"{_ROUTER_URL}/hf-inference/models/{model_id}/pipeline/feature-extraction",
                json={"inputs": texts},
            )
            response.raise_for_status()
            embeddings = response.json()
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "embedding")
            raise  # unreachable
        # Embeddings could be 1D or 2D/3D depending on token poolings. Ensure we return 2D floats.
        if isinstance(embeddings, list) and len(embeddings) > 0:
            if isinstance(embeddings[0], list):
                # Check if it has token-level embeddings or pooled
                if isinstance(embeddings[0][0], list):
                    # Simple average pooling for token embeddings
                    pooled = []
                    for seq in embeddings:
                        avg = [sum(col) / len(seq) for col in zip(*seq, strict=False)]
                        pooled.append(avg)
                    return pooled
                return embeddings
            # Single sequence 1D returned, wrap in list
            return [embeddings]
        raise ValueError("Invalid embedding response structure from HF Inference API")

    async def health_check(self) -> ProviderHealth:
        return await models_health(self, rejected=ProviderHealth.UNAVAILABLE)
