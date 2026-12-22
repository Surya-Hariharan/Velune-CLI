"""What makes one model entry different from another.

For most providers that is the provider and the model id. A generic OpenAI-compatible server is
different: ``openai-compat`` stands for any number of servers, and two of them can serve a model
with the same id. Those are different models to the user (another machine, another build), so the
address is part of their identity: it is kept when models are merged, cached, saved and selected,
and it decides where a request is sent.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from velune.providers.catalog import canonical_provider_id
from velune.providers.endpoints import normalize_endpoint

#: Providers that are a kind of server rather than one server.
MULTI_SERVER_PROVIDERS = frozenset({"openai-compat"})

ModelKey = tuple[str, str, str]


def identity_endpoint(provider_id: str, endpoint: Any) -> str:
    """*endpoint* in comparable form if it identifies models of *provider_id*, else ``""``."""
    if canonical_provider_id(provider_id) not in MULTI_SERVER_PROVIDERS:
        return ""
    if not isinstance(endpoint, str) or not endpoint.startswith(("http://", "https://")):
        return ""
    return normalize_endpoint(endpoint)


def model_endpoint(model: Any) -> str:
    """The server a model (descriptor, saved preference or registration) belongs to, or ``""``."""
    metadata = getattr(model, "metadata", None)
    candidates = (
        getattr(model, "endpoint", None),
        getattr(model, "location", None),
        metadata.get("base_url") if isinstance(metadata, dict) else None,
    )
    for candidate in candidates:
        if found := identity_endpoint(str(model.provider_id), candidate):
            return found
    return ""


def model_key(model: Any) -> ModelKey:
    return canonical_provider_id(model.provider_id), model.model_id, model_endpoint(model)


def model_ref(model: Any) -> str:
    """The name that selects exactly this model: ``provider/model`` or ``provider/model@server``."""
    provider_id, model_id, endpoint = model_key(model)
    return f"{provider_id}/{model_id}@{endpoint}" if endpoint else f"{provider_id}/{model_id}"


def shown_name(model: Any) -> str:
    """The name to show the user. The Velune engine's ids are made up from file names."""
    if model.provider_id == "velune-engine":
        return getattr(model, "display_name", "") or model.model_id
    return model.model_id


def same_model(a: Any, b: Any) -> bool:
    """True when *a* and *b* name the same model. A missing address matches any server."""
    if a is None or b is None:
        return False
    key_a, key_b = model_key(a), model_key(b)
    return key_a[:2] == key_b[:2] and (key_a[2] == key_b[2] or not (key_a[2] and key_b[2]))


def short_ref(model: Any, models: Iterable[Any]) -> str:
    """The shortest name that still selects *model* among *models*: its bare id when unique."""
    others = [m for m in models if model_key(m) != model_key(model)]
    if not any(m.model_id == model.model_id for m in others):
        return model.model_id
    return model_ref(model)


@dataclass(slots=True)
class Selection:
    """The outcome of looking a typed name up: one model, or the ones it could mean."""

    model: Any = None
    candidates: list[Any] = field(default_factory=list)

    @property
    def ambiguous(self) -> bool:
        return self.model is None and len(self.candidates) > 1

    @property
    def refs(self) -> list[str]:
        return [model_ref(m) for m in self.candidates]


def matching(models: Iterable[Any], name: str) -> list[Any]:
    """Every model *name* could mean.

    A full name (``provider/model``, ``provider/model@server``) wins over a bare id, so an id that
    itself contains a slash (OpenRouter's ``openai/gpt-4o``) never hides the provider's own model.
    """
    models = list(models)
    name = name.strip()
    base, at, server = name.rpartition("@")
    if at and server.startswith(("http://", "https://")):
        server = normalize_endpoint(server)
        on_server = [m for m in models if model_endpoint(m) == server]
        return matching(on_server, base)
    provider_id, slash, model_id = name.partition("/")
    if slash:
        wanted = canonical_provider_id(provider_id)
        full = [m for m in models if model_key(m)[:2] == (wanted, model_id)]
        if full:
            return full
    return [m for m in models if m.model_id == name]
