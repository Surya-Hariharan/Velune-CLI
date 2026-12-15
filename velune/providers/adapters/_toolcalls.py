"""Shared tool-calling wire helpers for provider adapters.

Velune's internal normal form for tools and tool calls is the OpenAI chat
format (see :class:`velune.core.types.inference.InferenceRequest`). These
helpers keep every OpenAI-compatible adapter (OpenAI, Groq, OpenRouter,
openai-compat, LM Studio, vLLM, …) and the Ollama adapter on one tolerant
parsing path instead of four copies.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from velune.core.types.inference import InferenceRequest, ToolCall


def attach_openai_tools(payload: dict[str, Any], request: InferenceRequest) -> None:
    """Add ``tools``/``tool_choice`` to an OpenAI-format *payload* in place.

    No-op when the request carries no tools, so non-tool callers produce
    byte-identical payloads to the pre-tool-calling behavior.
    """
    if request.tools:
        payload["tools"] = request.tools
        if request.tool_choice is not None:
            payload["tool_choice"] = request.tool_choice


def parse_openai_tool_calls(message: dict[str, Any]) -> list[ToolCall] | None:
    """Normalize an OpenAI response ``message.tool_calls`` array.

    Returns None when the message contains no tool calls. Malformed entries
    (missing name, unparseable argument JSON) are kept with best-effort
    fallbacks rather than dropped, so the tool loop can surface the error to
    the model instead of silently losing a call.
    """
    raw_calls = message.get("tool_calls")
    if not raw_calls:
        return None

    calls: list[ToolCall] = []
    for raw in raw_calls:
        fn = raw.get("function", {}) or {}
        args_raw = fn.get("arguments", "")
        if isinstance(args_raw, dict):
            args = args_raw
        else:
            try:
                args = json.loads(args_raw) if args_raw else {}
            except (json.JSONDecodeError, TypeError):
                args = {"_raw_arguments": str(args_raw)}
        if not isinstance(args, dict):
            args = {"_raw_arguments": args}
        calls.append(
            ToolCall(
                id=raw.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                name=fn.get("name", ""),
                arguments=args,
            )
        )
    return calls or None


class OpenAIStreamToolAccumulator:
    """Accumulates OpenAI SSE ``delta.tool_calls`` fragments into ToolCalls.

    OpenAI streams tool calls as indexed fragments: the ``id`` and function
    ``name`` arrive on the first fragment for an index, and ``arguments``
    arrives as a sequence of partial JSON strings to be concatenated.
    """

    def __init__(self) -> None:
        self._slots: dict[int, dict[str, str]] = {}

    def add(self, delta_tool_calls: list[dict[str, Any]] | None) -> None:
        for frag in delta_tool_calls or []:
            idx = frag.get("index", 0)
            slot = self._slots.setdefault(idx, {"id": "", "name": "", "arguments": ""})
            if frag.get("id"):
                slot["id"] = frag["id"]
            fn = frag.get("function", {}) or {}
            if fn.get("name"):
                slot["name"] += fn["name"]
            if fn.get("arguments"):
                slot["arguments"] += fn["arguments"]

    @property
    def has_calls(self) -> bool:
        return bool(self._slots)

    def finalize(self) -> list[ToolCall] | None:
        if not self._slots:
            return None
        calls: list[ToolCall] = []
        for _, slot in sorted(self._slots.items()):
            args_raw = slot["arguments"]
            try:
                args = json.loads(args_raw) if args_raw else {}
            except json.JSONDecodeError:
                args = {"_raw_arguments": args_raw}
            if not isinstance(args, dict):
                args = {"_raw_arguments": args}
            calls.append(
                ToolCall(
                    id=slot["id"] or f"call_{uuid.uuid4().hex[:12]}",
                    name=slot["name"],
                    arguments=args,
                )
            )
        return calls


class AnthropicStreamToolAccumulator:
    """Accumulates Anthropic ``tool_use`` blocks from Messages-API SSE events.

    ``content_block_start`` (type ``tool_use``) opens a call with id/name;
    ``input_json_delta`` events append ``partial_json`` fragments for that
    block index; ``finalize`` parses each accumulated JSON document.
    """

    def __init__(self) -> None:
        self._blocks: dict[int, dict[str, str]] = {}

    def on_block_start(self, index: int, block: dict[str, Any]) -> None:
        if (block or {}).get("type") == "tool_use":
            self._blocks[index] = {
                "id": block.get("id", ""),
                "name": block.get("name", ""),
                "partial_json": "",
            }

    def on_input_json_delta(self, index: int, partial_json: str) -> None:
        if index in self._blocks:
            self._blocks[index]["partial_json"] += partial_json or ""

    @property
    def has_calls(self) -> bool:
        return bool(self._blocks)

    def finalize(self) -> list[ToolCall] | None:
        if not self._blocks:
            return None
        calls: list[ToolCall] = []
        for _, block in sorted(self._blocks.items()):
            raw = block["partial_json"]
            try:
                args = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                args = {"_raw_arguments": raw}
            if not isinstance(args, dict):
                args = {"_raw_arguments": args}
            calls.append(
                ToolCall(
                    id=block["id"] or f"call_{uuid.uuid4().hex[:12]}",
                    name=block["name"],
                    arguments=args,
                )
            )
        return calls


def parse_ollama_tool_calls(message: dict[str, Any]) -> list[ToolCall] | None:
    """Normalize Ollama ``message.tool_calls`` (arguments are already dicts).

    Ollama does not assign call IDs; synthesize stable unique ones so the
    loop's ``tool_call_id`` correlation works identically across providers.
    """
    raw_calls = message.get("tool_calls")
    if not raw_calls:
        return None

    calls: list[ToolCall] = []
    for raw in raw_calls:
        fn = raw.get("function", {}) or {}
        args = fn.get("arguments") or {}
        if not isinstance(args, dict):
            try:
                args = json.loads(args)
            except (json.JSONDecodeError, TypeError):
                args = {"_raw_arguments": str(args)}
        calls.append(
            ToolCall(
                id=raw.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                name=fn.get("name", ""),
                arguments=args if isinstance(args, dict) else {"_raw_arguments": args},
            )
        )
    return calls or None


# Markers that can open a tool call a model wrote as text: a <tool_call> tag
# (Qwen/Hermes templates), a code fence, or a bare JSON object on its own line.
_TEXT_CALL_OPENERS = ("<tool_call>", "```", "{")


def _offered_tool_names(tools: list[dict[str, Any]] | None) -> set[str]:
    names: set[str] = set()
    for tool in tools or []:
        fn = tool.get("function") if isinstance(tool, dict) else None
        name = (fn or {}).get("name") if isinstance(fn, dict) else None
        if isinstance(name, str) and name:
            names.add(name)
    return names


def parse_text_tool_calls(
    content: str, tools: list[dict[str, Any]] | None
) -> tuple[list[ToolCall], str] | None:
    """Tool calls a model wrote into its reply text instead of the tool-call field.

    Some local models (qwen2.5-coder under Ollama, Hermes-style templates) emit
    ``{"name": "read_file", "arguments": {...}}`` — bare, in ``<tool_call>`` tags,
    or in a ```json fence — as ordinary content. Left alone, the call is never
    run and the user sees raw JSON.

    Strict on purpose: an object counts only if its ``name`` is one of the
    *tools* offered on this request and it has an arguments object, so JSON
    that is part of an answer is never mistaken for a call. Returns
    ``(calls, remaining_text)``, or None when there are none.
    """
    names = _offered_tool_names(tools)
    if not names or not content or "{" not in content:
        return None
    decoder = json.JSONDecoder()
    calls: list[ToolCall] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    while (start := content.find("{", pos)) != -1:
        # A written-out call stands on its own line; JSON quoted inside a
        # sentence ("use {...} in your config") is part of the answer.
        line_start = content.rfind("\n", 0, start) + 1
        if content[line_start:start].strip():
            pos = start + 1
            continue
        try:
            obj, end = decoder.raw_decode(content, start)
        except ValueError:
            pos = start + 1
            continue
        args = obj.get("arguments", obj.get("parameters")) if isinstance(obj, dict) else None
        if isinstance(obj, dict) and obj.get("name") in names and isinstance(args, dict):
            calls.append(
                ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=obj["name"], arguments=args)
            )
            spans.append((start, end))
        pos = end
    if not calls:
        return None
    remaining = content
    for start, end in reversed(spans):
        remaining = remaining[:start] + remaining[end:]
    # Drop the wrappers the calls came in.
    for wrapper in ("<tool_call>", "</tool_call>", "```json", "```"):
        remaining = remaining.replace(wrapper, "")
    return calls, remaining.strip()


def text_call_may_start(text: str) -> int:
    """Index in *text* where a written-out tool call could begin (at a line start), or -1."""
    best = -1
    for opener in _TEXT_CALL_OPENERS:
        idx = 0
        while (idx := text.find(opener, idx)) != -1:
            line_start = text.rfind("\n", 0, idx) + 1
            if not text[line_start:idx].strip():
                best = idx if best == -1 else min(best, idx)
                break
            idx += 1
    return best
