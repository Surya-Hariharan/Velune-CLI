"""Discovery for generic OpenAI-compatible servers running on localhost.

Covers self-hosted inference servers that expose the OpenAI ``/v1/models`` and
``/v1/chat/completions`` API — vLLM, llama.cpp's ``server``, LocalAI,
text-generation-webui, TGI (OpenAI-compat mode), and others — without requiring
the user to know any filesystem paths.

Every server found here has the provider id ``openai-compat``: they all speak one
API, through one adapter. What kind of server it is (``vllm``, ``tgi``,
``localai``) is only a tag, set when the server itself says so; a port number or
an error page proves nothing. Servers in Docker containers are found the same way.

One server is listed once, however many names reach it, and two servers are never
merged: see :func:`_same_server`. Ollama and LM Studio have their own discoverers,
so a server that is one of them is left to it, whatever port it uses.

Custom endpoints can be added via the ``VELUNE_EXTRA_ENDPOINTS`` environment
variable as a comma-separated list of base URLs (e.g.
``http://192.168.1.10:8000/v1,http://my-rig:9000``).
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from velune.core.tls import ssl_context
from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor
from velune.providers.endpoints import (
    is_loopback_url,
    normalize_endpoint,
    ollama_base_url,
    provider_base_url,
)

logger = logging.getLogger("velune.providers.discovery.openai_compat")

# Common ports for self-hosted OpenAI-compatible servers.
# Deliberately excludes 1234 (LM Studio) and 11434 (Ollama).
_CANDIDATE_PORTS: tuple[int, ...] = (8000, 8080, 8888, 3000, 5000, 5001, 7860, 9000, 4000)


def _candidate_base_urls() -> list[str]:
    standard = [f"http://localhost:{port}/v1" for port in _CANDIDATE_PORTS]
    extra_raw = os.environ.get("VELUNE_EXTRA_ENDPOINTS", "").strip()
    if extra_raw:
        for raw_url in extra_raw.split(","):
            raw_url = raw_url.strip()
            if raw_url:
                # Normalise: ensure the URL ends with /v1
                raw_url = raw_url.rstrip("/")
                if not raw_url.endswith("/v1"):
                    raw_url += "/v1"
                standard.append(raw_url)
    return list(dict.fromkeys(normalize_endpoint(url) for url in standard))


@dataclass(slots=True)
class _Answer:
    """A server that listed its models."""

    base_url: str
    items: list[dict]
    server_type: str
    #: ``(ip, port)`` the connection reached; None when that cannot be trusted.
    peer: tuple[str, int] | None


def _client(base_url: str, timeout: float) -> httpx.AsyncClient:
    # A proxy from the environment must never see (or answer for) loopback traffic.
    return httpx.AsyncClient(
        verify=ssl_context(), timeout=timeout, trust_env=not is_loopback_url(base_url)
    )


async def _get(client: httpx.AsyncClient, url: str) -> tuple[httpx.Response, Any]:
    """The response to ``GET url``, and the address the connection actually reached."""
    async with client.stream("GET", url) as response:
        stream = response.extensions.get("network_stream")
        address = stream.get_extra_info("server_addr") if stream is not None else None
        await response.aread()
    return response, address


def _peer(base_url: str, address: Any) -> tuple[str, int] | None:
    # Only for loopback addresses, where no proxy can be in between: behind one, every
    # server would appear to have the proxy's address.
    if not is_loopback_url(base_url) or not isinstance(address, tuple) or len(address) < 2:
        return None
    return str(address[0]), int(address[1])


def _same_server(a: _Answer, b: _Answer) -> bool:
    """True only when both names demonstrably lead to one server.

    Either the addresses are the same, or both connections ended at the same IP and port. So
    ``localhost`` is merged with ``127.0.0.1`` or with ``::1``, whichever it reached, and those
    two are never merged with each other: they can be different servers.
    """
    return normalize_endpoint(a.base_url) == normalize_endpoint(b.base_url) or (
        a.peer is not None and a.peer == b.peer
    )


async def _server_type(client: httpx.AsyncClient, base_url: str, items: list[dict]) -> str:
    """What kind of server this is, from what it says about itself; else ``openai-compat``."""
    owners = {str(item.get("owned_by") or "").lower() for item in items}
    if "vllm" in owners:
        return "vllm"
    if owners & {"llamacpp", "llama.cpp"}:
        return "llamacpp-server"
    server = base_url.removesuffix("/v1").rstrip("/")
    for path, proof, kind in (("/info", "model_id", "tgi"), ("/system", "backends", "localai")):
        try:
            response = await client.get(f"{server}{path}", timeout=1.5)
            if response.status_code == 200:
                body = response.json()
                if isinstance(body, dict) and proof in body:
                    return kind
        except (httpx.HTTPError, ValueError):
            continue
    return "openai-compat"


class OpenAICompatDiscovery:
    """Discovers models from generic OpenAI-compatible local servers."""

    def __init__(self) -> None:
        self.provider_id = "openai-compat"
        #: Addresses that answered the last scan, including other names of a listed server.
        self.answered: set[str] = set()
        self.last_error: str | None = None

    @classmethod
    async def is_running(cls) -> bool:
        """Return True if any candidate server lists its models."""

        async def answers(base_url: str) -> bool:
            try:
                async with _client(base_url, 1.5) as client:
                    return (await client.get(f"{base_url}/models")).status_code == 200
            except Exception:
                return False

        return any(await asyncio.gather(*(answers(url) for url in _candidate_base_urls())))

    async def _ask(self, base_url: str) -> _Answer | None:
        try:
            async with _client(base_url, 5.0) as client:
                response, address = await _get(client, f"{base_url}/models")
                response.raise_for_status()
                data = response.json()
                listed = data.get("data") if isinstance(data, dict) else None
                if not isinstance(listed, list):
                    return None
                items = [item for item in listed if isinstance(item, dict)]
                kind = await _server_type(client, base_url, items)
                return _Answer(base_url, items, kind, _peer(base_url, address))
        except Exception as e:
            logger.debug("OpenAI-compatible discovery failed for %s: %s", base_url, e)
            return None

    async def _others(self, answers: list[_Answer]) -> list[_Answer]:
        """Ollama and LM Studio, when one of *answers* uses the same port and may be it."""
        ports = {urlsplit(a.base_url).port for a in answers}
        found = []
        for url in (ollama_base_url(), provider_base_url("lmstudio")):
            base = url.rstrip("/").removesuffix("/v1") + "/v1"
            if urlsplit(base).port not in ports:
                continue
            try:
                async with _client(base, 2.0) as client:
                    _response, address = await _get(client, f"{base}/models")
                found.append(_Answer(base, [], "", _peer(base, address)))
            except Exception:
                continue
        return found

    async def discover(self) -> list[ModelDescriptor]:
        """Query each reachable endpoint's ``/v1/models``.

        Each descriptor records its endpoint in ``location`` and ``metadata["base_url"]``;
        the same model id on two servers gives two descriptors.
        """
        # At once: Windows takes about two seconds to refuse each closed port.
        urls = _candidate_base_urls()
        answers = [a for a in await asyncio.gather(*(self._ask(url) for url in urls)) if a]
        self.answered = {normalize_endpoint(a.base_url) for a in answers}
        self.last_error = None if answers else "No OpenAI-compatible server is responding"

        servers: list[_Answer] = []
        handled_elsewhere = await self._others(answers) if answers else []
        for answer in answers:
            if not any(_same_server(answer, known) for known in (*handled_elsewhere, *servers)):
                servers.append(answer)

        models: dict[tuple[str, str], ModelDescriptor] = {}
        for server in servers:
            for item in server.items:
                model = self._parse_model(item, server.base_url, server.server_type)
                if model is not None:
                    models.setdefault((model.model_id, server.base_url), model)
        return list(models.values())

    def _parse_model(
        self, model_data: dict, base_url: str, server_type: str
    ) -> ModelDescriptor | None:
        model_id = model_data.get("id")
        if not model_id or not isinstance(model_id, str):
            return None

        capabilities = self._classify_capabilities(model_id)
        tags = ["local", server_type]
        if capabilities.vision > CapabilityLevel.NONE:
            tags.append("vision")
        if capabilities.embedding > CapabilityLevel.NONE:
            tags.append("embedding")

        return ModelDescriptor(
            model_id=model_id,
            provider_id=self.provider_id,
            display_name=model_id,
            context_length=8192,
            capabilities=capabilities,
            is_local=True,
            location=base_url,
            health="unknown",
            tags=tags,
            metadata={"base_url": base_url, "server_type": server_type, "raw": model_data},
        )

    def _classify_capabilities(self, model_id: str) -> ModelCapabilityProfile:
        model_lower = model_id.lower()
        profile = ModelCapabilityProfile()

        if any(name in model_lower for name in ["coder", "code", "starcoder"]):
            profile.coding = CapabilityLevel.INTERMEDIATE
        else:
            profile.coding = CapabilityLevel.BASIC

        if any(name in model_lower for name in ["r1", "reason", "qwq"]):
            profile.reasoning = CapabilityLevel.ADVANCED
        else:
            profile.reasoning = CapabilityLevel.BASIC

        if any(name in model_lower for name in ["embed", "bge-", "e5-", "gte-"]):
            profile.embedding = CapabilityLevel.ADVANCED

        if any(name in model_lower for name in ["vision", "llava", "vl", "moondream", "minicpm-v"]):
            profile.vision = CapabilityLevel.ADVANCED
            profile.multimodal = CapabilityLevel.ADVANCED

        profile.instruction_following = CapabilityLevel.INTERMEDIATE
        profile.summarization = CapabilityLevel.BASIC

        if any(name in model_lower for name in ["instruct", "chat"]):
            profile.tool_use = CapabilityLevel.INTERMEDIATE

        return profile
