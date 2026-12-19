"""Lower-casing that agrees with ``re.IGNORECASE``.

Used to rule a case-insensitive pattern out with a plain ``in`` test for a literal it needs.
"""

from __future__ import annotations

# Non-ASCII letters that (?i) treats as an ASCII one but str.lower() does not turn into it.
_EXTRAS = str.maketrans({"\u0130": "i", "\u0131": "i", "\u017f": "s"})


def fold(text: str) -> str:
    """*text* in lower case; any letter ``re.IGNORECASE`` equates to an ASCII one becomes that one."""
    return text.lower() if text.isascii() else text.translate(_EXTRAS).lower()
