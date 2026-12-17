"""``/review`` and ``/security-review``: run the review council on a git diff.

``/review``            uncommitted changes (staged + unstaged) against HEAD
``/review main``       what this branch changed since it left ``main``
``/review A..B``       an explicit range
``/review path/x.py``  uncommitted changes in one file or folder
``--bg``               run as a background job instead

Both run the built-in ``review`` council skill (read-only). The security
variant adds a security checklist to the task.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from rich.markup import escape

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.review")

MAX_DIFF_CHARS = 60_000
_GIT_TIMEOUT_S = 20

SECURITY_CHECKLIST = (
    "Focus on security. Check in particular: injection (SQL, shell, path, template), "
    "unsafe deserialization, authentication and authorization gaps, secrets or tokens in "
    "code, config or logs, unsafe file and command handling, SSRF and unvalidated URLs, "
    "missing input validation, insecure defaults, and dependency changes. Rate each finding "
    "by severity and exploitability."
)


class ReviewError(Exception):
    """A user-facing reason the review cannot start."""


@dataclass
class DiffBundle:
    description: str
    stat: str
    diff: str
    untracked: list[str]
    truncated: bool = False


def _git(workspace: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=workspace,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ReviewError("git is not installed or not on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ReviewError("git took too long to produce the diff.") from exc


def collect_diff(workspace: Path, target: str = "") -> DiffBundle:
    """The diff to review. Raises ReviewError with a message for the user."""
    workspace = Path(workspace)
    inside = _git(workspace, "rev-parse", "--is-inside-work-tree")
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise ReviewError(f"{workspace} is not a git repository.")
    has_head = _git(workspace, "rev-parse", "--verify", "-q", "HEAD").returncode == 0

    target = target.strip()
    untracked: list[str] = []
    if not target:
        if has_head:
            spec, description = ["HEAD"], "uncommitted changes (staged and unstaged)"
        else:
            spec, description = ["--cached"], "staged changes (the repository has no commits yet)"
        listed = _git(workspace, "ls-files", "--others", "--exclude-standard")
        untracked = [line for line in listed.stdout.splitlines() if line.strip()][:50]
    elif ".." in target:
        spec, description = [target], f"the range {target}"
    elif (workspace / target).exists():
        spec = ["HEAD", "--", target] if has_head else ["--cached", "--", target]
        description = f"uncommitted changes in {target}"
    elif _git(workspace, "rev-parse", "--verify", "-q", target).returncode == 0:
        spec, description = [f"{target}...HEAD"], f"changes on this branch since {target}"
    else:
        raise ReviewError(f"'{target}' is not a file, folder, branch, commit or range here.")

    result = _git(workspace, "diff", "--no-color", *spec)
    if result.returncode != 0:
        raise ReviewError(f"git diff failed: {result.stderr.strip()[:300]}")
    stat = _git(workspace, "diff", "--stat", "--no-color", *spec).stdout.strip()
    diff = result.stdout
    if not diff.strip() and not untracked:
        hint = "" if target else " Try /review main or /review HEAD~1..HEAD."
        raise ReviewError(f"Nothing to review: no {description}.{hint}")
    truncated = len(diff) > MAX_DIFF_CHARS
    if truncated:
        diff = diff[:MAX_DIFF_CHARS]
    return DiffBundle(description, stat, diff, untracked, truncated)


def build_task(bundle: DiffBundle, *, security: bool = False, focus: str = "") -> str:
    kind = "security review" if security else "code review"
    parts = [
        f"Do a {kind} of {bundle.description} in this repository. The diff is below; read "
        "the surrounding code with your tools wherever the diff alone is not enough.",
    ]
    if security:
        parts.append(SECURITY_CHECKLIST)
    if focus:
        parts.append(f"The user asks you to pay attention to: {focus}")
    if bundle.stat:
        parts.append(f"Files changed:\n{bundle.stat}")
    if bundle.untracked:
        parts.append(
            "New untracked files (not in the diff; read them if relevant):\n"
            + "\n".join(f"- {name}" for name in bundle.untracked)
        )
    if bundle.diff.strip():
        note = (
            f"\n[The diff was cut at {MAX_DIFF_CHARS:,} characters; read the remaining files "
            "listed above directly.]"
            if bundle.truncated
            else ""
        )
        parts.append(f"```diff\n{bundle.diff.rstrip()}\n```{note}")
    return "\n\n".join(parts)


def _parse(args: str) -> tuple[bool, str, str]:
    """(background, target, focus). Text after `--` is a free-form focus note."""
    head, _sep, focus = args.partition(" -- ")
    words = head.split()
    background = "--bg" in words
    rest = [w for w in words if w != "--bg"]
    return background, " ".join(rest), focus.strip()


async def run_review(repl: VeluneREPL, args: str, *, security: bool) -> None:
    from velune.cli.handlers.council import _submit_background_job, execute_council_task

    background, target, focus = _parse(args)
    try:
        workspace = Path(repl.container.get("runtime.workspace") or ".")
    except Exception:
        workspace = Path.cwd()
    try:
        bundle = await asyncio.to_thread(collect_diff, workspace, target)
    except ReviewError as exc:
        repl.console.print(f"[yellow]{escape(str(exc))}[/yellow]")
        return
    task = build_task(bundle, security=security, focus=focus)
    label = f"/{'security-review' if security else 'review'} — {bundle.description}"
    if bundle.truncated:
        repl.console.print(
            f"[dim]The diff is large; the first {MAX_DIFF_CHARS:,} characters are sent and the "
            "reviewers read the rest of the files themselves.[/dim]"
        )
    if background:
        await _submit_background_job(repl, task, skill="review", name=label)
        return
    repl.console.print(f"[dim]Reviewing {escape(bundle.description)}…[/dim]")
    await execute_council_task(repl, task, skill="review", label=label)


async def cmd_review(repl: VeluneREPL, args: str) -> None:
    await run_review(repl, args, security=False)


async def cmd_security_review(repl: VeluneREPL, args: str) -> None:
    await run_review(repl, args, security=True)
