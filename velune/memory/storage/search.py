"""Turning what a user typed into a safe full-text query."""

from __future__ import annotations

import re

MAX_TERMS = 12

# Words that say nothing about the topic. Without this list a question matches every turn.
_STOPWORDS = frozenset(
    "a about all also an and any are as at be been but by can could did do does for from get had "
    "has have help how i if in into is it its just know let like make may me more most my no not "
    "now of on one or our out please should show so some tell than that the their them then there "
    "these they this to too up us use used using want was we were what when where which who why "
    "will with would yes you your".split()
)


def words(text: str) -> list[str]:
    """The distinct significant words of *text*, in order, at most :data:`MAX_TERMS`."""
    found = re.findall(r"\w+", text.lower())
    kept = [w for w in found if w not in _STOPWORDS and (len(w) > 1 or not w.isascii())]
    return list(dict.fromkeys(kept))[:MAX_TERMS]


def match_query(terms: list[str]) -> str:
    """An FTS5 query for any of *terms*. Quoted, so no term is read as an operator."""
    return " OR ".join(f'"{term}"' for term in terms)


def like_clause(column: str, terms: list[str]) -> tuple[str, list[str]]:
    """The ``LIKE`` equivalent of :func:`match_query`, for a SQLite without FTS5."""
    escaped = [re.sub(r"([\\%_])", r"\\\1", term) for term in terms]
    clause = " OR ".join([f"{column} LIKE ? ESCAPE '\\'"] * len(terms))
    return f"({clause})", [f"%{term}%" for term in escaped]


def overlap(terms: list[str], text: str) -> int:
    """How many of *terms* occur in *text*, allowing for different word endings."""
    lowered = text.lower()
    return sum((t if len(t) < 5 else t[: max(4, len(t) - 2)]) in lowered for t in terms)
