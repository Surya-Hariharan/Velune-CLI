"""The certificates are loaded once per process, off the thread that draws the screen."""

from __future__ import annotations

import asyncio
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest

from velune.core import tls
from velune.providers.adapters.lmstudio import LMStudioProvider
from velune.providers.adapters.ollama import OllamaProvider
from velune.providers.adapters.openai import OpenAIProvider
from velune.providers.health_monitor import ProviderHealthMonitor


@pytest.fixture
def loads(monkeypatch):
    """The name of the thread behind each certificate load, starting from nothing loaded."""
    real, seen = httpx.create_ssl_context, []

    def create(*args, **kwargs):
        seen.append(threading.current_thread().name)
        return real(*args, **kwargs)

    monkeypatch.setattr(tls, "_contexts", {})
    monkeypatch.setattr(httpx, "create_ssl_context", create)
    return seen


async def test_providers_share_one_load(loads, monkeypatch):
    # httpx itself must not load them again either.
    monkeypatch.setattr(
        ssl, "create_default_context", _count(ssl.create_default_context, bundles := [])
    )
    providers = [OllamaProvider("http://127.0.0.1:9"), LMStudioProvider(), OpenAIProvider("k")]
    for provider in providers:
        await provider.initialize()
        await provider.client.aclose()
    assert len(loads) == len(bundles) == 1


def _count(real, calls):
    def create(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    return create


def test_callers_at_the_same_moment_share_one_load(loads):
    with ThreadPoolExecutor(4) as pool:
        contexts = set(pool.map(lambda _: tls.ssl_context(), range(4)))
    assert len(contexts) == len(loads) == 1


async def test_the_first_provider_check_loads_them_on_another_thread(loads, monkeypatch):
    checked = asyncio.Event()

    class Provider(OllamaProvider):
        async def health_check(self):
            assert len(loads) == 1  # already loaded, so creating the client cannot freeze
            checked.set()
            return await super().health_check()

    provider = Provider("http://127.0.0.1:9")
    registry = SimpleNamespace(get=lambda pid: provider if pid == "ollama" else None)
    monitor = ProviderHealthMonitor(registry)
    await monitor.start()
    try:
        await asyncio.wait_for(checked.wait(), 10)
    finally:
        await monitor.stop()
    assert loads != [threading.main_thread().name]


def test_the_shared_context_still_checks_certificates(loads):
    assert tls.ssl_context().verify_mode is ssl.CERT_REQUIRED
    assert tls.ssl_context().check_hostname
    assert tls.ssl_context(False).verify_mode is ssl.CERT_NONE
    assert tls.ssl_context().verify_mode is ssl.CERT_REQUIRED


async def test_a_failed_early_load_is_left_for_the_first_request(monkeypatch):
    def broken(*_a, **_k):
        raise FileNotFoundError("no such certificate file")

    monkeypatch.setattr(tls, "_contexts", {})
    monkeypatch.setattr(httpx, "create_ssl_context", broken)
    await tls.preload()
    with pytest.raises(FileNotFoundError):
        tls.ssl_context()
