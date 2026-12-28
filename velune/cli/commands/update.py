"""``velune update`` — check for, apply, or (on Windows) schedule a newer release.

Both update and upgrade share this handler. Windows schedules supported
updates after exit. Other platforms apply updates to confirmed uv tools.
"""

from __future__ import annotations

import sys

import typer

from velune.cli.commands._result import emit_result
from velune.lifecycle.errors import ExitCode, LifecycleResult


def update_cmd(
    check: bool = typer.Option(
        False,
        "--check",
        help="Only check whether a newer release exists. Read-only; changes nothing.",
    ),
    pre: bool = typer.Option(
        False, "--pre", help="Also consider pre-releases (for this check only)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the result as JSON."),
) -> None:
    """Check for, or apply, a newer Velune release.

    Run 'velune upgrade' or 'velune update'. Add --check to preview the release.

    Windows schedules upgrades for supported uv tools, pip --user installs and
    virtual environments once all Velune windows close. The next launch reports
    the result. Other platforms can upgrade eligible uv tools directly.

    Exit codes: 0 current, scheduled or updated, 10 update available, 3 refused,
    4 index unavailable, 8 busy, 1 failed, 9 uncertain or partial (read recovery
    instructions), 2 bad usage, 130 cancelled.
    """
    if not check:
        if pre:
            emit_result(
                LifecycleResult(
                    "update",
                    exit_code=ExitCode.USAGE,
                    message="--pre only works with --check; applying a pre-release is not supported.",
                    recovery="Use 'velune update --check --pre' to see whether one exists.",
                ),
                json_output,
            )
            return
        if sys.platform == "win32":
            # Windows cannot replace a running installation (safety.py, P2.0), and this
            # command *is* a running Velune. Hand the update to the post-exit helper, which
            # starts as soon as this process and every other Velune window have exited.
            from velune.lifecycle.autoupdate import run_scheduled_update

            emit_result(run_scheduled_update(), json_output)
            return
        from velune.lifecycle.apply import run_update

        emit_result(run_update(), json_output)
        return

    from velune.lifecycle.check import run_update_check

    emit_result(run_update_check(include_prereleases=pre), json_output)
