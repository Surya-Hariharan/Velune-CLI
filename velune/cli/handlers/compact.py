"""``/compact [focus]`` and automatic compaction of the live conversation.

Older messages are replaced by one summary message so a long session keeps
working inside the model's context window. The most recent messages are kept
verbatim. The summary is written by the active model when one is available;
if there is none, or the call fails, times out or returns something unusable,
a local extractive digest (the user's requests and the tool activity, no model
needed) is used instead. The conversation is only changed once a summary
exists, so an interrupted or failed compaction leaves it exactly as it was.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rich.markup import escape

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.compact")

KEEP_TAIL = 6
AUTO_THRESHOLD = 0.80
SUMMARY_TIMEOUT_S = 90.0
SUMMARY_TAG = "[CONVERSATION SUMMARY]"
_MAX_MESSAGE_CHARS = 2_000
_MAX_TRANSCRIPT_CHARS = 60_000
_MAX_EXTRACT_CHARS = 6_000
_SUMMARY_TOKENS = 1_200
_REFUSALS = ("i cannot", "i can't", "i'm unable", "i am unable", "i don't have access")


@dataclass
class CompactResult:
    method: str  # "model" | "extractive" | "none"
    before_tokens: int
    after_tokens: int
    compacted: int = 0
    reason: str = ""

    @property
    def changed(self) -> bool:
        return self.method != "none"


def conversation_tokens(conversation: list[dict]) -> int:
    from velune.context.token_counter import estimate_tokens

    return sum(estimate_tokens(str(m.get("content") or "")) for m in conversation)


def _split(conversation: list[dict], keep_tail: int) -> tuple[list[dict], list[dict]]:
    keep = max(1, keep_tail)
    if len(conversation) <= keep:
        return [], list(conversation)
    return list(conversation[:-keep]), list(conversation[-keep:])


def _transcript(messages: list[dict], max_chars: int = _MAX_TRANSCRIPT_CHARS) -> str:
    lines: list[str] = []
    for m in messages:
        content = " ".join(str(m.get("content") or "").split())
        if not content:
            continue
        if len(content) > _MAX_MESSAGE_CHARS:
            content = content[:_MAX_MESSAGE_CHARS] + " …"
        lines.append(f"{str(m.get('role') or 'unknown').capitalize()}: {content}")
    text = "\n".join(lines)
    if len(text) > max_chars:  # keep the most recent part
        text = "… [earlier messages omitted]\n" + text[-max_chars:]
    return text


def _prompt(transcript: str, focus: str) -> str:
    focus_line = f"\nPay particular attention to: {focus}\n" if focus else ""
    return (
        "You are compacting the earlier part of a conversation between a developer and a "
        "coding assistant, so the conversation can continue with less context.\n"
        "Write a structured bullet summary that preserves:\n"
        "- the user's goals and requests, and what is still open\n"
        "- files, functions and commands that were discussed or changed\n"
        "- the files being edited now, by path, so they can be read again\n"
        "- decisions made and why, bugs found, errors seen\n"
        "- what was tried and failed, so it is not repeated\n"
        "- anything the user asked the assistant to remember or avoid\n"
        f"{focus_line}"
        "Omit pleasantries. Do not invent anything that is not in the conversation.\n\n"
        f"Conversation:\n{transcript}\n\nSummary:"
    )


def _usable(summary: str | None) -> bool:
    if not summary or len(summary.strip()) < 40:
        return False
    head = summary.strip().lower()[:200]
    return not any(head.startswith(r) or f"\n{r}" in head for r in _REFUSALS)


def extractive_summary(messages: list[dict]) -> str:
    """A model-free digest: what the user asked and what the tools did."""
    bullets: list[str] = []
    for m in messages:
        role = m.get("role")
        content = " ".join(str(m.get("content") or "").split())
        if not content:
            continue
        if role == "user":
            bullets.append(f"- User asked: {content[:240]}")
        elif role == "tool":
            bullets.append(f"- Tools: {content[:240]}")
        elif role == "assistant":
            bullets.append(f"- Assistant: {content[:160]}")
        elif role == "system" and content.startswith(SUMMARY_TAG):
            bullets.append(content[len(SUMMARY_TAG) :].strip()[:1_500])
    text = "\n".join(bullets)
    if len(text) > _MAX_EXTRACT_CHARS:
        text = "… [earliest items omitted]\n" + text[-_MAX_EXTRACT_CHARS:]
    return text or "- (earlier messages had no text content)"


async def _model_summary(
    provider: Any, model_id: str, messages: list[dict], focus: str, timeout: float, window: int
) -> str | None:
    from velune.core.types.inference import InferenceRequest

    max_chars = _MAX_TRANSCRIPT_CHARS
    if window > 0:
        # A small window must hold the transcript, the instructions and the summary. Three
        # characters per token is a cautious estimate for code.
        max_chars = min(max_chars, max(2_000, (window - _SUMMARY_TOKENS - 500) * 3))
    request = InferenceRequest(
        model_id=model_id,
        messages=[{"role": "user", "content": _prompt(_transcript(messages, max_chars), focus)}],
        temperature=0.2,
        max_tokens=_SUMMARY_TOKENS,
    )
    try:
        response = await asyncio.wait_for(provider.infer(request), timeout=timeout)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # provider down, timeout, bad response: fall back
        _log.info("Model summary failed, using the local digest: %s", exc)
        return None
    content = getattr(response, "content", None)
    return content if isinstance(content, str) and _usable(content) else None


async def compact_conversation(
    conversation: list[dict],
    provider: Any = None,
    model_id: str = "",
    *,
    focus: str = "",
    keep_tail: int = KEEP_TAIL,
    timeout: float = SUMMARY_TIMEOUT_S,
    window: int = 0,
) -> CompactResult:
    """Replace all but the last *keep_tail* messages with a summary, in place.

    *window* is the model's context length, or 0 when it is unknown.
    """
    before = conversation_tokens(conversation)
    head, tail = _split(conversation, keep_tail)
    if len(head) < 2:
        return CompactResult("none", before, before, reason="not enough conversation to compact")

    summary: str | None = None
    method = "extractive"
    if provider is not None and model_id:
        summary = await _model_summary(provider, model_id, head, focus, timeout, window)
        if summary:
            method = "model"
    if not summary:
        summary = extractive_summary(head)

    message = {
        "role": "system",
        "content": f"{SUMMARY_TAG}\nSummary of {len(head)} earlier messages in this "
        f"conversation:\n{summary.strip()}",
    }
    conversation[:] = [message, *tail]  # in place: other objects hold this list
    return CompactResult(method, before, conversation_tokens(conversation), compacted=len(head))


def _render(repl: VeluneREPL, result: CompactResult, *, auto: bool = False) -> None:
    if not result.changed:
        if not auto:
            repl.console.print(f"[dim]Nothing to compact: {result.reason}.[/dim]")
        return
    how = "model summary" if result.method == "model" else "local digest (no model call)"
    repl.console.print(
        f"[green]Compacted {result.compacted} messages[/green] [dim]into a {how}: "
        f"{result.before_tokens:,} → {result.after_tokens:,} tokens.[/dim]"
    )


async def _interruptible(repl: VeluneREPL, run: Any) -> CompactResult:
    """Await *run* so Ctrl+C cancels it; the conversation is untouched until it finishes."""
    interrupts = getattr(repl, "_interrupts", None)
    if interrupts is not None and hasattr(interrupts, "foreground"):
        async with interrupts.foreground():
            return await run
    return await run


async def cmd_compact(repl: VeluneREPL, args: str) -> None:
    focus = args.strip()
    if not repl._conversation:
        repl.console.print("[dim]No conversation to compact yet.[/dim]")
        return
    provider = model_id = None
    window = 0
    try:
        model, provider = await repl._resolve_active_model_and_provider()
        if model is not None:
            model_id = model.model_id
            window = int(getattr(model, "context_length", 0) or 0)
    except Exception as exc:
        _log.debug("No model for /compact, using the local digest: %s", exc)
    repl.console.print("[dim]Compacting the conversation…[/dim]")
    result = await _interruptible(
        repl,
        compact_conversation(
            repl._conversation,
            provider if model_id else None,
            model_id or "",
            focus=focus,
            window=window,
        ),
    )
    _render(repl, result)
    if result.changed:
        repl._autosave(force=True)


def _conversation_limit(repl: VeluneREPL, window: int, *, local: bool) -> int:
    """Tokens a turn can really send: the session mode may allow less than the window."""
    from velune.context.budget import ContextBudget

    modes = getattr(repl, "_mode_manager", None)
    if modes is None or window <= 0:
        return window
    return ContextBudget.for_chat(modes.current, window, local=local).usable_tokens


async def maybe_auto_compact(repl: VeluneREPL, model: Any, provider: Any) -> None:
    """Compact before a turn when the conversation fills most of what a turn can send.

    Past that point older messages would be dropped without ever being summarised.

    Never raises (except a user interrupt): a failure only costs this turn its
    compaction. Retries only once the conversation has grown again, so a tail
    that alone exceeds the threshold does not cost a model call every turn.
    """
    try:
        window = int(getattr(model, "context_length", 0) or 0)
        limit = _conversation_limit(repl, window, local=bool(getattr(model, "is_local", False)))
        conversation = repl._conversation
        if limit <= 0 or len(conversation) <= KEEP_TAIL + 1:
            return
        used = conversation_tokens(conversation)
        if used < limit * AUTO_THRESHOLD:
            return
        last = getattr(repl, "_auto_compact_tokens", 0) or 0
        if last and used < last * 1.1:
            return
        repl.console.print(
            f"[dim]Context {used / limit:.0%} full — compacting older messages…[/dim]"
        )
        result = await _interruptible(
            repl, compact_conversation(conversation, provider, model.model_id, window=window)
        )
        repl._auto_compact_tokens = result.after_tokens
        _render(repl, result, auto=True)
        if result.changed:
            repl._autosave(force=True)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _log.warning("Auto-compaction failed (the turn continues): %s", exc)
        try:
            repl.console.print(f"[dim]Auto-compaction skipped: {escape(str(exc))}[/dim]")
        except Exception:
            pass
