"""Together.AI model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class TogetherDiscovery(AdapterDiscovery):
    """The Together.AI models the configured key can use."""

    provider_id = "together"
    adapter_name = "TogetherProvider"
