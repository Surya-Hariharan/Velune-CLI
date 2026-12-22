"""DeepSeek model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class DeepSeekDiscovery(AdapterDiscovery):
    """The DeepSeek models the configured key can use."""

    provider_id = "deepseek"
    adapter_name = "DeepSeekProvider"
