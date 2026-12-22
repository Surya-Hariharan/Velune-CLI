"""Cohere provider adapter — Cohere's OpenAI-compatible API."""

from __future__ import annotations

import httpx
from pydantic import SecretStr

from velune.core.types.inference import InferenceRequest
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._live_catalog import get_json, reconcile
from velune.providers.adapters.openai import OpenAIProvider

# Model listing and embeddings stay on the native API.
_NATIVE_URL = "https://api.cohere.com/v1"


def _cohere(model_id: str, name: str, window: int, level: CapabilityLevel) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        display_name=name,
        provider_id="cohere",
        context_length=window,
        capabilities={
            "coding": level,
            "reasoning": level,
            "planning": level,
            "summarization": CapabilityLevel.EXPERT,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.EXPERT,
            "long_context": CapabilityLevel.EXPERT,
        },
        is_local=False,
        tags=["cloud", "cohere"],
    )


COHERE_MODELS: list[ModelDescriptor] = [
    _cohere("command-a-03-2025", "Command A", 256000, CapabilityLevel.EXPERT),
    _cohere("command-a-plus-05-2026", "Command A+", 128000, CapabilityLevel.EXPERT),
    _cohere("command-r-plus-08-2024", "Command R+", 128000, CapabilityLevel.ADVANCED),
    _cohere("command-r-08-2024", "Command R", 128000, CapabilityLevel.ADVANCED),
]


class CohereProvider(OpenAIProvider):
    """Cohere provider — Command and embed models."""

    def __init__(
        self,
        api_key: str | SecretStr | None = None,
        base_url: str = "https://api.cohere.ai/compatibility/v1",
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=True,
            max_context_window=256000,
        )

    @property
    def provider_id(self) -> str:
        return "cohere"

    def _chat_payload(self, request: InferenceRequest) -> dict:
        payload = super()._chat_payload(request)
        if payload.get("top_p") == 1.0:  # the default; Cohere's own range stops below it
            del payload["top_p"]
        return payload

    async def list_models(self) -> list[ModelDescriptor]:
        await self.initialize()
        data = await get_json(
            f"{_NATIVE_URL}/models",
            {"Authorization": f"Bearer {self._api_key}"},
            params={"page_size": 1000, "endpoint": "chat"},
        )
        live = None
        if isinstance(data, dict):
            live = {
                m["name"]: m.get("context_length")
                for m in data.get("models", [])
                if isinstance(m, dict) and m.get("name") and not m.get("is_deprecated")
            }
        return reconcile(COHERE_MODELS, live, "cohere", fallback_window=lambda _mid: 32768)

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        await self.initialize()
        assert self.client is not None
        try:
            response = await self.client.post(
                f"{_NATIVE_URL}/embed",
                json={
                    "model": model_id or "embed-english-v3.0",
                    "texts": texts,
                    "input_type": "search_document",
                },
            )
            response.raise_for_status()
            return response.json()["embeddings"]
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "embedding")
            raise  # unreachable

    async def health_check(self) -> ProviderHealth:
        try:
            await self.initialize()
            assert self.client is not None
            resp = await self.client.get(f"{_NATIVE_URL}/models", params={"page_size": 1})
        except Exception:
            return ProviderHealth.UNAVAILABLE
        if resp.status_code == 200:
            return ProviderHealth.HEALTHY
        return ProviderHealth.UNAVAILABLE if resp.status_code == 401 else ProviderHealth.DEGRADED
