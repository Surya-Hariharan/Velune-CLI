"""``velune setup``: the setup wizard.

The first run goes through every stage, or continues where it stopped. Once setup is complete it
opens at the providers, which is what people come back to change.
"""

from __future__ import annotations

import typer

from velune.cli.context import CLIContext
from velune.cli.interactive.tty import is_interactive_tty
from velune.cli.onboarding import _STAGE_NAMES, load_stage_progress, run_onboarding

_PROVIDERS_STAGE = _STAGE_NAMES.index("configure_providers")


def _start_stage(restart: bool, stage: int) -> int:
    if stage:
        return stage - 1
    if restart:
        return 0
    done = load_stage_progress()
    return next((i for i, name in enumerate(_STAGE_NAMES) if name not in done), _PROVIDERS_STAGE)


def setup_command(
    ctx: typer.Context,
    restart: bool = typer.Option(False, "--restart", help="Go through every stage again."),
    stage: int = typer.Option(
        0, "--stage", "-s", min=0, max=len(_STAGE_NAMES), help="Open at this stage (1–8)."
    ),
) -> None:
    """Run the setup wizard: providers, models and this project."""
    cli_ctx: CLIContext = ctx.obj
    if not isinstance(cli_ctx, CLIContext):
        raise typer.BadParameter("CLI context was not properly initialized")

    if not is_interactive_tty():
        typer.echo(
            "velune setup needs an interactive terminal. Set provider API keys via"
            " environment variables instead (see `velune doctor` for what's missing)."
        )
        raise typer.Exit(1)

    run_onboarding(cli_ctx.runtime, start_stage=_start_stage(restart, stage))
    typer.echo("Run `velune` in your project to start.")
