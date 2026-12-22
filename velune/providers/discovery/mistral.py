"""Mistral model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class MistralDiscovery(AdapterDiscovery):
    """The Mistral models the configured key can use."""

    provider_id = "mistral"
    adapter_name = "MistralProvider"
