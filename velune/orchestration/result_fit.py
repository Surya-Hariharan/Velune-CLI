"""Shorten a tool result for the model without hiding what matters.

Cutting the text at a fixed length breaks JSON in the middle and lets one long
field hide every field after it: a noisy ``stdout`` used to remove ``stderr``.
Structured results keep all their fields here, and only the long ones shrink.
"""

from __future__ import annotations

import json
from typing import Any

#: Command output puts the error last, so the end of a long field gets more room than the start.
_HEAD_SHARE = 0.4
#: A field is never given less than this, or only the "cut" note would be left of it.
_MIN_FIELD = 48
_MAX_DEPTH = 20


def fit_result(text: str, limit: int) -> str:
    """*text* in at most *limit* characters, plus a short note when plain text is cut."""
    if len(text) <= limit:
        return text
    if text.lstrip()[:1] in ("{", "["):
        try:
            fitted = _dump(_fit(json.loads(text), limit, 0))
        except (ValueError, RecursionError):
            pass  # not JSON after all, e.g. a source file that starts with a brace
        else:
            if len(fitted) <= limit:
                return fitted
    return text[:limit] + f"\n… [truncated {len(text) - limit} characters]"


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _fit(value: Any, budget: int, depth: int) -> Any:
    if len(_dump(value)) <= budget:
        return value
    if isinstance(value, str):
        return _fit_text(value, budget)
    if depth < _MAX_DEPTH and isinstance(value, dict):
        return _fit_dict(value, budget, depth)
    if depth < _MAX_DEPTH and isinstance(value, list):
        return _fit_list(value, budget, depth)
    return _fit_text(_dump(value), budget)


def _fit_text(text: str, budget: int) -> str:
    """The start and end of *text*, so that its JSON form fits *budget*."""
    keep = min(len(text), budget)
    while keep > 0:
        head = int(keep * _HEAD_SHARE)
        tail = keep - head
        cut = f"{text[:head]}\n… [{len(text) - keep} characters cut] …\n{text[-tail:]}"
        over = len(_dump(cut)) - budget
        if over <= 0:
            return cut
        keep -= max(1, over // 2)  # escapes make the JSON form longer than the text
    return "…"


def _fit_dict(value: dict[str, Any], budget: int, depth: int) -> dict[str, Any]:
    keys = list(value)
    shown = keys
    while True:
        frame = dict.fromkeys(shown)
        if len(shown) < len(keys):
            frame["…"] = f"{len(keys) - len(shown)} more fields"
        room = budget - len(_dump(frame)) + 4 * len(shown)  # the 4 is each "null"
        sizes = [len(_dump(value[key])) for key in shown]
        if not shown or room >= sum(min(size, _MIN_FIELD) for size in sizes):
            break
        shown = shown[: len(shown) * 3 // 4]
    for key, share in zip(shown, _shares(sizes, room), strict=True):
        frame[key] = _fit(value[key], share, depth + 1)
    return frame


def _fit_list(value: list[Any], budget: int, depth: int) -> list[Any]:
    """The first items that fit whole, then how many were left out."""
    room = budget - len(_dump([f"… {len(value)} more items"])) - 2
    kept: list[Any] = []
    for item in value:
        size = len(_dump(item)) + 2
        if size > room:
            break
        kept.append(item)
        room -= size
    if not kept and room >= _MIN_FIELD:
        kept.append(_fit(value[0], room, depth + 1))
    left = len(value) - len(kept)
    return [*kept, f"… {left} more items"] if left else kept


def _shares(sizes: list[int], room: int) -> list[int]:
    """Split *room*: small fields get all they need, large ones share the rest evenly."""
    shares = [0] * len(sizes)
    left = room
    order = sorted(range(len(sizes)), key=sizes.__getitem__)
    for position, index in enumerate(order):
        shares[index] = min(sizes[index], left // (len(order) - position))
        left -= shares[index]
    return shares
