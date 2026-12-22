"""Shared pieces of the update, repair, uninstall and purge tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

from velune.lifecycle.ownership import OwnershipKind, OwnershipReport


def ownership_report(
    kind=OwnershipKind.UV_TOOL, version: str | None = "0.9.9", **kw
) -> OwnershipReport:
    base: dict = {
        "kind": kind,
        "reasons": ("ok",),
        "prefix": "/t/velune-cli",
        "version": version,
        "specifier": None,
        "extras": (),
    }
    return OwnershipReport(**(base | kw))


def tree_hashes(base: Path) -> dict[str, str]:
    """Every file under *base* with its content hash, to prove nothing changed."""
    return {
        str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }
