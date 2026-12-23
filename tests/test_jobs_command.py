"""``/jobs``: how many are running, the table, and cancelling."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from velune.cli.handlers.council import cmd_jobs
from velune.core.task_registry import JobRecord, JobRegistry, JobStatus


@pytest.fixture
def repl():
    registry = JobRegistry()
    for number, (kind, status) in enumerate(
        [
            ("task", JobStatus.RUNNING),
            ("shell", JobStatus.RUNNING),
            ("shell", JobStatus.PENDING),
            ("shell", JobStatus.COMPLETED),
            ("task", JobStatus.FAILED),
        ]
    ):
        registry.register(JobRecord(f"job-{number}", f"work {number}", kind=kind, status=status))
    return SimpleNamespace(console=Console(file=io.StringIO(), width=200), _job_registry=registry)


async def run(repl, args: str = "") -> str:
    repl.console.file.seek(0)
    repl.console.file.truncate()
    await cmd_jobs(repl, args)
    return repl.console.file.getvalue()


async def test_the_count_comes_first(repl):
    out = await run(repl)
    assert out.splitlines()[0].strip() == "2 running · 1 waiting · 2 finished"
    assert "work 4" in out


async def test_the_count_follows_the_filter(repl):
    out = await run(repl, "shell")
    assert out.splitlines()[0].strip() == "1 running · 1 waiting · 1 finished"
    assert "work 0" not in out


async def test_no_jobs_is_zero_running(repl):
    assert "0 running" in await run(repl, "cognition")


async def test_brackets_in_a_command_do_not_break_the_table(repl):
    repl._job_registry.register(
        JobRecord("job-9", "shell:ls [/x]", kind="shell", result_preview="[/bold] done")
    )
    out = await run(repl)
    assert "shell:ls [/x]" in out and "[/bold] done" in out


async def test_cancel_stops_only_unfinished_jobs(repl):
    assert "Cancelled" in await run(repl, "cancel job-0")
    assert repl._job_registry.get("job-0").status is JobStatus.CANCELLED
    assert "Cancelled" in await run(repl, "cancel job-2")
    assert "already finished" in await run(repl, "cancel job-3")
    assert repl._job_registry.get("job-3").status is JobStatus.COMPLETED
    assert "not found" in await run(repl, "cancel job-77")
