"""NVIDIA NIM model discovery (hosted API at ``integrate.api.nvidia.com``).

Every model is registered under ``provider_id="nvidia"`` — the id the key is
stored, validated and routed under. Models used to be tagged ``nvidia_nim``,
which no registry factory, catalog entry or keystore record knew: they showed
up in ``/model`` but were filtered out of the switcher, palette and council,
and failed with ``ProviderNotFoundError`` when activated, even with a valid key.

A self-hosted NIM container is an OpenAI-compatible server and is found by
:mod:`velune.providers.discovery.openai_compat` (it scans the same ports this
module used to); scanning it here as well only produced duplicates under an
id with no adapter.
"""

from __future__ import annotations

import logging

import httpx

from velune.core.tls import ssl_context
from velune.core.types.model import ModelDescriptor
from velune.providers.adapters.nvidia import nim_chat_entries, nim_descriptor

logger = logging.getLogger("velune.providers.discovery.nvidia_nim")


class NVIDIANIMDiscovery:
    """Discovers the chat models served by NVIDIA's hosted NIM API."""

    provider_id = "nvidia"

    def __init__(self) -> None:
        #: Why the last :meth:`discover` could not list models (None = it could).
        self.last_error: str | None = None

    async def discover(self) -> list[ModelDescriptor]:
        from velune.providers.endpoints import provider_base_url
        from velune.providers.keystore import get_key

        self.last_error = None
        key = get_key("nvidia")
        if not key:
            return []
        base = provider_base_url("nvidia")
        try:
            async with httpx.AsyncClient(verify=ssl_context(), timeout=10.0) as client:
                r = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
            if r.status_code != 200:
                self.last_error = f"HTTP {r.status_code}"
                return []
            entries = nim_chat_entries(r.json())
        except httpx.TimeoutException:
            self.last_error = "connection timed out"
            return []
        except (httpx.HTTPError, ValueError) as e:
            self.last_error = f"could not connect ({type(e).__name__})"
            logger.debug("NVIDIA NIM discovery failed: %s", e)
            return []

        return [nim_descriptor(item) for item in entries]
