"""Extract workspace-relative source locations from untrusted command output."""

from __future__ import annotations

import os
import re
from pathlib import Path

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PYTHON = re.compile(r'File "([^"]+)", line (\d{1,9})\b')
_COMPILER = re.compile(
    r"(?:--> |at (?:[^()]+\()?)?(.+?\.[\w+-]{1,12})"
    r"(?::(\d{1,9})(?::(\d{1,9}))?|\((\d{1,9}),(\d{1,9})\))(?=[:)\s]|$)"
)


def source_locations(base: Path, cwd: Path, stderr: str, stdout: str) -> list[dict[str, str | int]]:
    """Hints only. Never open a reported path or use it to grant permissions."""
    found: list[dict[str, str | int]] = []
    for stream in (stderr, stdout):
        for raw in reversed(stream[-65536:].splitlines()):
            line = _ANSI.sub("", raw[:1024]).strip()
            match = _PYTHON.match(line) or _COMPILER.match(line)
            if not match:
                continue
            name, *numbers = match.groups()
            if any(ord(c) < 32 for c in name) or "://" in name or name.startswith("<"):
                continue
            # Normalize lexically only. Reading the source still requires read_file.
            try:
                path = Path(os.path.normpath(cwd / name)).relative_to(base)
            except ValueError:
                continue
            coords = [int(n) for n in numbers if n]
            if not all(coords):
                continue
            location = {"file_path": path.as_posix(), "line": coords[0]}
            if len(coords) > 1:
                location["column"] = coords[1]
            if location not in found:
                found.append(location)
                if len(found) == 8:
                    return found
    return found
