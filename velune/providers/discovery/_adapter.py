"""Discovery for providers whose adapter already knows how to list its models."""

from __future__ import annotations

import importlib

from velune.core.types.model import ModelDescriptor
from velune.providers.adapters._live_catalog import as_fallback, last_listing_failure
from velune.providers.keystore import get_key


class AdapterDiscovery:
    """The models the configured key can use, as the adapter reports them."""

    provider_id: str
    adapter_name: str

    def __init__(self) -> None:
        #: Why the last listing failed (None = it succeeded, or nothing was asked).
        self.last_error: str | None = None

    async def discover(self) -> list[ModelDescriptor]:
        self.last_error = None
        if not get_key(self.provider_id):
            return []
        module = importlib.import_module(f"velune.providers.adapters.{self.provider_id}")
        adapter = getattr(module, self.adapter_name)()
        try:
            models = await adapter.list_models()
        finally:
            await adapter.shutdown()
        failure = last_listing_failure()
        if failure is None:
            return models
        self.last_error = failure.describe()
        return as_fallback(models, failure)
