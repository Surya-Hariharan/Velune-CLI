"""Hugging Face model discovery."""

from __future__ import annotations

from velune.providers.discovery._adapter import AdapterDiscovery


class HuggingFaceDiscovery(AdapterDiscovery):
    """The Hugging Face models the configured key can use."""

    provider_id = "huggingface"
    adapter_name = "HuggingFaceProvider"
