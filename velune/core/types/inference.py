"""Core inference type definitions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    """A single tool invocation requested by the model.

    Normalized across providers to the OpenAI shape: ``arguments`` is always a
    parsed dict (adapters are responsible for JSON-decoding string arguments
    and for synthesizing an ``id`` when the provider does not supply one).
    """

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class InferenceRequest(BaseModel):
    """Request for model inference.

    ``messages`` uses the OpenAI chat wire format as Velune's internal normal
    form. Plain turns are ``{"role", "content"}``; tool-calling turns may add
    ``tool_calls`` (assistant) or ``tool_call_id`` (role ``tool``). Adapters
    for non-OpenAI providers translate at the wire boundary.
    """

    model_id: str
    # dict[str, Any] (not dict[str, str]) so assistant tool_calls entries and
    # tool-result messages are representable. Plain string-only messages
    # remain valid — fully backward-compatible.
    messages: list[dict[str, Any]]
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int | None = None
    top_p: float = Field(default=1.0, ge=0.0, le=1.0)
    stop_sequences: list[str] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Cache hints: maps message index → cache type string.
    # -1 = system message, 0+ = non-system messages[index].
    # None means no caching requested (default, fully backward-compatible).
    cache_hints: dict[int, str] | None = None
    # Tool definitions in OpenAI function format:
    #   {"type": "function", "function": {"name", "description", "parameters"}}
    # None (default) means tool calling is not requested — providers that do
    # not support it never see the field, so this is backward-compatible.
    tools: list[dict[str, Any]] | None = None
    # "auto" | "none" | "required" | {"type": "function", "function": {"name": ...}}
    tool_choice: str | dict[str, Any] | None = None


class StreamChunk(BaseModel):
    """A chunk of streamed inference response."""

    content: str
    finish_reason: str | None = None
    # "tool_calls": finished calls. "usage": the provider's token counts, under the names
    # InferenceResponse gives them (prompt_tokens, completion_tokens, cache_*_tokens).
    # "provider_state": see InferenceResponse.provider_state.
    metadata: dict[str, Any] = Field(default_factory=dict)


class InferenceResponse(BaseModel):
    """Response from model inference."""

    content: str
    model_id: str
    finish_reason: str
    tokens_used: int
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Cache token counts — populated by providers that support prompt caching.
    # Defaults to 0 for all providers that do not support caching (backward-compatible).
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    # Tool calls requested by the model. None when the turn is plain text or
    # the provider/adapters do not support tool calling (backward-compatible).
    # When set, ``finish_reason`` is normalized to "tool_calls".
    tool_calls: list[ToolCall] | None = None
    # Opaque data one provider needs back on the next request of a tool turn
    # (thinking blocks, thought signatures, reasoning items). Keyed by
    # "provider"; every other adapter ignores it.
    provider_state: dict[str, Any] | None = None


@dataclass
class UsageTally:
    """Tokens and time spent on one or more model requests.

    ``input_tokens`` leaves out what the provider served from its prompt cache
    (``cached_tokens``). ``estimated`` is set once any request had to be measured
    by text length because the provider reported no counts for it.
    """

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    seconds: float = 0.0
    estimated: bool = False
    #: Everything the model was sent on the latest request, cache included.
    last_prompt_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, request: InferenceRequest, response: InferenceResponse, seconds: float) -> None:
        """Count one finished request."""
        output = response.completion_tokens
        fresh = response.prompt_tokens + response.cache_creation_tokens
        if not (output or fresh):  # no split reported, at best a total
            output = _text_tokens(response.content) + _text_tokens(
                "".join(json.dumps(call.arguments) for call in response.tool_calls or [])
            )
            if response.tokens_used > 0:
                output = min(output, response.tokens_used)
                fresh = response.tokens_used - output
            else:
                fresh = _text_tokens(json.dumps([request.messages, request.tools or []]))
            self.estimated = True
        self.calls += 1
        self.input_tokens += fresh
        self.output_tokens += output
        self.cached_tokens += response.cache_read_tokens
        self.last_prompt_tokens = fresh + response.cache_read_tokens
        self.seconds += seconds

    def merge(self, other: UsageTally) -> None:
        """Add *other*'s requests to these. The latest prompt stays this tally's own."""
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cached_tokens += other.cached_tokens
        self.seconds += other.seconds
        self.estimated = self.estimated or other.estimated


def _text_tokens(text: str) -> int:
    """Roughly how many tokens *text* is (about four characters each)."""
    return len(text) // 4
