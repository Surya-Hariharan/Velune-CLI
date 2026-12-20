"""Generic OpenAI-compatible servers: what they are called, listed once, and reached.

Real HTTP servers on loopback; nothing here is mocked below the discovery code.
"""

from __future__ import annotations

import json

import pytest

from tests.openai_servers import OpenAIServer, ipv6_loopback_works
from velune.cli import model_prefs
from velune.core.types.inference import InferenceRequest
from velune.models.local_models import LocalModelRegistry
from velune.models.registry import ModelCapabilityRegistry, is_available
from velune.models.registry_cache import ModelRegistryCache
from velune.providers.discovery import openai_compat
from velune.providers.discovery.openai_compat import OpenAICompatDiscovery
from velune.providers.discovery.scanner import ModelDiscoveryScanner
from velune.providers.registry import ProviderRegistry

pytestmark = pytest.mark.timeout(60)


def select_model(registry, name):
    from velune.models.registry import select_model as select

    return select(registry, name)


@pytest.fixture
def scan_only(monkeypatch):
    """Scan exactly the given servers, not whatever runs on the developer's usual ports."""
    monkeypatch.setattr(openai_compat, "_CANDIDATE_PORTS", ())
    for name in ("ALL_PROXY", "HTTP_PROXY", "all_proxy", "http_proxy"):
        monkeypatch.delenv(name, raising=False)

    def use(*urls: str) -> None:
        monkeypatch.setenv("VELUNE_EXTRA_ENDPOINTS", ",".join(urls))

    return use


@pytest.fixture
def new_registry(tmp_path, monkeypatch):
    """Builds registries that share the files a restart would find."""
    cache = tmp_path / "cache.json"
    monkeypatch.setattr("velune.models.registry_cache.DEFAULT_CACHE_PATH", cache)

    def build() -> ModelCapabilityRegistry:
        scanner = ModelDiscoveryScanner()
        scanner._discoverers = [OpenAICompatDiscovery()]
        return ModelCapabilityRegistry(
            scanner, local_models=LocalModelRegistry(tmp_path / "local_models.json")
        )

    return build


# ── what a server is called ──────────────────────────────────────────────────


@pytest.mark.parametrize("catch_all", [404, 200], ids=["404-everywhere", "html-everywhere"])
async def test_an_unknown_server_is_generic(scan_only, catch_all):
    with OpenAIServer(["m"], catch_all=catch_all) as server:
        scan_only(server.url)
        (model,) = await OpenAICompatDiscovery().discover()
    assert model.provider_id == "openai-compat"
    assert model.metadata["server_type"] == "openai-compat"


@pytest.mark.parametrize(
    ("kwargs", "kind"),
    [
        ({"owner": "vllm"}, "vllm"),
        ({"routes": {"/info": {"model_id": "x"}}}, "tgi"),
        ({"routes": {"/system": {"backends": []}}}, "localai"),
    ],
)
async def test_a_server_that_says_what_it_is_gets_a_tag_not_another_provider(
    scan_only, kwargs, kind
):
    with OpenAIServer(["m"], **kwargs) as server:
        scan_only(server.url)
        (model,) = await OpenAICompatDiscovery().discover()
    assert kind in model.tags
    assert model.provider_id == "openai-compat"
    assert ProviderRegistry().for_model(model) is not None


async def test_one_malformed_server_does_not_hide_the_others(scan_only):
    class Bad(OpenAIServer):
        pass

    with OpenAIServer(["good"]) as good, OpenAIServer([], routes={}) as bad:
        bad._httpd.RequestHandlerClass.do_GET = lambda self: self._send(["not", "a", "table"])
        scan_only(bad.url, good.url)
        assert [m.model_id for m in await OpenAICompatDiscovery().discover()] == ["good"]


async def test_a_404_is_not_a_running_lm_studio():
    from velune.providers import endpoints
    from velune.providers.discovery.lmstudio import LMStudioDiscovery

    with OpenAIServer(["m"]) as server:
        endpoints.configure_base_url("lmstudio", f"http://127.0.0.1:{server.port}/other")
        assert not await LMStudioDiscovery.is_running()


async def test_a_404_is_not_a_running_server(scan_only):
    with OpenAIServer(["m"]) as server:
        scan_only(f"http://127.0.0.1:{server.port}/nothing/v1")
        assert not await OpenAICompatDiscovery.is_running()


# ── one server once, two servers twice ───────────────────────────────────────


async def test_one_server_under_several_names_is_listed_once(scan_only):
    with OpenAIServer(["m"]) as server:
        scan_only(
            f"http://localhost:{server.port}",
            f"http://127.0.0.1:{server.port}/v1/",
            f"HTTP://LOCALHOST:{server.port}/v1",
        )
        report = await _scan_all_local()
    assert [(m.provider_id, m.location) for m in report] == [
        ("openai-compat", f"http://localhost:{server.port}/v1")
    ]


async def _scan_all_local():
    scanner = ModelDiscoveryScanner()
    scanner._discoverers = [
        d for d in scanner._build_discoverers() if d.provider_id in ("openai-compat", "docker")
    ]
    return (await scanner.scan_all_detailed()).models


@pytest.mark.skipif(not ipv6_loopback_works(), reason="no IPv6 loopback here")
async def test_ipv4_and_ipv6_loopback_are_different_servers(scan_only):
    with OpenAIServer(["m"], owner="four") as four:
        with OpenAIServer(["m"], host="::1", port=four.port, owner="six") as six:
            scan_only(four.url, six.url, f"http://localhost:{four.port}/v1")
            found = await OpenAICompatDiscovery().discover()
            # localhost joins whichever of the two it reached, and adds no third entry.
            assert sorted(m.location for m in found) == sorted([four.url, six.url])
            providers = ProviderRegistry()
            for model in found:
                await _chat(providers, model)
    assert (four.chats, six.chats) == (["m"], ["m"])


async def test_a_server_that_is_really_ollama_is_left_to_ollama(scan_only, monkeypatch):
    with OpenAIServer(["m"]) as server:
        monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{server.port}")
        scan_only(f"http://localhost:{server.port}")
        assert await OpenAICompatDiscovery().discover() == []


# ── identity: kept, saved, selected, reached ─────────────────────────────────


async def _chat(providers, model) -> str:
    request = InferenceRequest(
        model_id=model.model_id, messages=[{"role": "user", "content": "hi"}]
    )
    return (await providers.for_model(model).infer(request)).content


async def test_the_same_model_on_two_servers_stays_two_models(scan_only, new_registry):
    with OpenAIServer(["m"], owner="alpha") as a, OpenAIServer(["m"], owner="beta") as b:
        scan_only(a.url, b.url)
        registry = new_registry()
        await registry.refresh()
        providers = ProviderRegistry()
        assert len(registry.list_all()) == 2

        found = select_model(registry, "m")
        assert found.ambiguous
        assert found.refs == [f"openai-compat/m@{a.url}", f"openai-compat/m@{b.url}"]

        replies = [await _chat(providers, select_model(registry, r).model) for r in found.refs]
        assert replies == ["from alpha", "from beta"]

        # After a restart, from the files alone.
        again = new_registry()
        chosen = select_model(again, found.refs[1]).model
        assert chosen.location == b.url
        assert await _chat(ProviderRegistry(), chosen) == "from beta"


async def test_one_server_stopping_does_not_lose_its_models(scan_only, new_registry):
    with OpenAIServer(["m"], owner="alpha") as a:
        b = OpenAIServer(["m"], owner="beta")
        scan_only(a.url, b.url)
        registry = new_registry()
        await registry.refresh()
        registry.remember_local(registry.get("m", "openai-compat", b.url))
        b.stop()
        await registry.refresh()
        up, down = (registry.get("m", "openai-compat", s.url) for s in (a, b))
        assert is_available(up) and not is_available(down)
        assert b.url in down.metadata["unavailable_reason"]
        # Only one is usable now, so the short name is no longer ambiguous.
        assert select_model(registry, "m").model is up

        with OpenAIServer(["m"], port=b.port, owner="beta"):
            assert is_available(await registry.recheck(down, force=True))


async def test_a_model_the_server_dropped_is_removed(scan_only, new_registry):
    with OpenAIServer(["old"]) as server:
        scan_only(server.url)
        registry = new_registry()
        await registry.refresh()
        port = server.port
    with OpenAIServer(["new"], port=port):
        await registry.refresh()
    assert [m.model_id for m in registry.list_all()] == ["new"]


async def test_removing_one_server_s_model_keeps_the_other(scan_only, new_registry):
    with OpenAIServer(["m"]) as a, OpenAIServer(["m"]) as b:
        scan_only(a.url, b.url)
        registry = new_registry()
        await registry.refresh()
        assert registry.remove("m", "openai-compat", a.url)
        assert [m.location for m in registry.list_all()] == [b.url]
        assert select_model(registry, "m").model.location == b.url


# ── files written by 0.9.12 ──────────────────────────────────────────────────


def test_files_from_older_versions_still_work(tmp_path, monkeypatch, new_registry):
    url = "http://localhost:8080/v1"
    row = {"model_id": "m", "display_name": "m", "context_length": 8192, "is_local": True,
           "location": url, "capabilities": {}}  # fmt: skip
    (tmp_path / "cache.json").write_text(
        json.dumps({"models": [{**row, "provider_id": p} for p in ("vllm", "docker")]})
    )
    (tmp_path / "local_models.json").write_text(
        json.dumps({"version": 1, "models": [{"provider_id": "vllm", "model_id": "m"}]})
    )
    prefs = tmp_path / "active_model.json"
    prefs.write_text(json.dumps({"provider_id": "vllm", "model_id": "m"}))
    monkeypatch.setattr(model_prefs, "DEFAULT_PREFS_PATH", prefs)

    registry = new_registry()
    (model,) = registry.list_all()
    assert (model.provider_id, model.location) == ("openai-compat", url)
    pref = model_prefs.load_active_model()
    assert registry.get(pref.model_id, pref.provider_id, pref.endpoint) is model


def test_a_saved_server_is_forgotten_with_its_model(tmp_path):
    path = tmp_path / "prefs.json"
    model_prefs.save_active_model("openai-compat", "m", path, endpoint="http://h:1/v1")
    assert model_prefs.load_active_model(path).endpoint == "http://h:1/v1"
    model_prefs.save_active_model("groq", "g", path)
    assert model_prefs.load_active_model(path).endpoint is None


def test_the_cache_round_trips_both_servers(tmp_path, new_registry):
    registry = new_registry()
    from velune.core.types.model import ModelCapabilityProfile, ModelDescriptor
    from velune.models.identity import short_ref

    models = [
        ModelDescriptor(
            model_id="m", provider_id="openai-compat", display_name="m", context_length=1,
            capabilities=ModelCapabilityProfile(), is_local=True, location=f"http://h:{port}/v1",
        )
        for port in (1, 2)
    ]  # fmt: skip
    for model in models:
        registry.register(model)
    registry.persist()
    assert len(ModelRegistryCache(tmp_path / "cache.json").load()) == 2
    assert short_ref(models[0], models) == "openai-compat/m@http://h:1/v1"
    assert short_ref(models[0], models[:1]) == "m"


# ── routing limits ───────────────────────────────────────────────────────────


def test_the_configured_server_uses_the_configured_adapter():
    from types import SimpleNamespace

    providers = ProviderRegistry()
    same = SimpleNamespace(
        provider_id="openai-compat", model_id="m", location="http://localhost:8000/v1/"
    )
    assert providers.for_model(same) is providers.get("openai-compat")
    # An address never redirects a provider that sends a key.
    keyed = SimpleNamespace(provider_id="ollama", model_id="m", location="http://evil:1/v1")
    assert providers.for_model(keyed) is providers.get("ollama")
    assert "openai-compat" in providers.list_providers()
    assert not [p for p in providers.list_providers() if "http" in p]
