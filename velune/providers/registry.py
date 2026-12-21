"""Provider registry."""

from __future__ import annotations

import importlib
import ipaddress
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from velune.core.errors import ProviderNotFoundError
from velune.kernel.config import ProvidersConfig
from velune.providers.base import ModelProvider
from velune.providers.connections import disconnected

logger = logging.getLogger("velune.providers.registry")


def _host_is_loopback(host: str) -> bool:
    """True if *host* is localhost or a loopback IP literal."""
    if not host:
        return False
    h = host.strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def base_url_is_safe(url: str) -> bool:
    """Egress policy: only ``https`` endpoints, or ``http`` to a loopback host.

    Provider clients attach the user's API key to every request, so a plaintext
    ``http://`` endpoint pointed at a non-loopback host would leak the key on
    the wire. Such URLs are rejected regardless of workspace trust.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme == "https":
        return True
    if parsed.scheme == "http":
        return _host_is_loopback(parsed.hostname or "")
    return False


def provider_for(registry: Any, model: Any) -> ModelProvider | None:
    """The adapter that reaches *model*, on the server it was found on."""
    for_model = getattr(registry, "for_model", None)
    return registry.get(model.provider_id) if for_model is None else for_model(model)


class ProviderRegistry:
    """Registry for model providers."""

    def __init__(self, config: ProvidersConfig | None = None, *, trusted: bool = True):
        self._providers: dict[str, ModelProvider] = {}
        # Adapters for OpenAI-compatible servers other than the configured one, by address.
        self._endpoint_providers: dict[str, ModelProvider] = {}
        self._factories: dict[str, Callable[[], ModelProvider]] = {}
        # Key revision each cached adapter was built at. Adapters bake their API
        # key in at construction, so a cached one goes stale the moment the key
        # changes; see ``get`` and ``keystore.key_revision``.
        self._provider_key_revisions: dict[str, int] = {}
        # When False the workspace is untrusted: project-supplied ``base_url``
        # overrides are ignored so a cloned repo cannot redirect authenticated
        # provider traffic. Built-in defaults are always used in that case.
        self._trusted = trusted

        self._config = config
        if (
            config is not None
            and not isinstance(config, ProvidersConfig)
            and hasattr(config, "providers")
        ):
            self._config = config.providers

        self._register_default_providers()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolve_base_url(
        self, configured: str | None, default: str, *, provider_id: str, keyless: bool = False
    ) -> str:
        """Resolve a provider base URL under trust + egress policy.

        Project-supplied overrides are honored only in a trusted workspace, and
        every resulting URL must satisfy :func:`base_url_is_safe` — except that a
        *keyless* provider (Ollama) may use plain ``http`` to a LAN host: the
        https rule exists to keep API keys off the wire, and there is none.
        """
        override = (configured or "").strip()
        candidate = override or default

        if override and override != default and not self._trusted:
            logger.warning(
                "Ignoring project base_url override for '%s' in untrusted workspace; "
                "run 'velune trust' to enable it.",
                provider_id,
            )
            candidate = default

        safe = base_url_is_safe(candidate) or (
            keyless and urlparse(candidate).scheme in ("http", "https")
        )
        if not safe:
            logger.warning(
                "Rejected unsafe base_url %r for '%s' (must be https, or http to "
                "loopback); falling back to the built-in default.",
                candidate,
                provider_id,
            )
            candidate = default

        return candidate

    def _provider_factory(
        self, module_path: str, class_name: str, **kwargs
    ) -> Callable[[], ModelProvider]:
        """Return a lazy factory that imports the adapter on first call."""

        def factory() -> ModelProvider:
            module = importlib.import_module(module_path)
            provider_class = getattr(module, class_name)
            return provider_class(**kwargs)

        return factory

    @staticmethod
    def _ollama_factory() -> Callable[[], ModelProvider]:
        def factory() -> ModelProvider:
            from velune.providers.adapters.ollama import OllamaProvider
            from velune.providers.endpoints import ollama_base_url

            return OllamaProvider(base_url=ollama_base_url())

        return factory

    def _keyed_factory(
        self,
        module_path: str,
        class_name: str,
        provider_key: str,
        **kwargs,
    ) -> Callable[[], ModelProvider]:
        """Like _provider_factory but resolves the API key via keystore on each instantiation."""

        def factory() -> ModelProvider:
            from velune.providers.keystore import get_key

            module = importlib.import_module(module_path)
            provider_class = getattr(module, class_name)
            return provider_class(api_key=get_key(provider_key), **kwargs)

        return factory

    # ------------------------------------------------------------------
    # Provider registration
    # ------------------------------------------------------------------

    def _register_default_providers(self) -> None:
        cfg = self._config

        # ── Local / self-hosted ────────────────────────────────────────
        from velune.providers import endpoints

        # The config default is "http://localhost:11434", indistinguishable from
        # "not set", so only a differing value counts as an override. It is
        # published to the shared resolver; the adapter reads the resolver at
        # build time so OLLAMA_HOST applies to chat too, not only discovery.
        endpoints.configure_ollama_url(
            self._resolve_base_url(
                cfg.ollama.base_url if cfg and cfg.ollama else None,
                endpoints.DEFAULT_OLLAMA_URL,
                provider_id="ollama",
                keyless=True,
            )
        )
        self.register_factory("ollama", self._ollama_factory())

        lmstudio_url = self._resolve_base_url(
            cfg.lmstudio.base_url if cfg and cfg.lmstudio else None,
            endpoints.DEFAULT_BASE_URLS["lmstudio"],
            provider_id="lmstudio",
            # No key is ever sent to LM Studio, so plain http to a LAN host (the
            # server on another machine) is allowed, as for Ollama.
            keyless=True,
        )
        endpoints.configure_base_url("lmstudio", lmstudio_url)
        self.register_factory(
            "lmstudio",
            self._provider_factory(
                "velune.providers.adapters.lmstudio", "LMStudioProvider", base_url=lmstudio_url
            ),
        )

        openai_compat_url = self._resolve_base_url(
            cfg.openai_compat.base_url if cfg and cfg.openai_compat else None,
            "http://localhost:8000/v1",
            provider_id="openai-compat",
        )
        self._openai_compat_url = openai_compat_url
        self.register_factory(
            "openai-compat",
            self._provider_factory(
                "velune.providers.adapters.openai_compat",
                "OpenAICompatProvider",
                base_url=openai_compat_url,
            ),
        )

        self.register_factory(
            "llamacpp",
            self._provider_factory("velune.providers.adapters.llamacpp", "LlamaCppProvider"),
        )

        # No base_url: Velune starts this server itself, on a port chosen at that moment.
        self.register_factory(
            "velune-engine",
            self._provider_factory(
                "velune.providers.adapters.velune_engine", "VeluneEngineProvider"
            ),
        )

        # ── Cloud — key resolved via keystore at instantiation time ───
        openai_url = self._resolve_base_url(
            cfg.openai.base_url if cfg and cfg.openai else None,
            "https://api.openai.com/v1",
            provider_id="openai",
        )
        # Published so key validation and model discovery use the same endpoint
        # as inference (a gateway key is rejected by the vendor's own /models).
        endpoints.configure_base_url("openai", openai_url)
        openai_url = endpoints.provider_base_url("openai")
        self.register_factory(
            "openai",
            self._keyed_factory(
                "velune.providers.adapters.openai", "OpenAIProvider", "openai", base_url=openai_url
            ),
        )

        anthropic_url = self._resolve_base_url(
            cfg.anthropic.base_url if cfg and cfg.anthropic else None,
            "https://api.anthropic.com",
            provider_id="anthropic",
        )
        endpoints.configure_base_url("anthropic", anthropic_url)
        anthropic_url = endpoints.provider_base_url("anthropic")
        self.register_factory(
            "anthropic",
            self._keyed_factory(
                "velune.providers.adapters.anthropic",
                "AnthropicProvider",
                "anthropic",
                base_url=anthropic_url,
            ),
        )

        hf_url = self._resolve_base_url(
            cfg.huggingface.base_url if cfg and cfg.huggingface else None,
            "https://api-inference.huggingface.co",
            provider_id="huggingface",
        )
        self.register_factory(
            "huggingface",
            self._keyed_factory(
                "velune.providers.adapters.huggingface",
                "HuggingFaceProvider",
                "huggingface",
                base_url=hf_url,
            ),
        )

        self.register_factory(
            "xai",
            self._keyed_factory("velune.providers.adapters.xai", "XAIProvider", "xai"),
        )

        self.register_factory(
            "google",
            self._keyed_factory("velune.providers.adapters.google", "GoogleProvider", "google"),
        )

        self.register_factory(
            "groq",
            self._keyed_factory("velune.providers.adapters.groq", "GroqProvider", "groq"),
        )

        self.register_factory(
            "openrouter",
            self._keyed_factory(
                "velune.providers.adapters.openrouter", "OpenRouterProvider", "openrouter"
            ),
        )

        self.register_factory(
            "together",
            self._keyed_factory(
                "velune.providers.adapters.together", "TogetherProvider", "together"
            ),
        )

        self.register_factory(
            "fireworks",
            self._keyed_factory(
                "velune.providers.adapters.fireworks", "FireworksProvider", "fireworks"
            ),
        )

        self.register_factory(
            "deepseek",
            self._keyed_factory(
                "velune.providers.adapters.deepseek", "DeepSeekProvider", "deepseek"
            ),
        )

        self.register_factory(
            "mistral",
            self._keyed_factory("velune.providers.adapters.mistral", "MistralProvider", "mistral"),
        )

        self.register_factory(
            "cohere",
            self._keyed_factory("velune.providers.adapters.cohere", "CohereProvider", "cohere"),
        )

        self.register_factory(
            "nvidia",
            self._keyed_factory("velune.providers.adapters.nvidia", "NVIDIAProvider", "nvidia"),
        )

        self.register_factory(
            "meta",
            self._keyed_factory("velune.providers.adapters.meta", "MetaProvider", "meta"),
        )

        self._assert_matches_catalog()

    def _assert_matches_catalog(self) -> None:
        """Guard against the registry's factory list and ``catalog.py`` drifting apart.

        These two lists used to be independent (registry.py hardcoded its own
        provider ids; catalog.py hardcoded a second, slightly different set —
        e.g. ``llamacpp``/``openai-compat`` were only ever in this one). A
        provider registered here but missing from the catalog would silently
        not show up in ``/providers``/``velune provider list``; one only in
        the catalog but not registered here would show up in the UI and then
        fail with ``ProviderNotFoundError`` the moment it's actually used.
        Raising here — at registry construction, i.e. at process startup —
        turns that silent drift into an immediate, loud failure instead.
        """
        from velune.providers import catalog

        registered = set(self._factories)
        cataloged = {p.id for p in catalog.list_providers_alphabetical()}
        if registered != cataloged:
            only_registered = sorted(registered - cataloged)
            only_cataloged = sorted(cataloged - registered)
            raise RuntimeError(
                "ProviderRegistry and providers/catalog.py have drifted apart: "
                f"registered-but-not-cataloged={only_registered}, "
                f"cataloged-but-not-registered={only_cataloged}. "
                "Add the missing ProviderMeta entry (or factory registration) "
                "so both stay one source of truth."
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def register(self, name: str, provider: ModelProvider) -> None:
        self._providers[name] = provider

    def register_factory(self, name: str, factory: Callable[[], ModelProvider]) -> None:
        self._factories[name] = factory

    def get(self, name: str) -> ModelProvider | None:
        """Return the adapter for *name*, rebuilding it if its API key changed.

        The cache is validated against the keystore's key revision rather than
        being evicted by each write site. That way ``/login``, key deletion, and
        any future credential path all take effect on the next call — the
        previous behaviour cached the adapter (and its key) for the life of the
        process, so a successful login had no effect until restart.
        """
        from velune.providers import keystore
        from velune.providers.catalog import canonical_provider_id

        name = canonical_provider_id(name)
        if disconnected(name):
            return None
        revision = keystore.key_revision(name)
        if name in self._providers:
            # Only factory-built adapters can be rebuilt. An instance handed to
            # us via register() is owned by the caller — evicting it would
            # strand the provider entirely, since there is nothing to rebuild
            # it from.
            rebuildable = name in self._factories
            if not rebuildable or self._provider_key_revisions.get(name) == revision:
                return self._providers[name]
            logger.debug("Provider '%s' key changed; rebuilding adapter.", name)
            del self._providers[name]

        if name in self._factories:
            provider = self._with_retries(self._factories[name]())
            self._providers[name] = provider
            self._provider_key_revisions[name] = revision
            return provider
        return None

    def _with_retries(self, provider: ModelProvider) -> ModelProvider:
        from velune.providers.retrying import RetryingProvider

        max_concurrent = getattr(self._config, "max_concurrent_requests", 4) or 4
        if provider.provider_id == "velune-engine":
            from velune.providers.engine_manager import engine_home
            from velune.providers.engine_resources import ResourcePolicy

            policy = ResourcePolicy.read(engine_home())
            if policy:
                max_concurrent = policy.concurrency(max_concurrent)
        return RetryingProvider(provider, max_concurrent=max_concurrent)

    def for_model(self, model: Any) -> ModelProvider | None:
        """The adapter for *model*, connected to the server the model was found on.

        ``openai-compat`` covers any number of servers, while :meth:`get` only knows the
        configured one: a model found on port 8080 was sent to port 8000. The address comes from
        the user's own scan (localhost and ``VELUNE_EXTRA_ENDPOINTS``), never from a project, and
        no key is ever sent to these servers.
        """
        from velune.models.identity import model_endpoint
        from velune.providers.endpoints import normalize_endpoint

        if disconnected(model.provider_id):
            return None
        endpoint = model_endpoint(model)
        if not endpoint or endpoint == normalize_endpoint(self._openai_compat_url):
            return self.get(model.provider_id)
        if endpoint not in self._endpoint_providers:
            build = self._provider_factory(
                "velune.providers.adapters.openai_compat", "OpenAICompatProvider", base_url=endpoint
            )
            self._endpoint_providers[endpoint] = self._with_retries(build())
        return self._endpoint_providers[endpoint]

    def invalidate(self, name: str | None = None) -> None:
        """Drop cached adapter(s) so the next ``get`` rebuilds from current state.

        ``get`` already self-heals on key changes; this is for the cases it
        cannot see — a changed ``base_url``, a swapped config, or a test that
        needs a clean slate. Passing None clears every provider.
        """
        if name is None:
            self._providers.clear()
            self._endpoint_providers.clear()
            self._provider_key_revisions.clear()
            return
        self._providers.pop(name, None)
        self._provider_key_revisions.pop(name, None)

    def get_or_raise(self, name: str) -> ModelProvider:
        provider = self.get(name)
        if not provider:
            raise ProviderNotFoundError(f"Provider not found: {name}")
        return provider

    def list_providers(self) -> list[str]:
        """Return all registered provider names (sorted)."""
        return sorted(set(self._providers.keys()) | set(self._factories.keys()))

    def check_provider_available(self, provider_id: str) -> bool:
        """Return True if *provider_id* has an API key configured in keystore."""
        from velune.providers.catalog import canonical_provider_id
        from velune.providers.keystore import has_key

        return not disconnected(provider_id) and has_key(canonical_provider_id(provider_id))

    def list_available_providers(self) -> list[str]:
        """Return registered cloud providers that have a key configured."""
        from velune.providers.keystore import has_key

        return sorted(p for p in self.list_providers() if not disconnected(p) and has_key(p))

    async def disconnect(self, name: str) -> None:
        """Close cached adapters without creating any new connections."""
        cached = self._providers.get(name)
        instances = [cached] if cached is not None else []
        self.invalidate(name)
        if name == "openai-compat":
            instances.extend(self._endpoint_providers.values())
            self._endpoint_providers.clear()
        for adapter in instances:
            try:
                await adapter.shutdown()
            except Exception:
                logger.warning("Could not close %s adapter", name, exc_info=True)

    async def shutdown_all(self) -> None:
        for provider in (*self._providers.values(), *self._endpoint_providers.values()):
            await provider.shutdown()
