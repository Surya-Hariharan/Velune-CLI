"""Local plan continuation records. Never persist approvals, arguments or tool results."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from velune.core.filelock import FileLockTimeout
from velune.core.paths import workspace_storage_dir
from velune.orchestration.progress import TurnProgress, check_key, check_label
from velune.permissions.plans import EXECUTING, WAITING, PlanManager, parse_status, set_status

_NAME = re.compile(r"[a-z0-9-]{1,80}")
_HASH = re.compile(r"[0-9a-f]{64}")


def _folder(pm: PlanManager) -> Path:
    return workspace_storage_dir(pm.workspace, create=False) / "plan-progress"


def _plan_bytes(pm: PlanManager, path: Path) -> bytes:
    if (
        path.parent != pm.plans_dir
        or path.resolve() != path
        or not path.is_file()
        or path.stat().st_nlink != 1
        or path.stat().st_size > 1024 * 1024
    ):
        raise ValueError("Expected a regular plan file inside this workspace.")
    return path.read_bytes()


def fingerprint(pm: PlanManager, path: Path, *, recoverable: bool = False) -> str:
    content = _plan_bytes(pm, path)
    if recoverable and parse_status(content.decode("utf8")) == EXECUTING:
        content = set_status(content.decode("utf8"), WAITING).encode("utf8")
    if parse_status(content.decode("utf-8")) != WAITING:
        raise ValueError("This plan is no longer waiting.")
    return hashlib.sha256(content).hexdigest()


def _identity(key: tuple[str, ...]) -> str:
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


@dataclass
class Checkpoint:
    name: str
    digest: str
    changes: int = 0
    pending: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    in_flight: str = ""

    def observe(self, pm: PlanManager, call: Any, result: Any) -> None:
        """Persist the boundary on either side of a call, without logging arguments."""
        if not pm.executing:
            return
        if result is None:
            if call.name == "execute_command" and not call.arguments.get("background"):
                command = str(call.arguments.get("command", ""))
                key = check_key(command, str(call.arguments.get("directory") or "."))
                if key is not None:
                    self.failed[_identity(key)] = check_label(command)
            self.in_flight = {
                "execute_command": "command",
                "edit_file": "file edit",
                "write_file": "file write",
                "delete_file": "file deletion",
                "move_path": "move",
            }.get(call.name, "tool call")
        else:
            self.update([result])
            self.in_flight = ""
        self.save(pm)

    @classmethod
    def for_plan(cls, pm: PlanManager) -> Checkpoint:
        assert pm.active is not None
        return cls(pm.active.stem, fingerprint(pm, pm.active))

    def update(self, calls: list[Any]) -> None:
        progress = TurnProgress.from_calls(calls)
        self.changes += progress.changes
        if any(
            c.call.name == "todo_write" and not c.error and getattr(c, "source", "local") == "local"
            for c in calls
        ):
            self.pending = progress.pending
        for key, code in progress.checks.items():
            identity = _identity(key)
            if code == 0:
                self.failed.pop(identity, None)
            else:
                self.failed[identity] = check_label(" ".join(key[1:])) or "check"

    def unfinished(self) -> str:
        parts = []
        if self.failed:
            parts.append(
                f"{len(self.failed)} unresolved check{'s' if len(self.failed) != 1 else ''} "
                f"({', '.join(sorted(set(self.failed.values()))[:5])})"
            )
        if self.pending:
            parts.append(
                f"{self.pending} unfinished checklist item{'s' if self.pending != 1 else ''}"
            )
        if self.in_flight:
            parts.append(f"unknown outcome for an interrupted {self.in_flight}")
        return " and ".join(parts)

    def summary(self) -> str:
        return f"{self.changes} previous workspace change{'s' if self.changes != 1 else ''}, " + (
            self.unfinished() or "no recorded blockers"
        )

    def save(self, pm: PlanManager) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("Invalid plan name.")
        folder = _folder(pm)
        folder.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=folder, delete=False)
        tmp = Path(handle.name)
        try:
            with handle:
                json.dump(asdict(self), handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, folder / (self.name + ".json"))
        finally:
            tmp.unlink(missing_ok=True)

    def remove(self, pm: PlanManager) -> None:
        if _NAME.fullmatch(self.name):
            (_folder(pm) / (self.name + ".json")).unlink(missing_ok=True)


def _load(pm: PlanManager, path: Path) -> Checkpoint:
    if not _NAME.fullmatch(path.stem) or path.stat().st_size > 256 * 1024:
        raise ValueError
    saved = Checkpoint(**json.loads(path.read_text(encoding="utf8")))
    if (
        saved.name != path.stem
        or not isinstance(saved.failed, dict)
        or saved.in_flight
        not in ("", "command", "file edit", "file write", "file deletion", "move", "tool call")
        or any(type(n) is not int or n < 0 for n in (saved.pending, saved.changes))
        or any(
            not _HASH.fullmatch(k)
            or not isinstance(v, str)
            or (v != "check" and check_label(v) != v)
            for k, v in saved.failed.items()
        )
        or saved.digest != fingerprint(pm, pm.plans_dir / (saved.name + ".md"), recoverable=True)
    ):
        raise ValueError
    return saved


def handle_command(repl: Any, pm: PlanManager, args: str) -> None:
    from velune.cli.execution_modes import set_execution_mode
    from velune.permissions import ExecutionMode

    command, *rest = args.split()
    if len(rest) > 1 or (rest and not _NAME.fullmatch(rest[0])):
        repl.console.print("Use /plan --status or /plan --resume [name].", markup=False)
        return
    records = []
    for path in sorted(_folder(pm).glob("*.json")):
        if rest and path.stem != rest[0]:
            continue
        try:
            records.append(_load(pm, path))
        except (OSError, ValueError, TypeError, RecursionError, RuntimeError):
            continue
    if not records:
        repl.console.print("No matching saved plan. Changed or missing plans cannot be resumed.")
        return
    if command == "--status" or len(records) != 1:
        for record in records:
            repl.console.print(f"{record.name}  {record.summary()}", markup=False)
        repl.console.print("Open one with /plan --resume NAME.")
        return
    if pm.executing:
        repl.console.print("Finish the running plan before resuming another.")
        return
    record = records[0]
    path = pm.plans_dir / (record.name + ".md")
    lock = pm.execution_lock(path)
    try:
        lock.acquire(timeout=0)
        # Refresh after acquiring the lock. A different process may have finished.
        record = _load(pm, _folder(pm) / (record.name + ".json"))
        raw = _plan_bytes(pm, path)
        text = raw.decode("utf8")
        waiting = set_status(text, WAITING)
        if hashlib.sha256(waiting.encode("utf8")).hexdigest() != record.digest:
            raise ValueError
        if parse_status(text) == EXECUTING:
            pm.replace_text(path, raw, waiting)
        pm.record(path)
    except FileLockTimeout:
        repl.console.print("Another Velune session is running this plan. No changes made.")
        return
    except (OSError, RuntimeError, ValueError, TypeError):
        repl.console.print("The plan changed while opening it. Review the file again.")
        return
    finally:
        lock.release()
    pm.status = WAITING
    repl._plan_checkpoint = record
    repl._plan_offer = False
    set_execution_mode(repl, ExecutionMode.PLAN, announce=False)
    if record.in_flight:
        repl.console.print(
            "Interrupted operation. Inspect its effects before approving. Velune will not replay it automatically."
        )
    repl.console.print(
        f"Plan waiting for approval. Review .velune/plans/{path.name}.\n"
        f"{record.summary()}. Reply approve to continue or describe revisions.",
        markup=False,
    )
