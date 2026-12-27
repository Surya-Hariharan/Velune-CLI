"""Google Gemini provider adapter — Generative Language REST API."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from velune.core.errors.provider import ProviderAuthenticationError, StreamInterruptedError
from velune.core.tls import ssl_context
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk, ToolCall
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._http_errors import raise_typed_http_error
from velune.providers.adapters._live_catalog import get_json, reconcile
from velune.providers.base import ModelProvider
from velune.providers.keystore import get_key

_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

# Accepted by the API for a tool call made without a signature (a turn that
# came from another provider, or from before signatures existed).
_NO_SIGNATURE = "skip_thought_signature_validator"

_NON_CHAT_MARKERS = (
    "embedding", "aqa", "imagen", "tts", "image", "live", "audio", "robotics", "computer-use",
    "veo", "learnlm", "gemma",
)  # fmt: skip


def is_gemini_chat_model(model_id: str) -> bool:
    mid = model_id.lower()
    return mid.startswith("gemini") and not any(m in mid for m in _NON_CHAT_MARKERS)


def _gemini(
    model_id: str, name: str, window: int, level: CapabilityLevel, cost: float | None, speed: str
) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        display_name=name,
        provider_id="google",
        context_length=window,
        capabilities={
            "coding": level,
            "reasoning": level,
            "planning": level,
            "summarization": CapabilityLevel.EXPERT,
            "instruction_following": CapabilityLevel.EXPERT,
            "tool_use": level,
            "long_context": CapabilityLevel.EXPERT,
        },
        is_local=False,
        speed_tier=speed,
        cost_per_1k_tokens=cost,
        tags=["cloud", "google"],
    )


_MODELS = [
    _gemini("gemini-3.8-flash", "Gemini 3.8 Flash", 1048576, CapabilityLevel.EXPERT, None, "fast"),
    _gemini(
        "gemini-3.1-pro-preview",
        "Gemini 3.1 Pro (preview)",
        1048576,
        CapabilityLevel.EXPERT,
        None,
        "medium",
    ),
    _gemini(
        "gemini-3.5-flash-lite",
        "Gemini 3.5 Flash-Lite",
        1048576,
        CapabilityLevel.ADVANCED,
        None,
        "fast",
    ),
    _gemini("gemini-2.5-pro", "Gemini 2.5 Pro", 1048576, CapabilityLevel.EXPERT, 0.00125, "medium"),
    _gemini(
        "gemini-2.5-flash", "Gemini 2.5 Flash", 1048576, CapabilityLevel.ADVANCED, 0.0003, "fast"
    ),
]


async def fetch_live_models(api_key: str | None) -> dict[str, int | None] | None:
    """Return ``{model_id: inputTokenLimit}`` for models that support generateContent."""
    if not api_key:
        return None
    data = await get_json(
        f"{_BASE_URL}/models", {"x-goog-api-key": api_key}, params={"pageSize": 1000}
    )
    if not isinstance(data, dict):
        return None
    live: dict[str, int | None] = {}
    for m in data.get("models", []):
        if not isinstance(m, dict) or "generateContent" not in (
            m.get("supportedGenerationMethods") or []
        ):
            continue
        live[str(m.get("name", "")).removeprefix("models/")] = m.get("inputTokenLimit")
    live.pop("", None)
    return live


async def discover_gemini_models(api_key: str | None) -> list[ModelDescriptor]:
    """Curated Gemini catalog reconciled with the live listing (offline: curated as-is)."""
    return reconcile(
        _MODELS,
        await fetch_live_models(api_key),
        "google",
        accept=is_gemini_chat_model,
        fallback_window=lambda _mid: 1048576,
        is_strong=lambda mid: "pro" in mid.lower(),
    )


def _build_contents(messages: list[dict]) -> tuple[list[dict], str]:
    """Split messages into Gemini *contents* + system instruction text.

    Assistant ``tool_calls`` become ``functionCall`` parts (or, for a turn
    Gemini produced, its own parts unchanged so thought signatures survive);
    the results of one turn are grouped into one ``functionResponse`` content. Gemini's functionResponse
    needs the function *name*, not an id, so a running id→name map (built
    from each assistant turn's tool_calls) resolves the correlating name for
    the ``tool_call_id`` on each subsequent tool message.
    """
    system_parts: list[str] = []
    contents: list[dict] = []
    id_to_name: dict[str, str] = {}
    model_ids: set[str] = set()  # call ids Gemini itself assigned
    for msg in messages:
        role = msg.get("role", "user")
        text = msg.get("content") or ""
        if role == "system":
            system_parts.append(text)
        elif role == "assistant":
            state = msg.get("provider_state") or {}
            if state.get("provider") == "google":
                for tc in msg.get("tool_calls") or []:
                    id_to_name[tc.get("id", "")] = tc.get("function", {}).get("name", "")
                model_ids.update(
                    p["functionCall"]["id"]
                    for p in state["parts"]
                    if p.get("functionCall", {}).get("id")
                )
                contents.append({"role": "model", "parts": state["parts"]})
                continue
            parts: list[dict] = []
            if text:
                parts.append({"text": text})
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {}) or {}
                args_raw = fn.get("arguments", "")
                if isinstance(args_raw, dict):
                    args = args_raw
                else:
                    try:
                        args = json.loads(args_raw) if args_raw else {}
                    except json.JSONDecodeError:
                        args = {}
                name = fn.get("name", "")
                id_to_name[tc.get("id", "")] = name
                part = {"functionCall": {"name": name, "args": args}}
                if not any("functionCall" in p for p in parts):
                    part["thoughtSignature"] = _NO_SIGNATURE
                parts.append(part)
            contents.append({"role": "model", "parts": parts or [{"text": ""}]})
        elif role == "tool":
            call_id = msg.get("tool_call_id", "")
            result: dict[str, Any] = {
                "name": id_to_name.get(call_id, ""),
                "response": {"content": text},
            }
            if call_id in model_ids:
                result["id"] = call_id
            part = {"functionResponse": result}
            if contents and "functionResponse" in contents[-1]["parts"][0]:
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
        else:
            contents.append({"role": "user", "parts": [{"text": text}]})
    return contents, "\n".join(system_parts)


def _to_gemini_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Convert OpenAI function-format tool definitions to Gemini's shape."""
    if not tools:
        return None
    declarations = []
    for t in tools:
        fn = t.get("function", t)
        declaration: dict[str, Any] = {
            "name": fn.get("name", ""),
            "description": fn.get("description", ""),
        }
        parameters = fn.get("parameters") or {}
        # A function with no parameters is declared by *omitting* ``parameters``
        # (it is optional in the API). An OBJECT schema with an empty
        # ``properties`` is the shape Gemini is known to reject, and one rejected
        # tool fails the whole request. Tools that do take parameters are
        # unchanged.
        if parameters.get("properties"):
            declaration["parameters"] = parameters
        declarations.append(declaration)
    return [{"functionDeclarations": declarations}] if declarations else None


def _to_gemini_tool_config(tool_choice: str | dict[str, Any] | None) -> dict[str, Any] | None:
    """Convert an OpenAI-style ``tool_choice`` to Gemini's ``toolConfig``."""
    if tool_choice is None or tool_choice == "auto":
        return None
    if tool_choice == "none":
        return {"functionCallingConfig": {"mode": "NONE"}}
    if tool_choice == "required":
        return {"functionCallingConfig": {"mode": "ANY"}}
    if isinstance(tool_choice, dict):
        name = (tool_choice.get("function") or {}).get("name")
        if name:
            return {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": [name]}}
    return None


def _parse_gemini_tool_calls(parts: list[dict[str, Any]]) -> list[ToolCall] | None:
    """Extract ``functionCall`` parts into normalized ToolCalls (older models send no id)."""
    calls = [
        ToolCall(
            id=p["functionCall"].get("id") or f"call_{uuid.uuid4().hex[:12]}",
            name=p["functionCall"].get("name", ""),
            arguments=p["functionCall"].get("args") or {},
        )
        for p in parts
        if "functionCall" in p
    ]
    return calls or None


def _visible_text(parts: list[dict[str, Any]]) -> str:
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _gemini_usage(usage: dict[str, Any]) -> dict[str, int]:
    """Gemini's counts under Velune's names. Thinking is billed as output."""
    return {
        "prompt_tokens": usage.get("promptTokenCount") or 0,
        "completion_tokens": (usage.get("candidatesTokenCount") or 0)
        + (usage.get("thoughtsTokenCount") or 0),
    }


class GoogleProvider(ModelProvider):
    """Google Gemini provider using the Generative Language REST API."""

    # Gemini's SSE stream emits a whole functionCall part per chunk (not
    # fragmented like OpenAI's delta.tool_calls), so accumulation across the
    # stream and a final metadata["tool_calls"] chunk is straightforward.
    SUPPORTS_STREAMING_TOOL_CALLS = True
    # The stream can stay silent while a model thinks.
    FIRST_CHUNK_TIMEOUT_S = 180.0

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or get_key("google")
        self.client: httpx.AsyncClient | None = None
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=2097152,
        )

    def _convert_messages(self, request: InferenceRequest) -> dict:
        """Build the full Gemini REST payload from an InferenceRequest."""
        contents, system_text = _build_contents(request.messages)
        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "topP": request.top_p,
                **({"maxOutputTokens": request.max_tokens} if request.max_tokens else {}),
                **({"stopSequences": request.stop_sequences} if request.stop_sequences else {}),
            },
        }
        if system_text:
            payload["systemInstruction"] = {"parts": [{"text": system_text}]}
        gemini_tools = _to_gemini_tools(request.tools)
        if gemini_tools:
            payload["tools"] = gemini_tools
            tool_config = _to_gemini_tool_config(request.tool_choice)
            if tool_config:
                payload["toolConfig"] = tool_config
        return payload

    @property
    def provider_id(self) -> str:
        return "google"

    async def initialize(self) -> None:
        if not self._api_key:
            raise ProviderAuthenticationError(
                "Google API key not found — set GOOGLE_API_KEY or run: velune provider add google"
            )
        if not self.client:
            # Authenticate via header, not a ?key= query param. httpx includes the
            # request URL in its exception text, and those exceptions are wrapped
            # into InferenceError messages that get logged and surfaced — a key in
            # the URL leaks everywhere an error does.
            self.client = httpx.AsyncClient(
                verify=ssl_context(),
                base_url=_BASE_URL,
                timeout=300.0,
                headers={"x-goog-api-key": self._api_key or ""},
            )

    async def list_models(self) -> list[ModelDescriptor]:
        return await discover_gemini_models(self._api_key)

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        payload = self._convert_messages(request)

        try:
            url = f"/models/{request.model_id}:generateContent"
            resp = await self.client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            latency = (time.perf_counter() - start) * 1000.0

            candidate = data.get("candidates", [{}])[0]
            parts = candidate.get("content", {}).get("parts", [])
            text = _visible_text(parts)
            usage = data.get("usageMetadata", {})
            tool_calls = _parse_gemini_tool_calls(parts)
            return InferenceResponse(
                content=text,
                model_id=request.model_id,
                finish_reason=(
                    "tool_calls"
                    if tool_calls
                    else (candidate.get("finishReason") or "STOP").lower()
                ),
                tokens_used=usage.get("totalTokenCount", 0),
                prompt_tokens=_gemini_usage(usage)["prompt_tokens"],
                completion_tokens=_gemini_usage(usage)["completion_tokens"],
                latency_ms=latency,
                tool_calls=tool_calls,
                provider_state={"provider": "google", "parts": parts} if tool_calls else None,
            )
        except httpx.HTTPError as e:
            raise_typed_http_error("google", e, "completion")

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        await self.initialize()
        assert self.client is not None
        payload = self._convert_messages(request)

        try:
            url = f"/models/{request.model_id}:streamGenerateContent"
            params = {"alt": "sse"}
            collected_calls: list[ToolCall] = []
            collected_parts: list[dict] = []
            async with self.client.stream("POST", url, json=payload, params=params) as resp:
                if resp.status_code >= 400:
                    await resp.aread()  # so the typed error can say why
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        data = json.loads(line[6:])
                        if data.get("error"):
                            raise StreamInterruptedError(
                                f"google stream failed: {data['error'].get('status', 'error')}"
                            )
                        candidate = data.get("candidates", [{}])[0]
                        parts = candidate.get("content", {}).get("parts", [])
                        text = _visible_text(parts)
                        collected_parts.extend(parts)
                        new_calls = _parse_gemini_tool_calls(parts)
                        if new_calls:
                            collected_calls.extend(new_calls)
                        finish = candidate.get("finishReason")
                        usage = data.get("usageMetadata")
                        yield StreamChunk(
                            content=text,
                            finish_reason=finish.lower() if finish else None,
                            metadata={"usage": _gemini_usage(usage)} if usage else {},
                        )
                    except (json.JSONDecodeError, IndexError):
                        continue

            if collected_calls:
                yield StreamChunk(
                    content="",
                    finish_reason="tool_calls",
                    metadata={
                        "tool_calls": collected_calls,
                        "provider_state": {"provider": "google", "parts": collected_parts},
                    },
                )
        except httpx.HTTPError as e:
            raise_typed_http_error("google", e, "stream")

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        raise NotImplementedError("GoogleProvider does not support embeddings via this adapter.")

    async def health_check(self) -> ProviderHealth:
        try:
            await self.initialize()
            assert self.client is not None
            resp = await self.client.get("/models")
            return ProviderHealth.HEALTHY if resp.status_code == 200 else ProviderHealth.DEGRADED
        except Exception:
            return ProviderHealth.UNAVAILABLE

    def get_capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def shutdown(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None
