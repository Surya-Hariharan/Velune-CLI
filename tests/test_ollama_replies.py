"""Real replies recorded from Ollama models, replayed through the cleaner.

Recorded by ``scripts/capture_ollama_replies.py``. A small model may still give a
poor answer; what is checked is that its format never reaches the screen and that
a call it wrote as text is found.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from velune.providers.adapters._local_output import ReplyCleaner

FIXTURES = sorted((Path(__file__).parent / "fixtures" / "ollama_replies").glob("*.json"))
TOOLS = [
    {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
    for name in ("read_file", "write_file", "create_file", "web_fetch", "execute_command")
]
MARKUP = re.compile(r"</?tool_call>|</?think>|<\||\[TOOL_CALLS\]|<function=|functools\[")


def _replies():
    for path in FIXTURES:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, reply in data["replies"].items():
            yield pytest.param(reply, id=f"{data['model']}-{key}")


def _clean(reply: dict, size: int) -> tuple[str, list[str]]:
    cleaner = ReplyCleaner(TOOLS if reply["tools"] else None)
    raw = reply["content"]
    shown = "".join(cleaner.feed(raw[i : i + size]) for i in range(0, len(raw), size))
    shown += cleaner.finish(parse_calls=not reply["tool_calls"])
    return shown, [call.name for call in cleaner.calls]


@pytest.mark.parametrize("reply", list(_replies()))
def test_no_format_markup_is_shown(reply):
    shown, calls = _clean(reply, 4)
    assert not MARKUP.search(shown)
    if not calls and not MARKUP.search(reply["content"]):
        assert shown == reply["content"].lstrip()
    for size in (1, 10_000):
        assert _clean(reply, size) == (shown, calls)


def test_the_call_qwen_writes_as_text_is_found():
    path = next(p for p in FIXTURES if p.stem.startswith("qwen2.5-coder"))
    reply = json.loads(path.read_text(encoding="utf-8"))["replies"]["read"]
    assert reply["tool_calls"] == []  # Ollama did not recognise it
    assert _clean(reply, 4) == ("", ["read_file"])
