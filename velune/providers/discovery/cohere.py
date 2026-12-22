"""Cohere model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class CohereDiscovery(AdapterDiscovery):
    """The Cohere models the configured key can use."""

    provider_id = "cohere"
    adapter_name = "CohereProvider"
