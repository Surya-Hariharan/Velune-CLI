"""Fireworks.AI model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class FireworksDiscovery(AdapterDiscovery):
    """The Fireworks.AI models the configured key can use."""

    provider_id = "fireworks"
    adapter_name = "FireworksProvider"
