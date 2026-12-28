"""Turn-local evidence for checks, checklist progress and continuation."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from velune.core.argv import split_command
from velune.tools.todo import parse_todos

if TYPE_CHECKING:
    from velune.orchestration.tool_loop import ToolInvocation

_MUTATIONS = frozenset(
    {
        "write_file",
        "edit_file",
        "move_path",
        "create_file",
        "delete_file",
        "create_directory",
        "delete_directory",
        "git_checkout",
    }
)
_TARGETS = {"test", "build", "check", "lint", "typecheck", "type-check"}


def check_key(command: str, directory: str) -> tuple[str, ...] | None:
    """Recognize common checks without treating ordinary probes as tests."""
    try:
        argv = split_command(command)
    except ValueError:
        return None
    if not argv or "--help" in argv or "--version" in argv or "--collect-only" in argv:
        return None
    full = tuple(argv)
    program = os.path.basename(argv.pop(0)).removesuffix(".exe").removesuffix(".cmd")
    if program in {"python", "python3"} and argv[:1] == ["-m"] and len(argv) >= 2:
        if argv[1] not in {"pytest", "unittest", "ruff", "mypy"}:
            return None
        program, argv = argv[1], argv[2:]
    target = argv[0] if argv else ""
    if program in {"npm", "pnpm", "yarn"} and target == "run":
        target = argv[1] if len(argv) > 1 else ""
    if (
        program in {"pytest", "mypy", "unittest"}
        or (program == "ruff" and (target == "check" or (target == "format" and "--check" in argv)))
        or (program in {"npm", "pnpm", "yarn", "make", "cargo", "go"} and target in _TARGETS)
        or (program == "node" and target == "--test")
    ):
        return (os.path.normpath(directory or "."), *full)
    return None


def check_label(command: str) -> str:
    key = check_key(command, ".")
    if key is None:
        return ""
    program = os.path.basename(key[1])
    parts = [program]
    for arg in key[2:]:
        if arg not in _TARGETS | {
            "run",
            "-m",
            "pytest",
            "unittest",
            "mypy",
            "ruff",
            "format",
            "--check",
            "--test",
        }:
            break
        parts.append(arg)
    return " ".join(parts[:4])


@dataclass
class TurnProgress:
    """Count only observed outcomes. No subprocesses, approvals or retries here."""

    changes: int = 0
    changed_paths: dict[str, None] = field(default_factory=dict)
    pending: int = 0
    checks: dict[tuple[str, ...], int | None] = field(default_factory=dict)

    def record(self, inv: ToolInvocation) -> None:
        if getattr(inv, "source", "local") != "local":
            return
        name = inv.call.name
        args = getattr(inv.call, "arguments", {}) or {}
        if name == "execute_command":
            if args.get("background"):
                return
            key = check_key(str(args.get("command", "")), str(args.get("directory") or "."))
            code = getattr(inv, "exit_code", None)
            if key is not None and (code is not None or inv.error):
                self.checks[key] = code if not inv.error or code else None
        elif not inv.error:
            if name in _MUTATIONS:
                self.changes += 1
                for key in ("file_path", "directory_path", "source", "destination", "path"):
                    path = args.get(key)
                    if isinstance(path, str) and path:
                        self.changed_paths.pop(path, None)
                        self.changed_paths[path] = None
            elif name == "todo_write":
                try:
                    items = parse_todos(args.get("todos"))
                except ValueError:
                    return
                self.pending = sum(item.status != "completed" for item in items)

    @classmethod
    def from_calls(cls, calls: list[ToolInvocation]) -> TurnProgress:
        progress = cls()
        for call in calls:
            progress.record(call)
        return progress

    @property
    def failures(self) -> int:
        return sum(code != 0 for code in self.checks.values())

    def unfinished(self) -> str:
        reasons = []
        if self.failures:
            reasons.append(f"{self.failures} unresolved check{'s' if self.failures != 1 else ''}")
        if self.pending:
            reasons.append(
                f"{self.pending} unfinished checklist item{'s' if self.pending != 1 else ''}"
            )
        return " and ".join(reasons)

    def failed_tools(self) -> str:
        # Only known program names. Raw arguments can contain credentials.
        return ", ".join(
            sorted({os.path.basename(key[1]) for key, code in self.checks.items() if code != 0})[:5]
        )

    def summary(self) -> str:
        parts = []
        if self.changes:
            parts.append(f"{self.changes} workspace change{'s' if self.changes != 1 else ''}")
        if self.checks:
            parts.append(f"{len(self.checks) - self.failures}/{len(self.checks)} checks passed")
        if self.failures:
            parts.append(f"unresolved checks ({self.failed_tools()})")
        if self.pending:
            parts.append(f"{self.pending} checklist item{'s' if self.pending != 1 else ''} open")
        return ", ".join(parts)
