"""Relative links in the Markdown files Git knows must point at files that exist.

New files count too, so a page is checked before it is first committed. Ignored files do not.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")


def _known_markdown() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    return [ROOT / line for line in out.splitlines() if line and (ROOT / line).is_file()]


_DOCS = [p for p in _known_markdown() if ".claude" not in p.parts]

pytestmark = pytest.mark.skipif(not _DOCS, reason="not a git checkout")


@pytest.mark.parametrize("doc", _DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_links_resolve(doc: Path):
    text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
    broken = []
    for target in _LINK.findall(text):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        path = target.split("#", 1)[0]
        if path and not (doc.parent / path).exists():
            broken.append(target)
    assert not broken, f"{doc.relative_to(ROOT)} has broken links: {broken}"


def test_docs_pages_live_in_folders():
    """Every page has a topic folder, and none is called README.md."""
    pages = [p.relative_to(ROOT / "docs") for p in _DOCS if (ROOT / "docs") in p.parents]
    assert pages
    assert not [str(p) for p in pages if len(p.parts) < 2 or p.name.lower() == "readme.md"]
