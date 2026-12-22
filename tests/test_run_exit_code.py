"""`velune run` must exit non-zero when it could not do the task, so scripts can tell."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import typer

from velune.cli.commands import run as run_cmd


def _context(json_mode: bool) -> SimpleNamespace:
    container = MagicMock()
    container.get.return_value.refresh = AsyncMock()
    return SimpleNamespace(container=container, json_mode=json_mode, yes=True)


async def _run(json_mode: bool) -> None:
    await run_cmd._run_with_runtime(_context(json_mode), "do it", False, False, None, None)


@pytest.mark.parametrize("json_mode", [False, True])
async def test_failed_preflight_exits_1(monkeypatch, json_mode):
    monkeypatch.setattr(
        "velune.cli.commands.preflight.run_preflight_check", AsyncMock(return_value=False)
    )
    with pytest.raises(typer.Exit) as exc:
        await _run(json_mode)
    assert exc.value.exit_code == 1


@pytest.mark.parametrize("json_mode", [False, True])
async def test_router_error_exits_1(monkeypatch, json_mode):
    monkeypatch.setattr(
        "velune.cli.commands.preflight.run_preflight_check", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        "velune.swarm.setup.run_headless", AsyncMock(side_effect=RuntimeError("no model"))
    )
    monkeypatch.setattr(run_cmd, "_maybe_confirm_cost", lambda *a: None)
    with pytest.raises(typer.Exit) as exc:
        await _run(json_mode)
    assert exc.value.exit_code == 1
