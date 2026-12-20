"""Health check shared by the adapters whose server lists its models at ``/models``."""

from __future__ import annotations

from typing import Any

from velune.core.types.provider import ProviderHealth


async def models_health(
    provider: Any, *, rejected: ProviderHealth = ProviderHealth.DEGRADED
) -> ProviderHealth:
    """Ask for the model list. ``rejected`` is what a refused key (HTTP 401) counts as."""
    try:
        await provider.initialize()
        assert provider.client is not None
        resp = await provider.client.get("/models")
    except Exception:
        return ProviderHealth.UNAVAILABLE
    if resp.status_code == 200:
        return ProviderHealth.HEALTHY
    return rejected if resp.status_code == 401 else ProviderHealth.DEGRADED
