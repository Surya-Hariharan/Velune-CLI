"""Project instruction files: ``VELUNE.md``, ``AGENTS.md``, ``CLAUDE.md``.

A project's standing instructions ("run tests with ``make test``", "never touch
``legacy/``") live in a Markdown file at the repository root, and Velune puts
them in front of the model on every turn. ``AGENTS.md`` and ``CLAUDE.md`` are
read too, so a repository already set up for another agent works unchanged.
A user-wide file at ``~/.velune/VELUNE.md`` comes first, for preferences that
apply to every project.

Loading never raises: a missing, unreadable or binary file is skipped, and the
chat turn proceeds without it. The text is capped so a huge file cannot crowd
the conversation out of the context window.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

_log = logging.getLogger("velune.context.instructions")

PROJECT_FILE_NAMES: tuple[str, ...] = ("VELUNE.md", "AGENTS.md", "CLAUDE.md")
PRIMARY_FILE = "VELUNE.md"

# ~4k tokens in total at ~4 characters per token; one file may use most of it.
MAX_TOTAL_CHARS = 16_000
MAX_FILE_CHARS = 12_000
_TRUNCATED = "\n\n[... truncated: the file is longer than Velune passes to the model ...]"

NOTES_HEADING = "## Notes"


@dataclass(frozen=True)
class ProjectInstructions:
    """The instruction text for one turn and the files it came from."""

    text: str = ""
    sources: tuple[Path, ...] = field(default_factory=tuple)

    def __bool__(self) -> bool:
        return bool(self.text)


# path -> (mtime_ns, size, decoded text)
_cache: dict[Path, tuple[int, int, str]] = {}


def user_instructions_path() -> Path:
    return Path.home() / ".velune" / PRIMARY_FILE


def candidate_paths(workspace: Path | None) -> list[Path]:
    """Every location that may hold instructions, in the order they are applied."""
    paths = [user_instructions_path()]
    if workspace is not None:
        paths.extend(Path(workspace) / name for name in PROJECT_FILE_NAMES)
    return paths


def _read(path: Path) -> str | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    cached = _cache.get(path)
    if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2]
    try:
        raw = path.read_bytes()
    except OSError as exc:
        _log.debug("Skipping unreadable instructions file %s: %s", path, exc)
        return None
    if b"\x00" in raw[:4096]:
        _log.debug("Skipping binary instructions file %s", path)
        return None
    text = raw.decode("utf-8", errors="replace").lstrip("﻿").strip()
    _cache[path] = (stat.st_mtime_ns, stat.st_size, text)
    return text


def load_project_instructions(workspace: Path | str | None) -> ProjectInstructions:
    """Read the instruction files that exist, deduplicated and capped. Never raises."""
    try:
        ws = Path(workspace).resolve() if workspace else None
    except (OSError, ValueError):
        ws = None
    parts: list[str] = []
    sources: list[Path] = []
    seen: set[str] = set()
    remaining = MAX_TOTAL_CHARS
    for path in candidate_paths(ws):
        if remaining <= 0:
            break
        try:
            text = _read(path)
        except Exception as exc:  # defensive: instructions must never break a turn
            _log.debug("Instructions file %s failed to load: %s", path, exc)
            continue
        if not text:
            continue
        key = text.strip()
        if key in seen:  # e.g. CLAUDE.md symlinked or copied to AGENTS.md
            continue
        seen.add(key)
        limit = min(MAX_FILE_CHARS, remaining)
        if len(text) > limit:
            text = text[:limit] + _TRUNCATED
        label = "~/.velune/VELUNE.md" if path == user_instructions_path() else path.name
        parts.append(f"### {label}\n{text}")
        sources.append(path)
        remaining -= len(text)
    if not parts:
        return ProjectInstructions()
    body = (
        "[PROJECT INSTRUCTIONS]\n"
        "Standing instructions from the user and this project. Follow them unless the user "
        "says otherwise in this conversation.\n\n" + "\n\n".join(parts)
    )
    return ProjectInstructions(text=body, sources=tuple(sources))


def append_note(workspace: Path, note: str) -> Path:
    """Add *note* as a bullet under ``## Notes`` in the workspace ``VELUNE.md``.

    Creates the file (and the section) when missing. Raises ``OSError`` on a
    write failure so the caller can tell the user.
    """
    note = " ".join(note.split())
    if not note:
        raise ValueError("empty note")
    path = Path(workspace) / PRIMARY_FILE
    existing = ""
    if path.exists():
        existing = path.read_text(encoding="utf-8", errors="replace")
    bullet = f"- {note}"
    if not existing.strip():
        content = f"# Project instructions\n\n{NOTES_HEADING}\n\n{bullet}\n"
    else:
        lines = existing.rstrip("\n").split("\n")
        try:
            start = next(i for i, ln in enumerate(lines) if ln.strip() == NOTES_HEADING)
        except StopIteration:
            content = existing.rstrip("\n") + f"\n\n{NOTES_HEADING}\n\n{bullet}\n"
        else:
            end = len(lines)
            for i in range(start + 1, len(lines)):
                if lines[i].startswith("#"):
                    end = i
                    break
            insert_at = end
            while insert_at > start + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines.insert(insert_at, bullet)
            content = "\n".join(lines) + "\n"
    path.write_text(content, encoding="utf-8")
    _cache.pop(path, None)
    return path


# ── Drafting a VELUNE.md for /init ───────────────────────────────────────────


def _commands_for(workspace: Path) -> list[tuple[str, str]]:
    """(purpose, command) pairs guessed from the build files present."""
    found: list[tuple[str, str]] = []
    if (workspace / "pyproject.toml").exists() or (workspace / "setup.py").exists():
        found.append(("Run tests", "python -m pytest"))
        try:
            text = (workspace / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if "ruff" in text:
            found.append(("Lint", "ruff check . && ruff format --check ."))
    if (workspace / "package.json").exists():
        try:
            import json

            manifest = json.loads(
                (workspace / "package.json").read_text(encoding="utf-8", errors="replace")
            )
            scripts = manifest.get("scripts", {})
            declared = str(manifest.get("packageManager", "")).partition("@")[0]
        except (OSError, ValueError, AttributeError):
            scripts, declared = {}, ""
        # Never interpolate an arbitrary manifest value into suggested commands.
        locks = {
            "pnpm-lock.yaml": "pnpm",
            "yarn.lock": "yarn",
            "bun.lock": "bun",
            "bun.lockb": "bun",
            "package-lock.json": "npm",
        }
        manager = (
            declared
            if declared in locks.values()
            else next((name for lock, name in locks.items() if (workspace / lock).is_file()), "npm")
        )
        for script in ("test", "lint", "build", "dev"):
            if isinstance(scripts, dict) and script in scripts:
                found.append((script.capitalize(), f"{manager} run {script}"))
    if (workspace / "Cargo.toml").exists():
        found += [("Run tests", "cargo test"), ("Build", "cargo build")]
    if (workspace / "go.mod").exists():
        found += [("Run tests", "go test ./..."), ("Build", "go build ./...")]
    if (workspace / "Makefile").exists():
        found.append(("Make targets", "make help  (or see the Makefile)"))
    return found


def draft_instructions(workspace: Path) -> str:
    """A starting ``VELUNE.md`` built from what is on disk. No model needed."""
    workspace = Path(workspace)
    display, language, frameworks, tests, entries = workspace.name, "", [], [], []
    try:
        from velune.repository.project_type import ProjectTypeDetector

        profile = ProjectTypeDetector().detect(workspace)
        display = profile.display_name or display
        language = profile.primary_language or ""
        frameworks = list(profile.detected_frameworks or [])
        tests = list(profile.test_directories or [])
        entries = list(profile.entry_points or [])
    except Exception as exc:
        _log.debug("Project detection failed while drafting VELUNE.md: %s", exc)

    lines = [
        f"# {workspace.name}",
        "",
        "Instructions Velune reads at the start of every turn. Keep them short and specific;",
        "edit freely. Add a quick note from the prompt with `# <note>`.",
        "",
        "## Project",
        "",
        f"- Type: {display}",
    ]
    if language:
        lines.append(f"- Primary language: {language}")
    if frameworks:
        lines.append(f"- Frameworks: {', '.join(frameworks)}")
    if entries:
        lines.append(f"- Entry points: {', '.join(entries[:5])}")
    if tests:
        lines.append(f"- Tests live in: {', '.join(tests[:5])}")

    try:
        top = sorted(
            p.name + ("/" if p.is_dir() else "")
            for p in workspace.iterdir()
            if not p.name.startswith(".") and p.name not in {"node_modules", "__pycache__"}
        )[:20]
    except OSError:
        top = []
    if top:
        lines += ["", "## Layout", ""] + [f"- `{name}`" for name in top]

    commands = _commands_for(workspace)
    if commands:
        lines += ["", "## Commands", ""] + [f"- {purpose}: `{cmd}`" for purpose, cmd in commands]

    lines += [
        "",
        "## Conventions",
        "",
        "- Match the style of the surrounding code.",
        "- Run the tests after changing code and fix failures before reporting.",
        "",
        NOTES_HEADING,
        "",
    ]
    return "\n".join(lines)
