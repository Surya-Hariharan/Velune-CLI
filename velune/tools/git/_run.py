"""How every git tool runs the real ``git`` binary: an argument list, never a shell."""

from __future__ import annotations

import subprocess
from pathlib import Path


def git_run(cwd: Path, *args: str, strip: bool = True) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,  # git must never read the REPL's keyboard
        capture_output=True,
        text=True,
        check=False,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"Git error: {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout.strip() if strip else res.stdout


def ensure_git_repo(path: Path) -> None:
    try:
        git_run(path, "rev-parse", "--is-inside-work-tree")
    except Exception as exc:
        raise ValueError(f"Not a git repository: {path}") from exc
