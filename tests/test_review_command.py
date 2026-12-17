"""/review and /security-review: diff collection, task building, edge cases."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from velune.cli.handlers import review

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_not_a_repo(tmp_path):
    with pytest.raises(review.ReviewError, match="not a git repository"):
        review.collect_diff(tmp_path)


def test_clean_tree_has_nothing_to_review(repo):
    with pytest.raises(review.ReviewError, match="Nothing to review"):
        review.collect_diff(repo)


def test_uncommitted_changes_and_untracked(repo):
    (repo / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "new.py").write_text("x = 1\n", encoding="utf-8")
    bundle = review.collect_diff(repo)
    assert "-    return a + b" in bundle.diff and "+    return a - b" in bundle.diff
    assert bundle.untracked == ["new.py"]
    assert "app.py" in bundle.stat


def test_staged_changes_are_included(repo):
    (repo / "app.py").write_text("changed\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    assert "+changed" in review.collect_diff(repo).diff


def test_branch_target(repo):
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "app.py").write_text("feature work\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "feat")
    bundle = review.collect_diff(repo, "main")
    assert "+feature work" in bundle.diff
    assert "since main" in bundle.description


def test_range_and_path_targets(repo):
    (repo / "app.py").write_text("second\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "two")
    assert "+second" in review.collect_diff(repo, "HEAD~1..HEAD").diff
    (repo / "app.py").write_text("third\n", encoding="utf-8")
    assert "+third" in review.collect_diff(repo, "app.py").diff


def test_unknown_target(repo):
    with pytest.raises(review.ReviewError, match="not a file, folder, branch"):
        review.collect_diff(repo, "no-such-thing")


def test_repo_without_commits(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("a\n", encoding="utf-8")
    bundle = review.collect_diff(tmp_path)  # untracked only: still reviewable
    assert bundle.untracked == ["a.py"]


def test_huge_diff_is_truncated(repo, monkeypatch):
    monkeypatch.setattr(review, "MAX_DIFF_CHARS", 200)
    (repo / "app.py").write_text("y\n" * 5000, encoding="utf-8")
    bundle = review.collect_diff(repo)
    assert bundle.truncated and len(bundle.diff) == 200
    assert "cut at" in review.build_task(bundle)


def test_task_text_security_and_focus(repo):
    (repo / "app.py").write_text("eval(input())\n", encoding="utf-8")
    bundle = review.collect_diff(repo)
    task = review.build_task(bundle, security=True, focus="input handling")
    assert "security review" in task and "injection" in task
    assert "input handling" in task and "```diff" in task
    assert "security" not in review.build_task(bundle).split("```diff")[0].lower()


def test_parse_args():
    assert review._parse("--bg main -- auth flow") == (True, "main", "auth flow")
    assert review._parse("") == (False, "", "")


class _Console:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *args, **_kw):
        self.lines.append(" ".join(str(a) for a in args))


def _repl(workspace):
    return SimpleNamespace(
        container=SimpleNamespace(get=lambda key: str(workspace)), console=_Console()
    )


def test_run_review_calls_council_with_review_skill(repo, monkeypatch):
    calls = {}

    async def fake_execute(repl, task, **kwargs):
        calls["task"], calls["kwargs"] = task, kwargs

    monkeypatch.setattr("velune.cli.handlers.council.execute_council_task", fake_execute)
    (repo / "app.py").write_text("bug\n", encoding="utf-8")
    asyncio.run(review.cmd_security_review(_repl(repo), ""))
    assert calls["kwargs"]["skill"] == "review"
    assert calls["kwargs"]["label"].startswith("/security-review")
    assert "+bug" in calls["task"]


def test_run_review_background(repo, monkeypatch):
    calls = {}

    async def fake_bg(repl, task, **kwargs):
        calls.update(kwargs)

    monkeypatch.setattr("velune.cli.handlers.council._submit_background_job", fake_bg)
    (repo / "app.py").write_text("bug\n", encoding="utf-8")
    asyncio.run(review.cmd_review(_repl(repo), "--bg"))
    assert calls["skill"] == "review" and calls["name"].startswith("/review")


def test_run_review_reports_problems(tmp_path):
    repl = _repl(tmp_path)
    asyncio.run(review.cmd_review(repl, ""))
    assert any("not a git repository" in line for line in repl.console.lines)
