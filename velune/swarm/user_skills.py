"""Create and delete the user's own skills in ``~/.velune/skills``.

No UI here: ``/skills`` asks the questions and prints the results. Everything is checked
before anything is written, and an existing skill is never overwritten.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from velune.plugins.declarative.command import _FRONTMATTER_RE
from velune.plugins.declarative.paths import is_within
from velune.swarm.library import (
    LibraryError,
    Skill,
    SkillLibrary,
    parse_skill_text,
    read_text,
    split_frontmatter,
)

MAX_SKILL_BYTES = 100 * 1024
_DESCRIPTION_CHARS = 200


@dataclass(frozen=True)
class Draft:
    """Skill text the user gave. ``slug`` is empty when nothing in it names the skill."""

    text: str
    slug: str
    skipped: tuple[str, ...] = ()  # files next to the source SKILL.md, which are not copied


def skills_root() -> Path:
    return Path.home() / ".velune" / "skills"


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def is_contents(given: str) -> bool:
    """True when *given* is a skill's text, False when it is a path to one."""
    given = given.strip()
    return "\n" in given or "\r" in given or given.startswith("---")


def read_draft(given: str, workspace: Path) -> Draft:
    """Turn what the user typed, contents or a path, into a draft."""
    if is_contents(given):
        text = given.strip().lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
        _check_size(len(text.encode("utf-8")))
        name = ""
        if _FRONTMATTER_RE.match(text):
            name = str(split_frontmatter(text, "the skill")[0].get("name") or "")
        return Draft(text, slugify(name))
    return _read_path(given, workspace)


def _read_path(given: str, workspace: Path) -> Draft:
    try:
        path = Path(given.strip().strip("\"'")).expanduser()
        path = path if path.is_absolute() else workspace / path
        if path.is_dir():
            path = path / "SKILL.md"
        if not path.is_file():
            raise LibraryError(f"there is no skill file at {path}")
        if path.suffix.lower() != ".md":
            raise LibraryError(f"{path.name} is not a Markdown (.md) file")
        _check_size(path.stat().st_size)
        skipped: tuple[str, ...] = ()
        name = path.stem
        if path.name.lower() == "skill.md":
            path = path.resolve()  # so "." still has a folder name
            name = path.parent.name
            skipped = tuple(sorted(p.name for p in path.parent.iterdir() if p.name != path.name))
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, LibraryError):
            raise
        raise LibraryError(f"cannot read that path: {exc}") from exc
    return Draft(read_text(path).strip(), slugify(name), skipped)


def _check_size(size: int) -> None:
    if size > MAX_SKILL_BYTES:
        raise LibraryError(f"a skill can be at most {MAX_SKILL_BYTES // 1024} KB")


def _with_frontmatter(text: str, slug: str) -> str:
    """Add a name and description to plain instructions."""
    if text.startswith("---") or not text.strip():
        return text
    first = next(line for line in text.splitlines() if line.strip())
    description = first.strip().lstrip("#").strip()[:_DESCRIPTION_CHARS]
    # A JSON string is also a valid YAML string, whatever characters it holds.
    head = f"name: {slug}\ndescription: {json.dumps(description, ensure_ascii=False)}"
    return f"---\n{head}\n---\n{text}"


def create(draft: Draft, library: SkillLibrary) -> Skill:
    """Check *draft* and save it as ``~/.velune/skills/<slug>/SKILL.md``."""
    from velune.tools.filesystem.mutation import ABSENT, atomic_write

    if not draft.slug:
        raise LibraryError("the skill needs a name with letters or digits")
    path = skills_root() / draft.slug / "SKILL.md"
    text = _with_frontmatter(draft.text, draft.slug)
    skill = parse_skill_text(text, draft.slug, "user", path)
    if (existing := library.skill(draft.slug)) is not None:
        raise LibraryError(f"a skill named '{draft.slug}' already exists ({existing.source})")
    if path.parent.exists():
        raise LibraryError(f"{path.parent} already exists; delete it first")
    try:
        atomic_write(path, text.rstrip().encode("utf-8") + b"\n", expected_sha256=ABSENT)
    except (OSError, RuntimeError, ValueError) as exc:
        raise LibraryError(f"could not save the skill: {exc}") from exc
    return skill


def user_folders() -> list[Path]:
    """Every folder in the user's skills folder, including ones that fail to load."""
    try:
        return sorted(p for p in skills_root().iterdir() if p.is_dir())
    except OSError:
        return []


def find_folder(name: str) -> Path | None:
    """The user's skill folder called *name*, matched against what is really there."""
    wanted = name.strip().lower()
    folder = next((p for p in user_folders() if p.name.lower() == wanted), None)
    if folder is not None:
        _check_own(folder)
    return folder


def _check_own(folder: Path) -> None:
    root = skills_root()
    if folder.parent != root or folder.is_symlink() or not is_within(folder, root):
        raise LibraryError(f"{folder} is a link to somewhere else; remove it by hand")


def delete(folder: Path) -> None:
    """Delete one skill folder that lies directly in the user's skills folder."""
    _check_own(folder)
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        raise LibraryError(f"could not delete {folder}: {exc}") from exc
