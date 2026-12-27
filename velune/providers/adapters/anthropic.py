"""Anthropic provider adapter implementation."""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from pydantic import SecretStr

from velune.core.errors.provider import ProviderAuthenticationError, StreamInterruptedError
from velune.core.tls import ssl_context
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk, ToolCall
from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._http_errors import raise_typed_http_error
from velune.providers.adapters._live_catalog import get_json, reconcile
from velune.providers.base import ModelProvider
from velune.providers.keystore import get_key

_ANTHROPIC_VERSION = "2023-06-01"

# Only Claude 3.x and 4.0-4.6 take temperature/top_p; later models answer 400.
_SAMPLING_MODEL = re.compile(
    r"^claude-(3|(opus|sonnet|haiku)-4(-[0-6])?(-\d{8}|-latest)?$)", re.IGNORECASE
)
_REFUSAL_TEXT = "The model declined this request."


def translate_messages(
    messages: list[dict], cached: list[int] | None = None
) -> tuple[str, list[dict]]:
    """OpenAI-normal-form history → ``(system, messages)`` for the Messages API.

    Results of one tool turn are merged into a single user message, as the API
    requires. *cached* lists indices (system messages not counted) whose last
    block gets a cache breakpoint.
    """
    system: list[str] = []
    out: list[dict] = []
    index = -1
    for message in messages:
        if message.get("role") == "system":
            system.append(str(message.get("content") or ""))
            continue
        index += 1
        wire = AnthropicProvider._translate_message(message)
        if cached and index in cached:
            content = wire["content"]
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            content = [*content[:-1], {**content[-1], "cache_control": {"type": "ephemeral"}}]
            wire = {"role": wire["role"], "content": content}
        if message.get("role") == "tool" and out and _holds_tool_results(out[-1]):
            out[-1] = {"role": "user", "content": [*out[-1]["content"], *wire["content"]]}
        else:
            out.append(wire)
    return "\n\n".join(s for s in system if s), out


def _holds_tool_results(message: dict) -> bool:
    content = message.get("content")
    return (
        message.get("role") == "user"
        and isinstance(content, list)
        and content[0].get("type") == "tool_result"
    )


def _replay_state(blocks: list[dict]) -> dict | None:
    """Thinking blocks must be sent back unchanged with the tool results."""
    if any(b.get("type") in ("thinking", "redacted_thinking") for b in blocks):
        return {"provider": "anthropic", "content": blocks}
    return None


def anthropic_profile(model_id: str) -> ModelCapabilityProfile:
    """Capability profile by model tier (the API reports none)."""
    mid = model_id.lower()
    expert, adv, mid_lvl = (
        CapabilityLevel.EXPERT,
        CapabilityLevel.ADVANCED,
        CapabilityLevel.INTERMEDIATE,
    )
    if "opus" in mid or "fable" in mid:
        return ModelCapabilityProfile(
            coding=expert,
            reasoning=expert,
            planning=expert,
            summarization=expert,
            instruction_following=expert,
            tool_use=expert,
            long_context=expert,
            vision=expert,
            multimodal=expert,
        )
    if "haiku" in mid:
        return ModelCapabilityProfile(
            coding=mid_lvl,
            reasoning=mid_lvl,
            planning=mid_lvl,
            summarization=mid_lvl,
            instruction_following=adv,
            tool_use=adv,
            long_context=mid_lvl,
            vision=mid_lvl,
            multimodal=mid_lvl,
        )
    return ModelCapabilityProfile(  # sonnet and anything newer/unknown
        coding=adv,
        reasoning=adv,
        planning=adv,
        summarization=adv,
        instruction_following=adv,
        tool_use=expert,
        long_context=adv,
        vision=adv,
        multimodal=adv,
    )


def _anthropic_curated(
    model_id: str, name: str, cost: float, speed: str, window: int = 1_000_000
) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        display_name=name,
        provider_id="anthropic",
        context_length=window,
        capabilities=anthropic_profile(model_id),
        speed_tier=speed,
        cost_per_1k_tokens=cost,
        location="cloud",
        tags=["cloud", "anthropic"],
        is_local=False,
    )


ANTHROPIC_MODELS: list[ModelDescriptor] = [
    _anthropic_curated("claude-opus-5-6", "Claude Opus 5.6", 0.004, "medium"),
    _anthropic_curated("claude-sonnet-5-6", "Claude Sonnet 5.6", 0.002, "medium"),
    _anthropic_curated("claude-haiku-5-5", "Claude Haiku 5.5", 0.0001, "fast"),
    _anthropic_curated("claude-haiku-4-5", "Claude Haiku 4.5", 0.001, "fast", 200_000),
]


_MAX_LISTING_PAGES = 20


async def fetch_live_models(api_key: str | None, base_url: str) -> dict[str, int | None] | None:
    """Return ``{model_id: max_input_tokens}`` from ``GET /v1/models``, or None on failure.

    Follows ``has_more``/``last_id`` pagination: an account or gateway that
    caps the page size used to get a silently truncated model list.
    """
    if not api_key:
        return None
    headers = {"x-api-key": api_key, "anthropic-version": _ANTHROPIC_VERSION}
    models: dict[str, int | None] = {}
    params: dict = {"limit": 1000}
    for _ in range(_MAX_LISTING_PAGES):
        data = await get_json(f"{base_url}/v1/models", headers, params=params)
        if not isinstance(data, dict):
            # A failure on a later page still leaves a usable partial list.
            return models or None
        for m in data.get("data", []):
            if isinstance(m, dict) and "id" in m:
                models[m["id"]] = m.get("max_input_tokens")
        last_id = data.get("last_id")
        if not data.get("has_more") or not last_id:
            break
        params = {"limit": 1000, "after_id": last_id}
    return models


async def discover_anthropic_models(
    api_key: str | None, base_url: str = "https://api.anthropic.com"
) -> list[ModelDescriptor]:
    """Curated Claude catalog reconciled with the live listing (offline: curated as-is)."""
    live = await fetch_live_models(api_key, base_url)
    models = reconcile(
        ANTHROPIC_MODELS,
        live,
        "anthropic",
        accept=lambda mid: mid.lower().startswith("claude"),
        fallback_window=lambda _mid: 200000,
    )
    for m in models:
        if "live-discovered" in m.tags:
            m.capabilities = anthropic_profile(m.model_id)
    return models


def _stream_usage(usage: dict[str, Any]) -> dict[str, Any]:
    """The counts a stream reported, as ``StreamChunk.metadata``. Empty when it sent none."""
    if usage.get("input_tokens") is None:
        return {}
    return {
        "usage": {
            "prompt_tokens": usage["input_tokens"],
            "completion_tokens": usage.get("output_tokens") or 0,
            "cache_creation_tokens": usage.get("cache_creation_input_tokens") or 0,
            "cache_read_tokens": usage.get("cache_read_input_tokens") or 0,
        }
    }


class AnthropicProvider(ModelProvider):
    """Anthropic provider for Claude models."""

    # stream() accumulates tool_use blocks (input_json_delta) and emits a
    # final tool-call chunk — the tool loop may stream turns with tools.
    SUPPORTS_STREAMING_TOOL_CALLS = True

    def __init__(
        self, api_key: str | SecretStr | None = None, base_url: str = "https://api.anthropic.com"
    ) -> None:
        self._api_key = api_key or get_key("anthropic")
        if hasattr(self._api_key, "get_secret_value"):
            self._api_key = self._api_key.get_secret_value()
        self._base_url = base_url
        self.client: httpx.AsyncClient | None = None
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=1_000_000,
        )

    @property
    def provider_id(self) -> str:
        return "anthropic"

    def _raise_provider_error(self, exc: httpx.HTTPError, action: str) -> None:
        """Map an httpx failure to the right typed error.

        A 401/403 is a verdict about the key; a 429 is a rate limit whose
        ``Retry-After`` header (when present) should drive the retry delay
        instead of blind exponential backoff — see
        :class:`velune.providers.retrying.RetryingProvider`. Everything else
        is a generic :class:`InferenceError`.
        """
        raise_typed_http_error("Anthropic", exc, action)

    async def initialize(self) -> None:
        """Initialize HTTP client with Anthropic specific headers."""
        if not self._api_key:
            raise ProviderAuthenticationError(
                "Anthropic API key not found in configuration or environment"
            )
        if not self.client:
            headers = {
                "x-api-key": self._api_key,
                "anthropic-version": _ANTHROPIC_VERSION,
                # Enable prompt-caching beta. Harmless when no cache_control blocks
                # are present in the payload — activates automatically when they are.
                "anthropic-beta": "prompt-caching-2024-07-31",
                "content-type": "application/json",
            }
            self.client = httpx.AsyncClient(
                verify=ssl_context(), base_url=self._base_url, headers=headers, timeout=300.0
            )

    async def list_models(self) -> list[ModelDescriptor]:
        """List Claude models, reconciled with what the account can actually call."""
        await self.initialize()
        return await discover_anthropic_models(self._api_key, self._base_url)

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Perform Claude inference."""
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        try:
            payload = self._build_payload(request)

            response = await self.client.post("/v1/messages", json=payload)
            response.raise_for_status()
            data = response.json()
            latency = (time.perf_counter() - start) * 1000.0

            # Concatenate all text blocks and normalize tool_use blocks.
            text_parts: list[str] = []
            tool_calls: list[ToolCall] = []
            for block in data.get("content") or []:
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
                elif block.get("type") == "tool_use":
                    tool_calls.append(
                        ToolCall(
                            id=block.get("id", ""),
                            name=block.get("name", ""),
                            arguments=block.get("input") or {},
                        )
                    )
            content = "".join(text_parts)
            if data.get("stop_reason") == "refusal" and not content:
                content = _REFUSAL_TEXT

            # Record latency in health monitor if available
            self._record_latency_to_monitor(latency)

            usage = data.get("usage", {})
            return InferenceResponse(
                content=content,
                model_id=request.model_id,
                finish_reason=(
                    "tool_calls" if tool_calls else (data.get("stop_reason") or "end_turn")
                ),
                tokens_used=usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
                prompt_tokens=usage.get("input_tokens", 0),
                completion_tokens=usage.get("output_tokens", 0),
                latency_ms=latency,
                cache_creation_tokens=usage.get("cache_creation_input_tokens", 0),
                cache_read_tokens=usage.get("cache_read_input_tokens", 0),
                metadata={"raw_usage": usage},
                tool_calls=tool_calls or None,
                provider_state=_replay_state(data.get("content") or []) if tool_calls else None,
            )
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "completion")
            raise  # unreachable — _raise_provider_error always raises

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        """Perform streaming completion."""
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        first_token = True
        from velune.providers.adapters._toolcalls import AnthropicStreamToolAccumulator

        accumulator = AnthropicStreamToolAccumulator()
        usage: dict[str, Any] = {}
        blocks: dict[int, dict] = {}
        try:
            payload = self._build_payload(request)
            payload["stream"] = True

            async with self.client.stream("POST", "/v1/messages", json=payload) as response:
                if response.status_code >= 400:
                    await response.aread()  # so the typed error can say why
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        data_str = line[6:]
                        try:
                            data = json.loads(data_str)
                            d_type = data.get("type")
                            if d_type == "error":
                                detail = (data.get("error") or {}).get("type", "unknown error")
                                raise StreamInterruptedError(f"Anthropic stream failed: {detail}")
                            if d_type == "message_start":
                                usage.update((data.get("message") or {}).get("usage") or {})
                                # Thinking or a large tool call can stay silent for long.
                                yield StreamChunk(content="")
                            elif d_type == "content_block_start":
                                accumulator.on_block_start(
                                    data.get("index", 0), data.get("content_block", {})
                                )
                                blocks[data.get("index", 0)] = dict(data.get("content_block", {}))
                            elif d_type == "content_block_delta":
                                delta = data.get("delta", {})
                                block = blocks.setdefault(data.get("index", 0), {})
                                for key, kind in (
                                    ("text", "text_delta"),
                                    ("thinking", "thinking_delta"),
                                    ("signature", "signature_delta"),
                                ):
                                    if delta.get("type") == kind:
                                        block[key] = block.get(key, "") + delta.get(key, "")
                                if delta.get("type") == "input_json_delta":
                                    accumulator.on_input_json_delta(
                                        data.get("index", 0), delta.get("partial_json", "")
                                    )
                                    continue
                                # Record latency at first token
                                if first_token:
                                    latency = (time.perf_counter() - start) * 1000.0
                                    self._record_latency_to_monitor(latency)
                                    first_token = False
                                yield StreamChunk(
                                    content=delta.get("text", ""),
                                )
                            elif d_type == "message_delta":
                                usage.update(
                                    {k: v for k, v in (data.get("usage") or {}).items() if v}
                                )
                                if data.get("delta", {}).get("stop_reason") == "refusal":
                                    if not any(b.get("text") for b in blocks.values()):
                                        yield StreamChunk(content=_REFUSAL_TEXT)
                                yield StreamChunk(
                                    content="",
                                    finish_reason=data.get("delta", {}).get("stop_reason"),
                                    metadata=_stream_usage(usage),
                                )
                        except (json.JSONDecodeError, KeyError):
                            continue

            tool_calls = accumulator.finalize()
            if tool_calls:
                inputs = {call.id: call.arguments for call in tool_calls}
                content = [
                    {**b, "input": inputs.get(b.get("id"), {})}
                    if b.get("type") == "tool_use"
                    else b
                    for _, b in sorted(blocks.items())
                ]
                yield StreamChunk(
                    content="",
                    finish_reason="tool_calls",
                    metadata={"tool_calls": tool_calls, "provider_state": _replay_state(content)},
                )
        except httpx.HTTPError as e:
            self._raise_provider_error(e, "stream")
            raise  # unreachable — _raise_provider_error always raises

    def _build_payload(self, request: InferenceRequest) -> dict:
        """Build the Anthropic API payload for *request*.

        When the cache manager has pre-transformed the messages into
        cache_control block format (stored in metadata), use that directly.
        Otherwise fall back to plain string extraction.
        """
        from velune.context.cache.providers import ANTHROPIC_CACHE_PAYLOAD_KEY

        cache_payload = request.metadata.get(ANTHROPIC_CACHE_PAYLOAD_KEY)
        if cache_payload:
            system = cache_payload.get("system")
            messages = cache_payload["messages"]
        else:
            system, messages = translate_messages(request.messages)

        payload: dict = {
            "model": request.model_id,
            "max_tokens": request.max_tokens or 4096,
            "messages": messages,
        }
        if system:
            payload["system"] = system

        if _SAMPLING_MODEL.match(request.model_id):
            payload["temperature"] = request.temperature
            # Claude 4.x rejects temperature and top_p together at their
            # defaults, so top_p is sent only when explicitly narrowed.
            if request.top_p is not None and request.top_p < 1.0:
                payload["top_p"] = request.top_p

        if request.stop_sequences:
            payload["stop_sequences"] = request.stop_sequences
        if request.tools:
            payload["tools"] = [self._translate_tool(t) for t in request.tools]
            if request.tool_choice == "required":
                payload["tool_choice"] = {"type": "any"}
            elif request.tool_choice == "none":
                payload["tool_choice"] = {"type": "none"}
            elif isinstance(request.tool_choice, dict):
                name = request.tool_choice.get("function", {}).get("name")
                if name:
                    payload["tool_choice"] = {"type": "tool", "name": name}
        return payload

    @staticmethod
    def _translate_tool(tool: dict) -> dict:
        """OpenAI function-format tool definition → Anthropic tool definition."""
        fn = tool.get("function", tool)
        return {
            "name": fn.get("name", ""),
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        }

    @staticmethod
    def _translate_message(msg: dict) -> dict:
        """One OpenAI-normal-form message → Anthropic Messages API format.

        Velune's internal normal form is the OpenAI chat shape (see
        ``InferenceRequest``): assistant ``tool_calls`` become ``tool_use``
        content blocks and role ``tool`` results become user ``tool_result``
        blocks. Plain string messages pass through unchanged.
        """
        role = msg.get("role")
        state = msg.get("provider_state") or {}
        if role == "assistant" and state.get("provider") == "anthropic":
            return {"role": "assistant", "content": state["content"]}
        if role == "assistant" and msg.get("tool_calls"):
            blocks: list[dict] = []
            if msg.get("content"):
                blocks.append({"type": "text", "text": msg["content"]})
            for call in msg["tool_calls"]:
                fn = call.get("function", {}) or {}
                args_raw = fn.get("arguments", {})
                if isinstance(args_raw, str):
                    try:
                        args = json.loads(args_raw) if args_raw else {}
                    except json.JSONDecodeError:
                        args = {"_raw_arguments": args_raw}
                else:
                    args = args_raw or {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id", ""),
                        "name": fn.get("name", ""),
                        "input": args,
                    }
                )
            return {"role": "assistant", "content": blocks}
        if role == "tool":
            return {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": msg.get("tool_call_id", ""),
                        "content": str(msg.get("content", "")),
                        **({"is_error": True} if msg.get("is_error") else {}),
                    }
                ],
            }
        return {"role": role, "content": msg.get("content")}

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        raise NotImplementedError("Anthropic provider does not support embeddings.")

    def _record_latency_to_monitor(self, latency_ms: float) -> None:
        """Record latency to health monitor if available."""
        try:
            from velune.kernel.registry import get_container

            container = get_container()
            if container.has("runtime.provider_health_monitor"):
                monitor = container.get("runtime.provider_health_monitor")
                monitor.record_latency(self.provider_id, int(latency_ms))
        except (ImportError, AttributeError, KeyError):
            pass  # Health monitor not available, skip

    async def health_check(self) -> ProviderHealth:
        """Reachability and key check via the model listing (costs nothing)."""
        try:
            await self.initialize()
            assert self.client is not None
            resp = await self.client.get("/v1/models", params={"limit": 1})
            return ProviderHealth.HEALTHY if resp.status_code == 200 else ProviderHealth.DEGRADED
        except Exception:
            return ProviderHealth.UNAVAILABLE

    def get_capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def shutdown(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None
