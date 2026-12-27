"""OpenAI provider adapter implementation."""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator

import httpx
from pydantic import SecretStr

from velune.core.errors.provider import (
    InferenceError,
    ProviderAuthenticationError,
    StreamInterruptedError,
)
from velune.core.tls import ssl_context
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk, ToolCall
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._health import models_health
from velune.providers.adapters._http_errors import raise_typed_http_error
from velune.providers.adapters._live_catalog import LiveModels, get_json, reconcile
from velune.providers.adapters._messages import openai_messages
from velune.providers.adapters._toolcalls import (
    OpenAIStreamToolAccumulator,
    attach_openai_tools,
    openai_usage,
    parse_openai_tool_calls,
)
from velune.providers.base import ModelProvider
from velune.providers.keystore import get_key

_REASONING_MODEL = re.compile(r"^(o\d|gpt-([5-9]|\d\d))", re.IGNORECASE)
# From GPT-6 on, /chat/completions takes function tools only for some variants
# (and only with reasoning off). /responses takes them for all of them.
_RESPONSES_TOOL_MODEL = re.compile(r"^(ft:)?gpt-([6-9]|\d\d)", re.IGNORECASE)


def is_openai_reasoning_model(model_id: str) -> bool:
    """True for OpenAI models that use ``max_completion_tokens`` and fixed sampling."""
    mid = model_id.lower()
    return bool(_REASONING_MODEL.match(mid)) and "chat" not in mid


_NON_CHAT_MARKERS = (
    "audio", "realtime", "image", "tts", "transcribe", "embedding", "moderation",
    "search", "instruct", "davinci", "babbage", "whisper", "dall-e", "sora", "computer-use", "live",
)  # fmt: skip
_CHAT_PREFIX = re.compile(r"^(gpt-|o\d|chatgpt-)", re.IGNORECASE)
# (prefix, context window) - first match wins, so order specific before general.
_CONTEXT_WINDOWS = (
    ("gpt-6", 1050000),
    ("gpt-5", 400000),
    ("gpt-4.1", 1047576),
    ("o1", 200000),
    ("o3", 200000),
    ("o4", 200000),
    ("gpt-4o", 128000),
    ("chatgpt-4o", 128000),
    ("gpt-4-turbo", 128000),
    ("gpt-4.5", 128000),
    ("gpt-4-1106", 128000),
    ("gpt-4-0125", 128000),
    ("gpt-4-vision", 128000),
    ("gpt-4-32k", 32768),
    ("gpt-4", 8192),
)


# Served only by the Responses API (/v1/responses). This adapter speaks
# /chat/completions, so listing them gave users models that fail on first use.
_RESPONSES_ONLY_MARKERS = ("-pro", "deep-research", "codex")


def is_openai_chat_model(model_id: str) -> bool:
    """True for chat-completions models; False for audio/image/embedding/etc.

    Fine-tuned chat models (``ft:gpt-4o-mini:org::id``) are judged by their base
    model, so an account's own fine-tunes are listed too.
    """
    mid = model_id.lower()
    if mid.startswith("ft:"):
        mid = mid[3:]
    return (
        bool(_CHAT_PREFIX.match(mid))
        and not any(m in mid for m in _NON_CHAT_MARKERS)
        and not any(m in mid for m in _RESPONSES_ONLY_MARKERS)
    )


def openai_context_window(model_id: str) -> int:
    """Best-known context window (the /models endpoint doesn't report one)."""
    mid = model_id.lower()
    if mid.startswith("ft:"):
        mid = mid[3:]
    for prefix, window in _CONTEXT_WINDOWS:
        if mid.startswith(prefix):
            return window
    return 16385


async def fetch_live_models(api_key: str | None, base_url: str) -> dict[str, int | None] | None:
    """Return ``{model_id: None}`` for models the key can use, or None on failure."""
    if not api_key:
        return None
    data = await get_json(f"{base_url}/models", {"Authorization": f"Bearer {api_key}"})
    if not isinstance(data, dict):
        return None
    return {m["id"]: None for m in data.get("data", []) if isinstance(m, dict) and "id" in m}


async def fetch_compatible_models(api_key: str | None, base_url: str) -> LiveModels | None:
    """``{model_id: context_window_or_None}`` from an OpenAI-compatible ``/models``.

    Vendors differ: the list is wrapped in ``data`` or bare, and the window is
    ``context_length`` or ``context_window`` when it is reported at all.
    Entries typed as something other than a chat model are left out.
    """
    if not api_key:
        return None
    data = await get_json(f"{base_url}/models", {"Authorization": f"Bearer {api_key}"})
    items = data.get("data") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    models: LiveModels = {}
    for item in items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        if item.get("type") not in (None, "model", "chat", "language", "code"):
            continue
        caps = item.get("capabilities")
        chat = caps.get("completion_chat") if isinstance(caps, dict) else None
        if item.get("supports_chat") is False or chat is False:
            continue
        models[item["id"]] = item.get("context_length") or item.get("context_window")
    return models


def _curated(model_id: str, name: str, window: int, level: CapabilityLevel, cost: float):
    return ModelDescriptor(
        model_id=model_id,
        display_name=name,
        provider_id="openai",
        context_length=window,
        cost_per_1k_tokens=cost,
        capabilities={
            "coding": level,
            "reasoning": level,
            "planning": level,
            "summarization": level,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": CapabilityLevel.EXPERT,
            "long_context": level,
        },
        is_local=False,
    )


OPENAI_MODELS: list[ModelDescriptor] = [
    _curated("gpt-4o", "GPT-4o", 128000, CapabilityLevel.EXPERT, 0.005),
    _curated("gpt-4o-mini", "GPT-4o Mini", 128000, CapabilityLevel.ADVANCED, 0.00015),
]


def _frame_error(error: object) -> str:
    """A provider's in-band error object, shortened and with secrets removed."""
    from velune.core.redaction import redact_secrets

    message = error.get("message") if isinstance(error, dict) else error
    return redact_secrets(" ".join(str(message or error).split()))[:300]


class OpenAIProvider(ModelProvider):
    """OpenAI provider for GPT chat and embedding models."""

    # stream() accumulates delta.tool_calls fragments and emits a final
    # tool-call chunk — the tool loop may stream turns with tools attached.
    # Inherited by the Groq/OpenRouter adapters, which share this stream().
    SUPPORTS_STREAMING_TOOL_CALLS = True

    # Assistant-message field a vendor requires back during tool use, if any.
    REPLAY_FIELD: str | None = None

    def __init__(
        self, api_key: str | SecretStr | None = None, base_url: str = "https://api.openai.com/v1"
    ) -> None:
        # Each subclass reads its own vendor's key: falling back to OpenAI's
        # would hand that secret to a third party.
        self._api_key = api_key or get_key(self.provider_id)
        if hasattr(self._api_key, "get_secret_value"):
            self._api_key = self._api_key.get_secret_value()
        self._base_url = base_url
        self.client: httpx.AsyncClient | None = None
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=True,
            max_context_window=128000,
        )

    @property
    def provider_id(self) -> str:
        return "openai"

    async def initialize(self) -> None:
        """Initialize headers and async client connection."""
        if not self._api_key:
            raise ProviderAuthenticationError(
                f"{self.provider_id} API key not found. Run /connect {self.provider_id}."
            )
        if not self.client:
            headers = {"Authorization": f"Bearer {self._api_key}"}
            self.client = httpx.AsyncClient(
                verify=ssl_context(), base_url=self._base_url, headers=headers, timeout=300.0
            )

    async def authenticate(self) -> None:
        """Require a key; a rejected one surfaces on the first request."""
        await self.initialize()

    async def reconnect(self) -> None:
        await self.shutdown()
        await self.initialize()

    def _raise_provider_error(self, exc: httpx.HTTPError, action: str) -> None:
        """Map an httpx failure to the right typed error.

        Each branch is a *deterministic* verdict — about the key, the rate
        limit, or the request itself — and is deliberately excluded from
        :data:`velune.providers.retrying.RETRYABLE_EXCEPTIONS`: retrying an
        unknown/decommissioned model id or a malformed request three times in
        a row just delays the same inevitable failure. Only the fallback
        :class:`InferenceError` at the bottom (5xx, network hiccups, anything
        unclassified) is retryable. Shared by every OpenAI-compatible
        subclass (Groq, OpenRouter, Together, Fireworks, xAI, Meta).
        """
        raise_typed_http_error(self.provider_id, exc, action)

    async def _reconciled(
        self, curated: list[ModelDescriptor], window: int = 32768
    ) -> list[ModelDescriptor]:
        """*curated* checked against what the vendor lists now (as-is if unreachable)."""
        return reconcile(
            curated,
            await fetch_compatible_models(self._api_key, self._base_url),
            self.provider_id,
            fallback_window=lambda _mid: window,
        )

    async def list_models(self) -> list[ModelDescriptor]:
        """Return the OpenAI lineup, reconciled with the models the account can use."""
        await self.initialize()
        if self.provider_id != "openai":
            return list(OPENAI_MODELS)
        return reconcile(
            OPENAI_MODELS,
            await fetch_live_models(self._api_key, self._base_url),
            "openai",
            accept=is_openai_chat_model,
            fallback_window=openai_context_window,
            is_strong=lambda mid: openai_context_window(mid) >= 128000,
        )

    def _chat_payload(self, request: InferenceRequest) -> dict:
        """Build the /chat/completions body for *request*.

        OpenAI's reasoning families (o-series, gpt-5) reject ``max_tokens`` and
        any non-default sampling parameter with an HTTP 400 — they take
        ``max_completion_tokens`` and fix temperature/top_p themselves. Other
        OpenAI-compatible providers (Groq, xAI, ...) subclass this adapter and
        keep the classic fields.
        """
        payload: dict = {"model": request.model_id, "messages": self._messages(request)}
        if self.provider_id == "openai" and is_openai_reasoning_model(request.model_id):
            payload["max_completion_tokens"] = request.max_tokens
        else:
            payload["temperature"] = request.temperature
            payload["max_tokens"] = request.max_tokens
            payload["top_p"] = request.top_p
        if request.stop_sequences and not (
            self.provider_id == "openai" and is_openai_reasoning_model(request.model_id)
        ):
            payload["stop"] = request.stop_sequences
        return payload

    def _messages(self, request: InferenceRequest) -> list[dict]:
        """Wire messages, with this vendor's own round-trip field restored."""
        wire = openai_messages(request.messages)
        if not self.REPLAY_FIELD:
            return wire
        out = []
        for original, message in zip(request.messages, wire, strict=True):
            state = original.get("provider_state") or {}
            if state.get("provider") == self.provider_id:
                message = {**message, self.REPLAY_FIELD: state[self.REPLAY_FIELD]}
            out.append(message)
        return out

    def _state(self, value: object) -> dict | None:
        if not (self.REPLAY_FIELD and value):
            return None
        return {"provider": self.provider_id, self.REPLAY_FIELD: value}

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Standard chat inference."""
        if self._uses_responses_api(request):
            return await self._infer_responses(request)
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        try:
            payload = self._chat_payload(request)
            attach_openai_tools(payload, request)

            response = await self.client.post("/chat/completions", json=payload)
            response.raise_for_status()
            data = response.json()
            latency = (time.perf_counter() - start) * 1000.0

            message = data["choices"][0]["message"]
            tool_calls = parse_openai_tool_calls(message)
            usage = data.get("usage", {})
            return InferenceResponse(
                # content is null on pure tool-call turns
                content=message.get("content") or "",
                model_id=request.model_id,
                finish_reason=(
                    "tool_calls" if tool_calls else (data["choices"][0]["finish_reason"] or "stop")
                ),
                tokens_used=usage.get("total_tokens", 0),
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
                latency_ms=latency,
                metadata=self._response_metadata(data["choices"][0], tool_calls),
                tool_calls=tool_calls,
                provider_state=self._state(message.get(self.REPLAY_FIELD or ""))
                if tool_calls
                else None,
            )
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "completion")
            raise  # unreachable — _raise_provider_error always raises

    def _response_metadata(self, choice: dict, tool_calls: list | None) -> dict:
        """Extra ``InferenceResponse.metadata`` for ``infer()``. None by default; subclasses opt in."""
        return {}

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        """Streaming chat completions.

        When the request carries tools, ``delta.tool_calls`` fragments are
        accumulated and surfaced once complete on a final chunk with
        ``finish_reason="tool_calls"`` and ``metadata["tool_calls"]`` set to
        the normalized :class:`ToolCall` list.
        """
        if self._uses_responses_api(request):
            async for chunk in self._stream_responses(request):
                yield chunk
            return

        await self.initialize()
        assert self.client is not None
        accumulator = OpenAIStreamToolAccumulator()
        replay: str | list = ""
        try:
            payload = self._chat_payload(request)
            payload["stream"] = True
            if self.provider_id == "openai":  # others send it unasked, or may refuse the option
                payload["stream_options"] = {"include_usage": True}
            attach_openai_tools(payload, request)

            async with self.client.stream("POST", "/chat/completions", json=payload) as response:
                if response.status_code >= 400:
                    # Read the error body so the typed error can say *why*.
                    await response.aread()
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                            if data.get("error"):
                                raise StreamInterruptedError(
                                    f"{self.provider_id} stream failed: "
                                    f"{_frame_error(data['error'])}"
                                )
                            usage = openai_usage(data)
                            if not data.get("choices"):  # the final, usage-only frame
                                if usage:
                                    yield StreamChunk(content="", metadata=usage)
                                continue
                            delta = data["choices"][0]["delta"]
                            accumulator.add(delta.get("tool_calls"))
                            fragment = delta.get(self.REPLAY_FIELD or "")
                            if isinstance(fragment, list):
                                replay = [*(replay or []), *fragment]
                            elif isinstance(fragment, str):
                                replay = (replay or "") + fragment
                            yield StreamChunk(
                                content=delta.get("content") or "",
                                finish_reason=data["choices"][0].get("finish_reason"),
                                metadata=usage,
                            )
                        except (json.JSONDecodeError, KeyError):
                            continue

            tool_calls = accumulator.finalize()
            if tool_calls:
                yield StreamChunk(
                    content="",
                    finish_reason="tool_calls",
                    metadata={"tool_calls": tool_calls, "provider_state": self._state(replay)},
                )
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "stream")
            raise  # unreachable — _raise_provider_error always raises

    # ── Responses API (tool turns on GPT-6 and later) ────────────────────

    def _uses_responses_api(self, request: InferenceRequest) -> bool:
        return bool(
            self.provider_id == "openai"
            and request.tools
            and _RESPONSES_TOOL_MODEL.match(request.model_id)
        )

    def _responses_payload(self, request: InferenceRequest) -> dict:
        items: list[dict] = []
        for message in request.messages:
            role = message.get("role")
            state = message.get("provider_state") or {}
            if role == "assistant" and state.get("provider") == self.provider_id:
                items.extend(state["output"])  # reasoning + calls, unchanged
            elif role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.get("tool_call_id", ""),
                        "output": str(message.get("content", "")),
                    }
                )
            else:
                if message.get("content"):
                    items.append({"role": role, "content": message["content"]})
                for call in message.get("tool_calls") or []:
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": call.get("id", ""),
                            "name": call["function"]["name"],
                            "arguments": call["function"].get("arguments") or "{}",
                        }
                    )
        payload: dict = {
            "model": request.model_id,
            "input": items,
            # Nothing is retained server-side; reasoning items come back
            # encrypted and are replayed from here.
            "store": False,
            "tools": [
                {"type": "function", "strict": False, **tool["function"]}
                for tool in request.tools or []
            ],
        }
        if request.max_tokens is not None:
            payload["max_output_tokens"] = request.max_tokens
        choice = request.tool_choice
        if isinstance(choice, dict):
            payload["tool_choice"] = {"type": "function", "name": choice["function"]["name"]}
        elif choice is not None:
            payload["tool_choice"] = choice
        return payload

    async def _infer_responses(self, request: InferenceRequest) -> InferenceResponse:
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        try:
            response = await self.client.post("/responses", json=self._responses_payload(request))
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "completion")
            raise  # unreachable
        return self._read_response(data, request.model_id, start)

    async def _stream_responses(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        """Text as it arrives; calls, reasoning and usage once the response is complete."""
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        payload = {**self._responses_payload(request), "stream": True}
        items: list[dict] = []
        final: dict | None = None
        try:
            async with self.client.stream("POST", "/responses", json=payload) as response:
                if response.status_code >= 400:
                    await response.aread()
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    try:
                        event = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    kind = event.get("type")
                    if kind in ("error", "response.failed"):
                        error = event.get("message") or (event.get("response") or {}).get("error")
                        raise StreamInterruptedError(f"OpenAI stream failed: {_frame_error(error)}")
                    if kind == "response.output_item.done":
                        items.append(event["item"])
                    elif kind in ("response.completed", "response.incomplete"):
                        final = event.get("response") or {}
                    # One chunk per event, empty or not: it shows the model is at work.
                    text = event.get("delta") if kind == "response.output_text.delta" else ""
                    yield StreamChunk(content=text or "")
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "stream")
            raise  # unreachable
        if final is None:
            raise StreamInterruptedError("OpenAI stream ended before the reply was complete.")

        result = self._read_response({**final, "output": items}, request.model_id, start)
        yield StreamChunk(
            content="",
            finish_reason=result.finish_reason,
            metadata={
                "usage": {
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                },
                "tool_calls": result.tool_calls,
                "provider_state": result.provider_state,
            },
        )

    def _read_response(self, data: dict, model_id: str, start: float) -> InferenceResponse:
        """A finished Responses API object as an :class:`InferenceResponse`."""
        if data.get("error"):
            raise InferenceError(f"OpenAI completion failed: {_frame_error(data['error'])}")
        output = data.get("output") or []
        text: list[str] = []
        calls: list[ToolCall] = []
        for item in output:
            if item.get("type") == "message":
                for part in item.get("content") or []:
                    text.append(part.get("text") or part.get("refusal") or "")
            elif item.get("type") == "function_call":
                calls.extend(
                    parse_openai_tool_calls(
                        {"tool_calls": [{"id": item.get("call_id"), "function": item}]}
                    )
                    or []
                )
        usage = data.get("usage") or {}
        truncated = data.get("status") == "incomplete"
        return InferenceResponse(
            content="".join(text),
            model_id=model_id,
            finish_reason="tool_calls" if calls else ("length" if truncated else "stop"),
            tokens_used=usage.get("total_tokens", 0),
            prompt_tokens=usage.get("input_tokens", 0),
            completion_tokens=usage.get("output_tokens", 0),
            latency_ms=(time.perf_counter() - start) * 1000.0,
            tool_calls=calls or None,
            provider_state={"provider": self.provider_id, "output": output} if calls else None,
        )

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        """Generate batch embeddings."""
        await self.initialize()
        assert self.client is not None
        try:
            response = await self.client.post(
                "/embeddings", json={"model": model_id, "input": texts}
            )
            response.raise_for_status()
            data = response.json()
            # Sort by index to maintain token alignments
            sorted_data = sorted(data["data"], key=lambda x: x["index"])
            return [item["embedding"] for item in sorted_data]
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "embedding")
            raise  # unreachable — _raise_provider_error always raises

    async def health_check(self) -> ProviderHealth:
        return await models_health(self)

    def get_capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def shutdown(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None
