"""Ollama provider adapter implementation."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._http_errors import _error_detail, raise_typed_http_error
from velune.providers.adapters._messages import openai_messages
from velune.providers.adapters._toolcalls import (
    _TEXT_CALL_OPENERS,
    parse_ollama_tool_calls,
    parse_text_tool_calls,
    text_call_may_start,
)
from velune.providers.base import ModelProvider

logger = logging.getLogger("velune.providers.adapters.ollama")


def ollama_messages(messages: list[dict]) -> list[dict]:
    """*messages* in Ollama's chat format (input is not mutated).

    The tool loop records assistant tool calls in the OpenAI shape, where
    ``function.arguments`` is a JSON *string*. Ollama's ``/api/chat`` requires an
    object there and rejects the whole request ("Value looks like object, but
    can't find closing '}' symbol"), so every turn after a tool ran failed.
    """
    out = openai_messages(messages)
    if not any(m.get("tool_calls") for m in out):
        return out
    converted = []
    for message in out:
        calls = message.get("tool_calls")
        if not calls:
            converted.append(message)
            continue
        fixed = []
        for call in calls:
            fn = dict(call.get("function") or {})
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    parsed = json.loads(args) if args.strip() else {}
                except ValueError:
                    parsed = {"_raw_arguments": args}
                fn["arguments"] = parsed if isinstance(parsed, dict) else {"value": parsed}
            fixed.append({**call, "function": fn})
        converted.append({**message, "tool_calls": fixed})
    return converted


# Ollama's 400 for a model without tool support ("<model> does not support tools").
_NO_TOOLS_ERROR = "does not support tools"


class OllamaProvider(ModelProvider):
    """Ollama provider for local models."""

    # stream() surfaces message.tool_calls on a final tool-call chunk.
    SUPPORTS_STREAMING_TOOL_CALLS = True

    def __init__(self, base_url: str | None = None) -> None:
        # With no explicit URL, use the shared resolver (config override,
        # OLLAMA_HOST, default) so chat talks to the same daemon that discovery,
        # validation and the liveness probe check.
        if base_url is None:
            from velune.providers.endpoints import ollama_base_url

            base_url = ollama_base_url()
        self._base_url = base_url
        self.client: httpx.AsyncClient | None = None
        # Models Ollama said cannot take tool definitions (completion-only, e.g.
        # phi3). Their requests are sent without tools instead of failing.
        self._no_tool_models: set[str] = set()
        self._capabilities = ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=True,
            max_context_window=8192,
        )

    @property
    def provider_id(self) -> str:
        return "ollama"

    async def initialize(self) -> None:
        """Initialize the async client."""
        if not self.client:
            self.client = httpx.AsyncClient(base_url=self._base_url, timeout=300.0)

    async def authenticate(self) -> None:
        """Ollama is local and unauthenticated."""
        pass

    async def reconnect(self) -> None:
        """Attempt to re-establish connection."""
        await self.shutdown()
        await self.initialize()

    async def _get_model_context_length(self, model_name: str) -> int:
        """Query /api/show for the model's actual context window size.

        Ollama's ``/api/show`` returns a ``parameters`` string that may contain
        a line like ``num_ctx                        131072``.  We parse that to
        get the real context length instead of hard-coding 8192.

        Falls back to 8 192 if the endpoint is unreachable, the model is not
        loaded, or the field is absent.
        """
        assert self.client is not None
        try:
            resp = await self.client.post("/api/show", json={"name": model_name})
            if resp.status_code != 200:
                return 8192
            data = resp.json()
            # ``parameters`` is a newline-delimited string of key-value pairs
            params_str: str = data.get("parameters", "")
            for line in params_str.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].lower() == "num_ctx":
                    try:
                        return int(parts[1])
                    except ValueError:
                        pass
            # Fallback: check model_info dict returned by newer Ollama builds
            model_info: dict = data.get("model_info", {})
            for key, value in model_info.items():
                if "context" in key.lower() and isinstance(value, int) and value > 0:
                    return value
        except Exception as exc:
            logger.debug("Could not fetch context length for %s: %s", model_name, exc)
        return 8192

    async def list_models(self) -> list[ModelDescriptor]:
        """Fetch models from active Ollama endpoint with accurate context lengths.

        Queries ``/api/show`` for each model to populate the real ``num_ctx``
        value instead of defaulting every model to 8 192 tokens.
        """
        await self.initialize()
        assert self.client is not None
        try:
            response = await self.client.get("/api/tags")
            response.raise_for_status()
            data = response.json()

            descriptors: list[ModelDescriptor] = []
            for item in data.get("models", []):
                model_name = item["name"]
                ctx_len = await self._get_model_context_length(model_name)
                descriptors.append(
                    ModelDescriptor(
                        model_id=model_name,
                        display_name=model_name,
                        provider_id="ollama",
                        context_length=ctx_len,
                        capabilities={
                            "coding": CapabilityLevel.INTERMEDIATE,
                            "reasoning": CapabilityLevel.INTERMEDIATE,
                            "planning": CapabilityLevel.BASIC,
                            "summarization": CapabilityLevel.INTERMEDIATE,
                            "embedding": CapabilityLevel.INTERMEDIATE,
                            "instruction_following": CapabilityLevel.INTERMEDIATE,
                            "multimodal": CapabilityLevel.NONE,
                            "tool_use": CapabilityLevel.BASIC,
                            "long_context": (
                                CapabilityLevel.INTERMEDIATE
                                if ctx_len > 32768
                                else CapabilityLevel.NONE
                            ),
                        },
                        is_local=True,
                    )
                )
            return descriptors
        except httpx.HTTPError as e:
            raise ProviderConnectionError(f"Failed to fetch models from Ollama: {e}")

    def _chat_payload(self, request: InferenceRequest, *, stream: bool) -> dict:
        options: dict = {
            "temperature": request.temperature,
            "num_predict": request.max_tokens,
            "top_p": request.top_p,
        }
        if request.stop_sequences:
            options["stop"] = request.stop_sequences
        payload: dict = {
            "model": request.model_id,
            "messages": ollama_messages(request.messages),
            "stream": stream,
            "options": options,
        }
        # Ollama (>=0.3) accepts OpenAI-format tool definitions natively, but
        # only for models whose template supports them.
        if request.tools and request.model_id not in self._no_tool_models:
            payload["tools"] = request.tools
        return payload

    def _learn_no_tools(self, payload: dict, exc: httpx.HTTPStatusError) -> bool:
        """True if Ollama rejected *payload* only because the model has no tool support.

        The model is remembered, so the caller can resend once without tools: a
        completion-only model then still answers (it just cannot call tools),
        instead of every turn failing with HTTP 400.
        """
        if "tools" not in payload or exc.response.status_code != 400:
            return False
        if _NO_TOOLS_ERROR not in _error_detail(exc):
            return False
        self._no_tool_models.add(payload["model"])
        logger.info("%s does not support tool calling; continuing without tools.", payload["model"])
        return True

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Synchronous chat inference."""
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        for attempt in range(2):
            payload = self._chat_payload(request, stream=False)
            try:
                response = await self.client.post("/api/chat", json=payload)
                response.raise_for_status()
                break
            except httpx.HTTPStatusError as e:
                if attempt == 0 and self._learn_no_tools(payload, e):
                    continue
                raise_typed_http_error("Ollama", e, f"chat with {request.model_id}")
            except httpx.HTTPError as e:
                raise InferenceError(f"Ollama inference failed: {e}") from e
        try:
            data = response.json()
        except ValueError as e:
            raise InferenceError(f"Ollama returned an unreadable response: {e}") from e
        latency = (time.perf_counter() - start) * 1000.0

        if latency > 30000.0:
            logger.warning(
                "Slow inference on %s (%.1fs). Consider a smaller model for your hardware.",
                request.model_id,
                latency / 1000.0,
            )

        message = data.get("message", {})
        content = message.get("content") or ""
        tool_calls = parse_ollama_tool_calls(message)
        if not tool_calls and "tools" in payload:
            written = parse_text_tool_calls(content, request.tools)
            if written:
                tool_calls, content = written
        return InferenceResponse(
            content=content,
            model_id=request.model_id,
            finish_reason="tool_calls" if tool_calls else data.get("done_reason", "stop"),
            tokens_used=data.get("eval_count", 0) + data.get("prompt_eval_count", 0),
            latency_ms=latency,
            tool_calls=tool_calls,
        )

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        """Streaming chat completion."""
        await self.initialize()
        assert self.client is not None
        # Ollama streams tool calls as complete objects on a message,
        # not as fragments — collect them and emit one final chunk.
        pending_tool_calls = []
        for attempt in range(2):
            payload = self._chat_payload(request, stream=True)
            try:
                async with self.client.stream("POST", "/api/chat", json=payload) as response:
                    if response.is_error:
                        await response.aread()  # so the error carries Ollama's message
                    response.raise_for_status()
                    # A model may write a tool call into its text (see
                    # parse_text_tool_calls). Text from a possible start of one
                    # is held back until the reply ends, so raw call JSON is not
                    # shown; anything that is not a call is released then.
                    watch = "tools" in payload
                    held = ""
                    holding = False
                    # Text already released on the current line: an opener after
                    # it is mid-line (part of the answer), not a call.
                    line_out = ""
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if "message" not in data:
                            continue
                        calls = parse_ollama_tool_calls(data["message"])
                        if calls:
                            pending_tool_calls.extend(calls)
                        content = data["message"].get("content") or ""
                        if watch:
                            held += content
                            content = ""
                            if not holding:
                                idx = text_call_may_start(line_out + held) - len(line_out)
                                if idx >= 0:
                                    content, held, holding = held[:idx], held[idx:], True
                                else:
                                    # Keep a partial opener ("<tool", "``") split
                                    # across chunks; release everything else.
                                    cut = held.rfind("\n") + 1
                                    tail = (held[cut:] if cut else line_out + held).lstrip()
                                    if tail and any(o.startswith(tail) for o in _TEXT_CALL_OPENERS):
                                        content, held = held[:cut], held[cut:]
                                    else:
                                        content, held = held, ""
                                released = line_out + content
                                line_out = released[released.rfind("\n") + 1 :]
                            if data.get("done") and held:
                                written = (
                                    None
                                    if pending_tool_calls
                                    else parse_text_tool_calls(held, request.tools)
                                )
                                if written:
                                    pending_tool_calls.extend(written[0])
                                    content += written[1]
                                else:
                                    content += held
                                held = ""
                        yield StreamChunk(content=content, finish_reason=data.get("done_reason"))
                    if held:  # the stream ended without its final "done" line
                        yield StreamChunk(content=held)
                break
            except httpx.HTTPStatusError as e:
                # A rejected request fails before anything is yielded, so a
                # resend without tools cannot repeat output.
                if attempt == 0 and self._learn_no_tools(payload, e):
                    continue
                raise_typed_http_error("Ollama", e, f"chat with {request.model_id}")
            except httpx.HTTPError as e:
                raise InferenceError(f"Ollama streaming failed: {e}") from e

        if pending_tool_calls:
            yield StreamChunk(
                content="",
                finish_reason="tool_calls",
                metadata={"tool_calls": pending_tool_calls},
            )

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        """Batch embedding generation."""
        await self.initialize()
        assert self.client is not None
        embeddings: list[list[float]] = []
        try:
            for text in texts:
                resp = await self.client.post(
                    "/api/embeddings", json={"model": model_id, "prompt": text}
                )
                resp.raise_for_status()
                embeddings.append(resp.json()["embedding"])
            return embeddings
        except httpx.HTTPError as e:
            raise InferenceError(f"Ollama embedding failed: {e}")

    async def health_check(self) -> ProviderHealth:
        """Pings Ollama core endpoint and checks process if unreachable."""
        await self.initialize()
        assert self.client is not None
        try:
            resp = await self.client.get("/")
            if resp.status_code == 200:
                return ProviderHealth.HEALTHY
            return ProviderHealth.DEGRADED
        except Exception:
            # Fallback to checking if the process is running locally
            if "localhost" in self._base_url or "127.0.0.1" in self._base_url:
                import psutil

                try:
                    for proc in psutil.process_iter(["name"]):
                        if proc.info["name"] and "ollama" in proc.info["name"].lower():
                            logger.error("Ollama service is stopped. Please run `ollama serve`.")
                            return ProviderHealth.OFFLINE
                except Exception:
                    pass
            return ProviderHealth.UNAVAILABLE

    def get_capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def shutdown(self) -> None:
        """Close connection pools."""
        if self.client:
            await self.client.aclose()
            self.client = None
