"""Ollama provider adapter implementation."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any, NoReturn

import httpx

from velune.core.errors.provider import (
    InferenceError,
    ProviderConnectionError,
    StreamInterruptedError,
)
from velune.core.tls import ssl_context
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.adapters._http_errors import _error_detail, raise_typed_http_error
from velune.providers.adapters._local_output import (
    ReplyCleaner,
    drop_empty_arguments,
    restore_line_breaks,
)
from velune.providers.adapters._messages import openai_messages
from velune.providers.adapters._toolcalls import parse_ollama_tool_calls
from velune.providers.base import ModelProvider
from velune.providers.ollama_context import context_window

logger = logging.getLogger("velune.providers.adapters.ollama")


def ollama_messages(messages: list[dict]) -> list[dict]:
    """*messages* in Ollama's chat format (input is not mutated).

    The tool loop records assistant tool calls in the OpenAI shape, where
    ``function.arguments`` is a JSON *string*. Ollama's ``/api/chat`` requires an
    object there and rejects the whole request ("Value looks like object, but
    can't find closing '}' symbol"), so every turn after a tool ran failed.
    """
    out = openai_messages(messages)
    # Ollama matches a result to its call by the tool's name, not by an id.
    names = {
        c.get("id"): c.get("function", {}).get("name")
        for m in out
        for c in m.get("tool_calls") or []
    }
    out = [
        {**m, "tool_name": names[m.get("tool_call_id")]}
        if m.get("role") == "tool" and names.get(m.get("tool_call_id"))
        else m
        for m in out
    ]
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


# The system prompt describes Velune's tools; a model that cannot call them would
# otherwise invent file contents and pretend it ran something.
_NO_TOOLS_NOTE = (
    "You have no tools in this chat: you cannot read or change files or run commands, "
    "whatever was said above. If a request needs that, say so and ask the user to paste "
    "the content or to switch to a model with tool support. Never invent file contents."
)


def _stream_usage(data: dict[str, Any]) -> dict[str, Any]:
    """Token counts from Ollama's final stream line, as ``StreamChunk.metadata``."""
    if not data.get("done") or data.get("prompt_eval_count") is None:
        return {}
    return {
        "usage": {
            "prompt_tokens": data["prompt_eval_count"],
            "completion_tokens": data.get("eval_count") or 0,
        }
    }


class OllamaProvider(ModelProvider):
    """Ollama provider for local models."""

    # stream() surfaces message.tool_calls on a final tool-call chunk.
    SUPPORTS_STREAMING_TOOL_CALLS = True

    #: The first request may load many GB from disk before any token. Giving up sooner cancels
    #: the load, and a retry would start it again from zero.
    FIRST_CHUNK_TIMEOUT_S = 300.0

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
        # Models whose prompt already opens the think block: their replies contain
        # only the closing tag, so the thinking cannot be told from the answer
        # until it ends. Learned from the first such reply.
        self._prefilled_think_models: set[str] = set()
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
            self.client = httpx.AsyncClient(
                verify=ssl_context(), base_url=self._base_url, timeout=300.0
            )

    async def authenticate(self) -> None:
        """Ollama is local and unauthenticated."""

    async def reconnect(self) -> None:
        """Attempt to re-establish connection."""
        await self.shutdown()
        await self.initialize()

    async def context_window(self, model_id: str) -> int | None:
        """The window *model_id* runs with, also sent as ``num_ctx`` (None if unknown)."""
        await self.initialize()
        assert self.client is not None
        return await context_window(self.client, self._base_url, model_id)

    async def list_models(self) -> list[ModelDescriptor]:
        """Fetch models from the active Ollama endpoint, each with the window it runs with."""
        await self.initialize()
        assert self.client is not None
        try:
            response = await self.client.get("/api/tags")
            response.raise_for_status()
            data = response.json()

            descriptors: list[ModelDescriptor] = []
            for item in data.get("models", []):
                model_name = item["name"]
                ctx_len = (
                    await context_window(
                        self.client, self._base_url, model_name, item.get("size"), refresh=True
                    )
                    or 8192
                )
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

    def _chat_payload(
        self,
        request: InferenceRequest,
        *,
        stream: bool,
        num_ctx: int | None = None,
        with_tools: bool = True,
    ) -> dict:
        options: dict = {
            "temperature": request.temperature,
            "num_predict": request.max_tokens,
            "top_p": request.top_p,
        }
        if num_ctx:  # otherwise Ollama uses its small default and drops the rest
            options["num_ctx"] = num_ctx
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
        if request.tools:
            if with_tools and request.model_id not in self._no_tool_models:
                payload["tools"] = request.tools
                if num_ctx and request.max_tokens:  # no limit stays no limit
                    options["num_predict"] = self._reply_room(payload, num_ctx, request.max_tokens)
            else:
                payload["messages"] = [*payload["messages"]]
                payload["messages"].insert(-1, {"role": "system", "content": _NO_TOOLS_NOTE})
        return payload

    @staticmethod
    def _reply_room(payload: dict, num_ctx: int, asked: int) -> int:
        """How long a reply with tools may get: what the window has left.

        A whole file travels inside one tool call, together with the model's
        thinking. The chat budget's quarter of a small window cut it off, and
        a call that is cut off writes nothing.
        """
        sent = json.dumps([payload["messages"], payload["tools"]], ensure_ascii=False)
        # About 3 characters a token: on the high side, so the prompt is never pushed out.
        return max(asked, num_ctx - len(sent) // 3)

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

    @staticmethod
    def _raise_chat_error(exc: httpx.HTTPStatusError, model_id: str) -> NoReturn:
        """A 5xx is Ollama failing to run the model, never the model refusing tools.

        As a plain ``InferenceError`` it made the chat drop tools for the rest of
        the session, so one "not enough memory" ended all file editing.
        """
        if exc.response.status_code >= 500:
            raise ProviderConnectionError(
                f"Ollama could not run {model_id}: {_error_detail(exc) or exc}"
            ) from exc
        raise_typed_http_error("Ollama", exc, f"chat with {model_id}")

    @staticmethod
    def _call_was_dropped(payload: dict, done: dict) -> bool:
        """True if a reply that came back empty was really a call Ollama discarded.

        Ollama removes a tool call it cannot match to an offered tool without
        reporting it, so the model wrote something but nothing arrives. Asking
        once more without tools gets the user an answer instead of a blank.
        """
        return (
            "tools" in payload
            and done.get("done_reason") == "stop"
            and (done.get("eval_count") or 0) > 1  # 1 = the model only wrote its end token
        )

    def _cleaner(self, payload: dict) -> ReplyCleaner:
        return ReplyCleaner(
            payload.get("tools"),
            starts_in_thinking=payload["model"] in self._prefilled_think_models,
        )

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Synchronous chat inference."""
        await self.initialize()
        assert self.client is not None
        start = time.perf_counter()
        num_ctx = await self.context_window(request.model_id)
        with_tools = True
        for attempt in range(2):
            payload = self._chat_payload(
                request, stream=False, num_ctx=num_ctx, with_tools=with_tools
            )
            try:
                response = await self.client.post("/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
                message = data.get("message", {})
                if (
                    attempt == 0
                    and not any(message.get(k) for k in ("content", "thinking", "tool_calls"))
                    and self._call_was_dropped(payload, data)
                ):
                    with_tools = False
                    continue
                break
            except ValueError as e:
                raise InferenceError(f"Ollama returned an unreadable response: {e}") from e
            except httpx.HTTPStatusError as e:
                if attempt == 0 and self._learn_no_tools(payload, e):
                    continue
                self._raise_chat_error(e, request.model_id)
            except httpx.HTTPError as e:
                raise InferenceError(f"Ollama inference failed: {e}") from e
        latency = (time.perf_counter() - start) * 1000.0

        if latency > 30000.0:
            logger.warning(
                "Slow inference on %s (%.1fs). Consider a smaller model for your hardware.",
                request.model_id,
                latency / 1000.0,
            )

        tool_calls = parse_ollama_tool_calls(message)
        cleaner = self._cleaner(payload)
        content = cleaner.feed(message.get("content") or "")
        content += cleaner.finish(parse_calls=not tool_calls)
        if cleaner.orphan_think_close:
            self._prefilled_think_models.add(request.model_id)
        tool_calls = tool_calls or cleaner.calls or None
        drop_empty_arguments(tool_calls or [], request.tools)
        restore_line_breaks(tool_calls or [])
        return InferenceResponse(
            content=content,
            model_id=request.model_id,
            finish_reason="tool_calls" if tool_calls else data.get("done_reason", "stop"),
            tokens_used=data.get("eval_count", 0) + data.get("prompt_eval_count", 0),
            prompt_tokens=data.get("prompt_eval_count", 0),
            completion_tokens=data.get("eval_count", 0),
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
        num_ctx = await self.context_window(request.model_id)
        with_tools = True
        for attempt in range(2):
            payload = self._chat_payload(
                request, stream=True, num_ctx=num_ctx, with_tools=with_tools
            )
            try:
                async with self.client.stream("POST", "/api/chat", json=payload) as response:
                    if response.is_error:
                        await response.aread()  # so the error carries Ollama's message
                    response.raise_for_status()
                    # Calls, thinking and end tokens a model wrote into its text
                    # are taken out here; text that may still turn out to be
                    # one is held back until that is decided.
                    cleaner = self._cleaner(payload)
                    finished = False
                    empty = True
                    dropped = False
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if data.get("error"):  # the model crashed part-way through
                            raise StreamInterruptedError(
                                f"Ollama stopped while answering: {str(data['error'])[:300]}"
                            )
                        if "message" not in data:
                            continue
                        calls = parse_ollama_tool_calls(data["message"])
                        if calls:
                            pending_tool_calls.extend(calls)
                        if any(data["message"].get(k) for k in ("content", "thinking")) or calls:
                            empty = False
                        content = cleaner.feed(data["message"].get("content") or "")
                        if data.get("done") and not finished:
                            finished = True
                            if attempt == 0 and empty and self._call_was_dropped(payload, data):
                                dropped = True
                                break
                            content += cleaner.finish(parse_calls=not pending_tool_calls)
                        yield StreamChunk(
                            content=content,
                            finish_reason=data.get("done_reason"),
                            metadata=_stream_usage(data),
                        )
                    if not finished:  # cut off before the final "done" line: run nothing
                        rest = cleaner.finish(parse_calls=False)
                        if rest:
                            yield StreamChunk(content=rest)
                    pending_tool_calls.extend(cleaner.calls)
                    if cleaner.orphan_think_close:
                        self._prefilled_think_models.add(request.model_id)
                if dropped:
                    with_tools = False
                    continue
                break
            except httpx.HTTPStatusError as e:
                # A rejected request fails before anything is yielded, so a
                # resend without tools cannot repeat output.
                if attempt == 0 and self._learn_no_tools(payload, e):
                    continue
                self._raise_chat_error(e, request.model_id)
            except httpx.HTTPError as e:
                raise InferenceError(f"Ollama streaming failed: {e}") from e

        if pending_tool_calls:
            drop_empty_arguments(pending_tool_calls, request.tools)
            restore_line_breaks(pending_tool_calls)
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

    async def unload(self, model_id: str) -> None:
        """Ask Ollama to free the memory of *model_id*. Does nothing if it is not loaded."""
        await self.initialize()
        assert self.client is not None
        try:
            await self.client.post("/api/generate", json={"model": model_id, "keep_alive": 0})
        except httpx.HTTPError as e:
            logger.debug("Could not unload %s: %s", model_id, e)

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
