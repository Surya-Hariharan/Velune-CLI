"""Git tracking, commit history, and code blame metrics."""

import subprocess
from pathlib import Path


class GitTracker:
    """Direct Git integration for capturing branch topology, blames, and commit volatility."""

    def __init__(self, root_path: Path) -> None:
        self.root_path = root_path.resolve()
        self.is_git = (self.root_path / ".git").exists()
        # Lazy import breaks the circular dependency:
        # repository.tracker → execution (via __init__) → rollback → repository.tracker
        from velune.execution.path_guard import PathGuard

        self._guard = PathGuard(self.root_path)

    def get_active_branch(self) -> str:
        """Returns the name of the currently checked out Git branch."""
        if not self.is_git:
            return "non-git"
        try:
            res = self._run_git(["rev-parse", "--abbrev-ref", "HEAD"])
            return res.strip()
        except Exception:
            return "unknown"

    def get_uncommitted_changes(self) -> list[str]:
        """Lists all unstaged, staged, or untracked changes in the workspace."""
        if not self.is_git:
            return []
        try:
            res = self._run_git(["status", "--porcelain"])
            changes = []
            for line in res.splitlines():
                if len(line) > 3:
                    # Status code is first two characters, then space, then file path
                    changes.append(line[3:].strip())
            return changes
        except Exception:
            return []

    def get_recent_commits(self, limit: int = 10) -> list[dict[str, str]]:
        """Retrieves a list of recent commits with metadata."""
        if not self.is_git:
            return []
        try:
            # Format: hash | author | date | subject
            res = self._run_git(
                ["log", "-n", str(limit), "--pretty=format:%H|%an|%ad|%s", "--date=short"]
            )
            commits = []
            for line in res.splitlines():
                parts = line.split("|")
                if len(parts) >= 4:
                    commits.append(
                        {
                            "hash": parts[0],
                            "author": parts[1],
                            "date": parts[2],
                            "subject": parts[3],
                        }
                    )
            return commits
        except Exception:
            return []

    def _run_git(self, args: list[str]) -> str:
        """Helper to safely execute git subprocess commands in the repository root."""
        cmd = ["git"] + args
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            cwd=self.root_path,
            capture_output=True,
            text=True,
            check=True,
            encoding="utf-8",
            errors="ignore",
        )
        return res.stdout

    def get_all_file_volatility(self, days: int = 90) -> dict[str, int]:
        """Get commit counts for ALL files in a single git log call.

        Returns:
            dict mapping relative file path → commit count in last {days} days.
            Empty dict if not a git repo.
        """
        if not self.is_git:
            return {}
        try:
            result = self._run_git(
                [
                    "log",
                    f"--since={days} days ago",
                    "--pretty=format:",
                    "--name-only",
                ]
            )

            counts: dict[str, int] = {}
            for line in result.splitlines():
                line = line.strip()
                if line:  # Skip empty lines (between commits)
                    # Normalize paths to use forward-slashes (consistent across all platforms)
                    normalized_line = line.replace("\\", "/")
                    counts[normalized_line] = counts.get(normalized_line, 0) + 1
            return counts
        except subprocess.CalledProcessError as e:
            import logging

            logging.getLogger("velune.repository.tracker").warning(
                "Git log batch volatility failed with process error: %s", e
            )
            return {}
        except Exception as e:
            import logging

            logging.getLogger("velune.repository.tracker").error(
                "Unexpected error in get_all_file_volatility: %s", e
            )
            return {}

    def get_co_change_clusters(
        self, days: int = 90, min_shared_commits: int = 2, max_files_per_commit: int = 20
    ) -> list[tuple[str, str, int]]:
        """Files that repeatedly change together — often a better module
        boundary signal than folder structure (docs/
        repository-intelligence-baseline.md's Repository Evolution
        discussion: "co-change clusters... often reveal true module
        boundaries better than folder structure does").

        Uses the same ``git log --name-only`` call shape as
        ``get_all_file_volatility``, but groups lines back into their
        per-commit boundaries (a blank line separates commits, since
        ``--pretty=format:`` emits nothing for the commit header itself)
        instead of flattening into one global count.

        Commits touching more than *max_files_per_commit* files are
        skipped — a repo-wide rename/formatting sweep would otherwise
        connect every pair of files in the repo, drowning out genuine
        co-change signal in noise.

        Returns ``(file_a, file_b, shared_commit_count)`` tuples, sorted by
        count descending, for pairs meeting *min_shared_commits*. Empty
        list if not a git repo.
        """
        if not self.is_git:
            return []
        try:
            result = self._run_git(
                ["log", f"--since={days} days ago", "--pretty=format:", "--name-only"]
            )
        except (subprocess.CalledProcessError, Exception):
            return []

        pair_counts: dict[tuple[str, str], int] = {}
        current_commit_files: list[str] = []

        def _flush() -> None:
            if 0 < len(current_commit_files) <= max_files_per_commit:
                files = sorted(set(current_commit_files))
                for i, a in enumerate(files):
                    for b in files[i + 1 :]:
                        key = (a, b)
                        pair_counts[key] = pair_counts.get(key, 0) + 1

        for line in result.splitlines():
            line = line.strip()
            if not line:
                _flush()
                current_commit_files = []
                continue
            current_commit_files.append(line.replace("\\", "/"))
        _flush()  # the last commit has no trailing blank line to trigger this

        clusters = [
            (a, b, count) for (a, b), count in pair_counts.items() if count >= min_shared_commits
        ]
        clusters.sort(key=lambda t: t[2], reverse=True)
        return clusters
