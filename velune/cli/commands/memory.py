"""Inspect and clear Velune memory tiers."""

from __future__ import annotations

import typer
from rich.console import Console

from velune.cli.context import CLIContext
from velune.cli.display.memory_view import MemoryDisplayView

console = Console()
memory_cmd = typer.Typer(help="Inspect or clear AI memory tiers.")


@memory_cmd.command("stats")
def memory_stats(ctx: typer.Context) -> None:
    """Show live memory health plus registered policy configuration.

    Health metrics (session/index counts, queue depth, store size) come from
    ``MemoryLifecycleManager.health()`` — the same call ``velune doctor`` and
    the REPL's ``/memory`` use, so all three agree on the numbers.
    """
    cli_context = ctx.obj
    if not isinstance(cli_context, CLIContext):
        raise typer.BadParameter("CLI context was not properly initialized")

    from velune.core.event_loop import submit

    submit(_memory_stats_async(cli_context))


async def _memory_stats_async(cli_context: CLIContext) -> None:
    stats = {"workspace": str(cli_context.workspace)}

    health = None
    lifecycle = cli_context.container.get("runtime.lifecycle")
    try:
        await lifecycle.startup()
        manager = cli_context.container.get("runtime.memory_lifecycle")
        if manager:
            health = await manager.health()
    except Exception as exc:
        if not cli_context.json_mode:
            console.print(f"[yellow]Could not read live memory health: {exc}[/yellow]")
    finally:
        # Without this, the SQLite pool / LanceDB store / embedding pipeline
        # startup() just opened above keep background tasks alive and the
        # process never exits — memory_inspect (right below) has the same
        # startup()/shutdown() pairing for the same reason.
        await lifecycle.shutdown()

    if cli_context.json_mode:
        import json

        payload = dict(stats)
        if health is not None:
            payload["health"] = health.to_dict()
        print(json.dumps(payload))
        return

    display = MemoryDisplayView(console)
    if health is not None:
        display.render_memory_health(health)
    display.render_memory_architecture(stats)


@memory_cmd.command("inspect")
def memory_inspect(
    ctx: typer.Context,
    tier: str = typer.Option(
        "all", "--tier", "-t", help="Memory tier to inspect (working, episodic, all)"
    ),
    limit: int = typer.Option(10, "--limit", "-l", min=1, help="Number of records to show"),
    session_id: str = typer.Option(
        "", "--session", "-s", help="Filter by session ID (empty = all)"
    ),
) -> None:
    """Show recent memory records, optionally for a single session."""
    cli_context = ctx.obj
    if not isinstance(cli_context, CLIContext):
        raise typer.BadParameter("CLI context was not properly initialized")

    from velune.core.event_loop import submit

    submit(_memory_inspect_async(cli_context, _memory_tier(tier), limit, session_id))


async def _memory_inspect_async(
    cli_context: CLIContext,
    tier: str,
    limit: int,
    session_id: str,
) -> None:
    container = cli_context.container
    lifecycle = container.get("runtime.lifecycle")

    records: list[dict] = []
    errors: list[str] = []
    try:
        await lifecycle.startup()
        if tier in ("working", "all"):
            try:
                working = container.get("runtime.working_memory")
                turns = [
                    turn
                    for turn in working.get_turns()
                    if not session_id or turn.session_id == session_id
                ]
                records.extend(
                    _memory_record(
                        f"wrk-{turn.timestamp:.0f}",
                        "working",
                        turn.role,
                        turn.content,
                        turn.session_id,
                    )
                    for turn in turns[-limit:]
                )
            except Exception as exc:
                errors.append(f"working: {exc}")

        if tier in ("episodic", "all"):
            try:
                episodic = container.get("runtime.episodic_session_memory")
                for turn_id, saved_session, role, content in await episodic.inspect_turns(
                    session_id, limit
                ):
                    records.append(
                        _memory_record(f"eps-{turn_id}", "episodic", role, content, saved_session)
                    )
            except Exception as exc:
                errors.append(f"episodic: {exc}")
    finally:
        await lifecycle.shutdown()

    if cli_context.json_mode:
        import json

        payload: dict[str, list] = {"records": records[:limit]}
        if errors:
            payload["errors"] = errors
        print(json.dumps(payload))
    else:
        for error in errors:
            console.print(f"Could not read memory ({error}).", markup=False)
        display = MemoryDisplayView(console)
        if records:
            display.render_memory_records_table(records[:limit], tier)
        elif not errors:
            scope = f" for session '{session_id}'" if session_id else ""
            console.print(f"No memory records found{scope}.", style="dim", markup=False)


def _memory_record(turn_id: str, tier: str, role: str, content: str, session_id: str) -> dict:
    return {
        "id": turn_id,
        "tier": tier,
        "importance": 0.0,
        "content_preview": content[:120] + "…" if len(content) > 120 else content,
        "status": role,
        "session_id": session_id,
    }


@memory_cmd.command("clear")
def memory_clear(
    ctx: typer.Context,
    tier: str = typer.Argument(..., help="Memory tier to clear (working, episodic, all)"),
    session_id: str = typer.Option("default", "--session", "-s", help="Session ID to clear"),
    confirm: bool = typer.Option(False, "--confirm", "-y", help="Skip safety prompt"),
) -> None:
    """Clear working memory or SQLite history for one session.

    Saved transcripts and semantic memory are stored separately.
    """
    cli_context = ctx.obj
    if not isinstance(cli_context, CLIContext):
        raise typer.BadParameter("CLI context was not properly initialized")

    tier = _memory_tier(tier)
    if tier in ("episodic", "all") and not session_id.strip():
        raise typer.BadParameter("A session ID is required.", param_hint="--session")

    if not cli_context.json_mode and not confirm:
        typer.confirm(
            f"Are you sure you want to purge '{tier}' memory tier"
            + (f" for session '{session_id}'" if session_id else "")
            + "?",
            abort=True,
        )

    from velune.core.event_loop import submit

    submit(_memory_clear_async(cli_context, tier, session_id))


async def _memory_clear_async(cli_context: CLIContext, tier: str, session_id: str) -> None:
    container = cli_context.container
    lifecycle = container.get("runtime.lifecycle")
    cleared: list[str] = []
    errors: list[str] = []
    try:
        await lifecycle.startup()
        if tier in ("working", "all"):
            try:
                working = container.get("runtime.working_memory")
                if working.get_turns():
                    working.clear()
                    cleared.append("working")
            except Exception as exc:
                errors.append(f"working: {exc}")

        if tier in ("episodic", "all"):
            try:
                episodic = container.get("runtime.episodic_session_memory")
                if await episodic.clear_session(session_id):
                    cleared.append(f"episodic[session={session_id}]")
            except Exception as exc:
                errors.append(f"episodic: {exc}")
    finally:
        await lifecycle.shutdown()

    if cli_context.json_mode:
        import json

        print(json.dumps({"success": not errors, "cleared": cleared, "errors": errors}))
    else:
        for c in cleared:
            console.print(f"Cleared {c} memory.", style="green", markup=False)
        for e in errors:
            console.print(f"Error clearing {e}", style="red", markup=False)
        if not cleared and not errors:
            console.print("[dim]Nothing to clear.[/dim]")


def _memory_tier(value: str) -> str:
    tier = value.lower()
    if tier not in ("working", "episodic", "all"):
        raise typer.BadParameter("Choose working, episodic, or all.")
    return tier
