"""How the install-lifecycle commands (update, repair, uninstall, purge-data) print a result."""

from __future__ import annotations

import json

import typer

from velune.lifecycle.errors import LifecycleResult


def emit_result(result: LifecycleResult, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(result.to_dict(), indent=2))
    else:
        typer.echo(result.render_text(), err=not result.ok)
    raise typer.Exit(int(result.exit_code))
