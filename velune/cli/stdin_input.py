"""Piped input for headless commands: ``git diff | velune ask "review this"``.

Stdin is read only when it is actually a pipe or a redirected file, never when
it is merely "not a terminal" (an IDE or CI runner can leave stdin open with
nothing coming, and reading it would hang forever). The text is capped and
decoded leniently, so binary or huge input cannot break the command.
"""

from __future__ import annotations

import os
import stat
import sys
from typing import IO

MAX_STDIN_CHARS = 200_000
_TRUNCATED = "\n[... piped input truncated at {limit:,} characters ...]"


def stdin_is_piped(stream: IO | None = None) -> bool:
    stream = stream if stream is not None else sys.stdin
    if stream is None:
        return False
    try:
        if stream.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    try:
        mode = os.fstat(stream.fileno()).st_mode
    except (AttributeError, OSError, ValueError):
        # No real descriptor (an in-memory stream, as in tests): readable without blocking.
        return True
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode)


def read_piped_stdin(stream: IO | None = None, limit: int = MAX_STDIN_CHARS) -> str:
    """The piped text, or "" when there is none. Never raises."""
    stream = stream if stream is not None else sys.stdin
    if not stdin_is_piped(stream):
        return ""
    try:
        buffer = getattr(stream, "buffer", None)
        if buffer is not None:
            raw = buffer.read(limit * 4 + 1)
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        else:
            text = stream.read(limit + 1)
    except (OSError, ValueError):
        return ""
    text = text.lstrip("﻿")
    if len(text) > limit:
        text = text[:limit] + _TRUNCATED.format(limit=limit)
    return text if text.strip() else ""


def combine_prompt(prompt: str | None, piped: str) -> str:
    """Merge an argument prompt with piped text.

    ``-`` or no prompt: the piped text is the prompt. Both: the prompt, then
    the piped text in a fenced block.
    """
    prompt = (prompt or "").strip()
    piped = piped.strip("\n")
    if prompt in ("", "-"):
        return piped.strip()
    if not piped.strip():
        return prompt
    fence = "````" if "```" in piped else "```"
    return f"{prompt}\n\n{fence}\n{piped}\n{fence}"
