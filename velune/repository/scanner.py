"""Gitignore-aware file scanner for workspace discovery.

Previously used broken fnmatch-based pattern matching that:
  - Did not handle ** glob patterns
  - Did not handle leading-/ (root-anchored) gitignore patterns
  - Did not handle negation patterns (!pattern)
  - Incorrectly matched patterns against individual path components causing
    false-positives (e.g. a pattern 'test' would exclude any path that has
    a component named 'test', even if the user put 'test' in .gitignore to
    exclude a specific top-level file)

Now uses pathspec (already a Velune dependency) which implements the full
gitignore specification including **, negation, and directory-only patterns.

Both .gitignore (at workspace root) and .veluneignore are read.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import sys
import threading
import time
from collections.abc import Collection
from pathlib import Path
from typing import Any

from velune.repository.schemas import EXTENSION_LANGUAGE_MAP
from velune.tools.filesystem.ignore import is_link

logger = logging.getLogger("velune.repository.scanner")

# -------------------------------------------------------------------------
# Hard-coded always-skip patterns — applied regardless of .gitignore.
# These are patterns so universally unwanted that we bake them in.
# -------------------------------------------------------------------------
_HARDCODED_PATTERNS: list[str] = [
    # VCS internals
    ".git/",
    ".hg/",
    ".svn/",
    ".fossil/",
    # Python compiled / build
    "__pycache__/",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*.egg-info/",
    "*.egg",
    # Virtual environments (very common names)
    ".venv/",
    "venv/",
    "env/",
    ".env/",
    # Node
    "node_modules/",
    ".npm/",
    ".yarn/",
    # Vendored/third-party dependency code copied into the repo — not
    # first-party, and exactly the kind of directory a size/content guard
    # alone doesn't reliably catch since it can contain many small files as
    # readily as one huge one (baseline §6.4/§8, Recommendation 2). Treated
    # the same as node_modules: excluded from discovery entirely, not merely
    # marked opaque.
    "vendor/",
    "vendored/",
    "third_party/",
    "thirdparty/",
    # JS/TS build outputs
    ".next/",
    ".nuxt/",
    ".output/",
    ".turbo/",
    # Tool caches
    ".mypy_cache/",
    ".ruff_cache/",
    ".pytest_cache/",
    ".tox/",
    ".nox/",
    # Velune internals
    ".velune/",
    # Coverage
    "htmlcov/",
    "*.lcov",
    # IDE / OS noise
    ".DS_Store",
    "Thumbs.db",
    ".idea/",
    # Minified/generated assets (not useful as context)
    "*.min.js",
    "*.min.css",
    # Binary / large media
    "*.so",
    "*.dylib",
    "*.dll",
    "*.exe",
    "*.wasm",
    "*.class",
    "*.jpg",
    "*.jpeg",
    "*.png",
    "*.gif",
    "*.bmp",
    "*.ico",
    "*.webp",
    "*.mp4",
    "*.mov",
    "*.avi",
    "*.zip",
    "*.tar.gz",
    "*.tar",
    "*.gz",
    "*.7z",
    "*.rar",
    # Databases / data dumps
    "*.db",
    "*.sqlite",
    "*.sqlite3",
    "*.parquet",
]

# Source code extensions Velune indexes for symbol/route extraction.
# Derived from schemas.EXTENSION_LANGUAGE_MAP — the single source of truth
# shared with RepositorySnapshotParser.language detection, so discovery and
# classification can never silently disagree about what an extension is.
# Kept here as the canonical *name* (incremental_indexer imports this).
CODE_EXTENSIONS: frozenset[str] = frozenset(EXTENSION_LANGUAGE_MAP.keys())


def unsafe_index_root_reason(root: Path) -> str | None:
    """Return a human-readable reason if *root* must never be recursively indexed.

    Auto-indexing the user's home directory or a filesystem/drive root walks and
    hashes an unbounded tree (OneDrive, Documents, AppData, …), which can stall
    startup indefinitely. The REPL should still launch in such directories — it
    just must not crawl them. Returns ``None`` for ordinary project directories.
    """
    try:
        resolved = root.resolve()
    except Exception:
        return None
    try:
        if resolved == Path.home().resolve():
            return "your home directory"
    except Exception:
        pass
    if resolved.parent == resolved:  # drive/filesystem root: C:\, D:\, /
        return "a filesystem root"
    return None


def _entry_is_link(entry: os.DirEntry[str]) -> bool:
    """True for a symlink or a Windows junction, from what the directory listing already holds."""
    if entry.is_symlink():
        return True
    # is_symlink() is False for a junction. This stat is free on Windows, and only there.
    return sys.platform == "win32" and is_link(entry.stat(follow_symlinks=False))


class FilesystemScanner:
    """Discovers source files inside a workspace, respecting gitignore rules.

    Uses ``pathspec`` for full gitignore-spec compliance:
      - Supports ``**`` double-star patterns
      - Supports root-anchored patterns (``/dist``)
      - Supports negation (``!important.py``)
      - Supports directory-only patterns (``dist/``)

    Pattern priority (later entries can override earlier via negation):
      1. Hard-coded always-skip patterns (VCS dirs, compiled files, etc.)
      2. Workspace ``.gitignore``
      3. Workspace ``.veluneignore`` (highest priority — user overrides)
    """

    # Class-level defaults so a scanner built without ``__init__`` (tests do this to
    # inject a fake tree) still walks unbounded instead of raising.
    #: True when the last :meth:`scan` stopped early (deadline or cancel).
    truncated: bool = False
    _deadline: float | None = None
    _cancel: threading.Event | None = None
    _git_timeout: float = 15.0
    _matcher: Any = None

    def __init__(
        self,
        root_path: Path,
        *,
        git_timeout: float = 15.0,
        ignore: Any = None,
    ) -> None:
        """*ignore* is a shared hierarchical matcher (``velune.tools.filesystem.ignore``).

        With it the scanner defers every ignore decision to that matcher, so a file tool
        and its discovery walk cannot disagree, and no ``git`` process is started. Without
        it (indexing) the scanner builds its own rules as before.
        """
        self.root_path = root_path.resolve()
        # ``git ls-files`` runs while the ignore spec is built. A hung git (a huge
        # or network-mounted tree) must not hang the caller with it.
        self._git_timeout = git_timeout
        self._matcher = ignore
        self._spec = None if ignore is not None else self._build_spec()

    # ------------------------------------------------------------------
    # Public API (unchanged signature for backward compat)
    # ------------------------------------------------------------------

    def is_ignored(self, path: Path) -> bool:
        """Return True when *path* should be excluded from indexing."""
        if self._matcher is not None:
            return self._ignored_by_matcher(path)
        try:
            rel = path.resolve().relative_to(self.root_path)
        except ValueError:
            return True  # outside workspace root → skip

        rel_posix = rel.as_posix()

        # pathspec matches directories more reliably with a trailing slash
        if path.is_dir():
            return self._spec.match_file(rel_posix + "/") or self._spec.match_file(rel_posix)

        return self._spec.match_file(rel_posix)

    def _ignored_by_matcher(self, path: Path) -> bool:
        """Shared-matcher decision, with one rule for links.

        A symlink or junction to a *directory* is never followed (find_files does the same):
        a directory is reached by one path only, a link cannot loop, and nothing leads out of
        the root. A link to a file is listed unless it points outside the workspace, which
        the matcher itself refuses.
        """
        try:
            info = os.lstat(path)
        except OSError:
            return True
        if is_link(info) and os.path.isdir(path):
            return True
        return bool(self._matcher.is_ignored(path, info=info))  # type: ignore[union-attr]

    def scan(
        self,
        extensions: list[str] | None = None,
        *,
        deadline: float | None = None,
        cancel: threading.Event | None = None,
        name_pattern: str | None = None,
    ) -> list[Path]:
        """Scan the workspace recursively and return all valid files.

        *name_pattern* also accepts files whose name matches this glob, whatever
        their extension (``Dockerfile*``). It has no effect without *extensions*.

        With *deadline* (a ``time.monotonic()`` value) or *cancel*, the walk stops
        at the next entry once either trips and returns what it has found so far;
        :attr:`truncated` then tells the caller the list is incomplete.
        """
        self.truncated = False
        self._deadline = deadline
        self._cancel = cancel
        files: list[Path] = []
        # Tracks resolved real directory paths already entered, so a symlink
        # cycle (or two links into the same real directory) can't recurse
        # forever or double-count files.
        visited_dirs: set[Path] = {self.root_path}
        wanted = None if extensions is None else frozenset(extensions)
        if self._matcher is None:
            self._scan_for_index(self.root_path, "", wanted, name_pattern, files, visited_dirs)
        else:
            self._recursive_scan(self.root_path, wanted, files, visited_dirs, name_pattern)
        return files

    def scan_code_files(self) -> list[Path]:
        """Scan for all recognised source-code extensions."""
        return self.scan(list(CODE_EXTENSIONS))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_spec(self):
        """Build a combined pathspec from hardcoded patterns + .gitignore + .veluneignore."""
        try:
            import pathspec  # already a Velune dependency
        except ImportError:
            logger.warning(
                "pathspec not available — falling back to basic ignore rules. "
                "Install it with: pip install pathspec"
            )
            return _FallbackSpec(self.root_path)

        patterns: list[str] = list(_HARDCODED_PATTERNS)

        # Layer 2: workspace .gitignore
        patterns.extend(self._read_ignore_file(self.root_path / ".gitignore"))

        # Layer 3: workspace .veluneignore (highest priority)
        patterns.extend(self._read_ignore_file(self.root_path / ".veluneignore"))

        # Also read nested .gitignore files (important for monorepos)
        for nested in self._find_nested_gitignores():
            try:
                rel_dir = nested.parent.relative_to(self.root_path).as_posix()
                for line in self._read_ignore_file(nested):
                    if line.startswith("!"):
                        # Negation: prefix to scope it
                        patterns.append(f"!{rel_dir}/{line[1:]}")
                    elif line.startswith("/"):
                        # Root-anchored relative to the sub-dir
                        patterns.append(f"{rel_dir}{line}")
                    else:
                        patterns.append(f"{rel_dir}/{line}")
            except Exception:
                pass

        return pathspec.PathSpec.from_lines("gitignore", patterns)

    def _read_ignore_file(self, path: Path) -> list[str]:
        """Read an ignore file and return non-comment, non-empty lines."""
        if not path.is_file():
            return []
        try:
            lines = []
            for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = raw.strip()
                if stripped and not stripped.startswith("#"):
                    lines.append(stripped)
            return lines
        except Exception:
            return []

    def _find_nested_gitignores(self) -> list[Path]:
        """Find .gitignore files in subdirectories."""
        found: list[Path] = []
        import subprocess

        try:
            res = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard", "**/.gitignore"],
                stdin=subprocess.DEVNULL,
                cwd=str(self.root_path),
                capture_output=True,
                text=True,
                check=True,
                encoding="utf-8",
                errors="replace",
                timeout=self._git_timeout,
            )
            for line in res.stdout.splitlines():
                if not line.strip():
                    continue
                p = self.root_path / line.strip()
                if p != self.root_path / ".gitignore":
                    found.append(p)
        except Exception:
            pass
        return found

    def _should_stop(self) -> bool:
        if (self._cancel is not None and self._cancel.is_set()) or (
            self._deadline is not None and time.monotonic() > self._deadline
        ):
            self.truncated = True
            return True
        return False

    @staticmethod
    def _wanted(item: Path, extensions: Collection[str] | None, name_pattern: str | None) -> bool:
        if extensions is None or item.suffix.lower() in extensions:
            return True
        return name_pattern is not None and fnmatch.fnmatch(item.name, name_pattern)

    def _scan_for_index(
        self,
        current_dir: Path,
        rel_prefix: str,
        extensions: Collection[str] | None,
        name_pattern: str | None,
        accumulator: list[Path],
        visited_dirs: set[Path],
    ) -> None:
        """The walk behind indexing: :meth:`_recursive_scan` without its per-entry system calls.

        ``os.scandir`` already says what each entry is, and an entry that is not a link sits
        where its parent does, so neither ``stat`` nor ``resolve`` is needed for it. Links keep
        the slow route, which follows them to their real path.

        *rel_prefix* is the real, workspace-relative path of *current_dir*: empty for the root,
        otherwise ending in ``/``. Ignore rules are matched against it.
        """
        try:
            with os.scandir(current_dir) as entries:
                # Path order, for the same deterministic result as sorting Path objects.
                items = sorted(
                    ((current_dir / e.name, e) for e in entries), key=lambda pair: pair[0]
                )
            for item, entry in items:
                if self._should_stop():
                    return
                if _entry_is_link(entry):
                    if self.is_ignored(item):
                        continue
                    if item.is_dir():
                        try:
                            real_dir = item.resolve()
                            rel = real_dir.relative_to(self.root_path).as_posix()
                        except (OSError, ValueError):
                            continue  # broken, or leads outside the workspace
                        if real_dir not in visited_dirs:
                            visited_dirs.add(real_dir)
                            prefix = "" if rel == "." else rel + "/"
                            self._scan_for_index(
                                item, prefix, extensions, name_pattern, accumulator, visited_dirs
                            )
                    elif item.is_file() and self._wanted(item, extensions, name_pattern):
                        accumulator.append(item)
                    continue

                rel = rel_prefix + entry.name
                if entry.is_dir():
                    if self._spec.match_file(rel + "/") or self._spec.match_file(rel):
                        continue
                    real_dir = self.root_path / rel
                    if real_dir in visited_dirs:
                        continue  # already reached through a link
                    visited_dirs.add(real_dir)
                    self._scan_for_index(
                        item, rel + "/", extensions, name_pattern, accumulator, visited_dirs
                    )
                elif (
                    self._wanted(item, extensions, name_pattern)
                    and not self._spec.match_file(rel)
                    and entry.is_file()
                ):
                    accumulator.append(item)
        except PermissionError:
            pass

    def _recursive_scan(
        self,
        current_dir: Path,
        extensions: Collection[str] | None,
        accumulator: list[Path],
        visited_dirs: set[Path],
        name_pattern: str | None = None,
    ) -> None:
        """Recurse through directories, skipping ignored items and symlink cycles."""
        try:
            for item in sorted(current_dir.iterdir()):  # sorted for deterministic order
                if self._should_stop():
                    return
                if self.is_ignored(item):
                    continue
                if item.is_dir():
                    try:
                        real_dir = item.resolve()
                    except OSError:
                        continue  # broken symlink
                    if real_dir in visited_dirs:
                        continue  # symlink cycle, or already reached via another path
                    visited_dirs.add(real_dir)
                    self._recursive_scan(item, extensions, accumulator, visited_dirs, name_pattern)
                elif item.is_file():
                    if self._wanted(item, extensions, name_pattern):
                        accumulator.append(item)
        except PermissionError:
            pass


class _FallbackSpec:
    """Minimal fallback when pathspec is not installed."""

    def __init__(self, root: Path) -> None:
        self._skip_names = {
            ".git",
            "__pycache__",
            "node_modules",
            ".venv",
            "venv",
            "dist",
            "build",
            ".velune",
            ".next",
            ".nuxt",
        }

    def match_file(self, path: str) -> bool:
        parts = path.replace("\\", "/").rstrip("/").split("/")
        return any(
            p in self._skip_names or p.endswith(".pyc") or p.endswith(".egg-info") for p in parts
        )


# ---------------------------------------------------------------------------
# Backwards-compat alias: DEFAULT_VELUNEIGNORE was a doc-only constant —
# kept here so any external code that imported it still compiles.
# ---------------------------------------------------------------------------
DEFAULT_VELUNEIGNORE = "\n".join(_HARDCODED_PATTERNS)
