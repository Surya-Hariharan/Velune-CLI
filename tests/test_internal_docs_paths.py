"""Private architecture docs (docs/internal/) must only reference code that exists.

docs/internal/ is git-ignored, so this test runs on a developer machine that has the folder and skips
everywhere else (CI, fresh clones). It catches the most common drift: a module or file is renamed or
deleted and the architecture notes keep pointing at it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "docs" / "internal"

pytestmark = pytest.mark.skipif(
    not INTERNAL.is_dir(), reason="docs/internal is private and absent in this checkout"
)

_PATH_TOKEN = re.compile(
    r"`(velune/[A-Za-z0-9_./-]+\.(?:py|toml|json|md|txt))(?::[A-Za-z_][\w.]*)?`"
)
_LINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")


def _docs() -> list[Path]:
    return sorted(INTERNAL.rglob("*.md"))


def test_internal_docs_exist():
    pages = [p.relative_to(INTERNAL) for p in _docs()]
    assert Path("start-here/overview.md") in pages
    assert not [str(p) for p in pages if len(p.parts) < 2 or p.name.lower() == "readme.md"]


def test_referenced_source_paths_exist():
    missing = {
        f"{doc.relative_to(INTERNAL).as_posix()}: {path}"
        for doc in _docs()
        for path in _PATH_TOKEN.findall(doc.read_text(encoding="utf-8"))
        if path not in _KNOWN_ABSENT and not (ROOT / path).exists()
    }
    assert not missing, f"these pages name files that do not exist: {sorted(missing)}"


def test_links_between_internal_docs_resolve():
    broken = {
        f"{doc.relative_to(INTERNAL).as_posix()}: {target}"
        for doc in _docs()
        for target in _LINK.findall(doc.read_text(encoding="utf-8"))
        if not target.startswith(("http://", "https://")) and not (doc.parent / target).exists()
    }
    assert not broken, f"broken links: {sorted(broken)}"


# Files the internal docs name on purpose while saying they do NOT exist.
_KNOWN_ABSENT = {
    "velune/cognition/prompts/_premium.example.py",
}
