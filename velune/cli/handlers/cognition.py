"""Repository cognition slash command handlers: /project index (aka /cognition)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.cognition")


def _get_cognition_service(repl: VeluneREPL):
    try:
        return repl.container.get("runtime.repository_cognition")
    except Exception:
        return None


def _cognition_model_ready(repl: VeluneREPL) -> bool:
    if repl.active_model is not None:
        return True
    try:
        from velune.providers.keystore import list_configured_providers

        if list_configured_providers():
            return True
    except Exception:
        pass
    repl.console.print(
        "[yellow]No model configured.[/yellow] "
        "[dim]Use [bold]/connect[/bold] to add a provider or find local models, then [bold]/model[/bold].[/dim]"
    )
    return False


async def cmd_cognition(repl: VeluneREPL, args: str) -> None:
    parts = args.strip().split(None, 1)
    sub = parts[0].lower() if parts else ""
    cog = _get_cognition_service(repl)
    if cog is None:
        repl.console.print(
            "[red]Repository indexing is unavailable in this session.[/red]  "
            "[dim]→ Run [bold]/doctor[/bold] to diagnose, then restart Velune.[/dim]"
        )
        return
    if sub in ("", "init"):
        await _cognition_run(repl, cog, deep=False, intro=True)
    elif sub == "quick":
        await _cognition_quick(repl, cog)
    elif sub == "standard":
        await _cognition_run(repl, cog, deep=False)
    elif sub in ("deep", "rebuild"):
        await _cognition_run(repl, cog, deep=True)
    elif sub == "status":
        _cognition_status(repl)
    elif sub == "cancel":
        _cognition_cancel(repl)
    else:
        repl.console.print(
            f"[yellow]Unknown /project index subcommand: {sub}[/yellow]  "
            "[dim]init | quick | standard | deep | status | cancel | rebuild[/dim]"
        )


async def _cognition_quick(repl: VeluneREPL, cog) -> None:
    if not _cognition_model_ready(repl):
        return
    reason = cog.unsafe_reason()
    if reason:
        repl.console.print(f"[yellow]Cannot analyze — workspace is {reason}.[/yellow]")
        return
    with repl.console.status("[dim]Quick scan (manifests only)...[/dim]"):
        summary = await asyncio.to_thread(cog.quick_summary)
    _render_quick_summary(repl, summary)


def _render_quick_summary(repl: VeluneREPL, summary: dict) -> None:
    from rich.panel import Panel

    from velune.cli import design

    lines = [f"[bold]Workspace[/bold]  {summary.get('root', '?')}"]
    if summary.get("project_type"):
        lines.append(f"[bold]Type[/bold]       {summary['project_type']}")
    tech = summary.get("tech_stack")
    if isinstance(tech, dict):
        for key, val in tech.items():
            if not val or str(key).endswith("_claims"):  # only the evidence for the values
                continue
            if isinstance(val, list | tuple):
                val = ", ".join(map(str, val))
            elif isinstance(val, dict):
                val = ", ".join(f"{k}={v}" for k, v in val.items())
            lines.append(f"[bold]{str(key).capitalize()}[/bold] {val}")
    repl.console.print(Panel("\n".join(lines), title="Quick Index", border_style=design.ACCENT))
    repl.console.print(
        "[dim]→ Run [bold]/project index standard[/bold] to build a full symbol index.[/dim]"
    )


async def _cognition_run(repl: VeluneREPL, cog, *, deep: bool, intro: bool = False) -> None:
    if intro:
        repl.console.print(
            "[bold]Index[/bold] — scan this workspace so Velune understands its code."
        )
    if not _cognition_model_ready(repl):
        return
    reason = cog.unsafe_reason()
    if reason:
        repl.console.print(
            f"[yellow]Refusing to index — workspace is {reason}.[/yellow] "
            "[dim]Open a project with [bold]/project open <path>[/bold] first.[/dim]"
        )
        return
    with repl.console.status("[dim]Estimating scope...[/dim]"):
        preview = await cog.preview()
    if preview.get("file_count", 0) == 0:
        repl.console.print("[yellow]No source files found to index.[/yellow]")
        return
    if not await _confirm_cognition(repl, preview, deep=deep):
        repl.console.print("[dim]Cancelled.[/dim]")
        return
    await _submit_cognition_job(repl, cog, deep=deep)


async def _confirm_cognition(repl: VeluneREPL, preview: dict, *, deep: bool) -> bool:
    from pathlib import Path

    from rich.panel import Panel

    from velune.cli import design
    from velune.cli.handlers.confirm import confirm_destructive

    workspace = Path(repl.container.get("runtime.workspace")).name
    files = preview.get("file_count", 0)
    tokens = preview.get("est_tokens", 0)
    repl.console.print(
        Panel(
            f"[bold]Workspace[/bold]        {workspace}\n"
            f"[bold]Mode[/bold]             {'deep' if deep else 'standard'}\n"
            f"[bold]Files[/bold]            {files:,}\n"
            f"[bold]Estimated Tokens[/bold] {_humanize_count(tokens)}\n"
            f"[bold]Cost[/bold]             Local processing — free",
            title="Index Preview",
            border_style=design.ACCENT,
        )
    )
    # The old panel also showed an "Estimated Duration", computed as
    # files * 0.06|0.025 + 1.0 — a made-up constant presented to the user as a
    # measurement. Dropped rather than dressed up; we don't know how long it
    # takes, and /project index status reports real progress.
    return await confirm_destructive(repl, "Proceed?", default=True)


def _humanize_count(n) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


async def _submit_cognition_job(repl: VeluneREPL, cog, *, deep: bool, silent: bool = False) -> None:
    from velune.core.task_registry import JobRecord, JobStatus, track

    mode = "deep" if deep else "standard"
    if repl._job_registry is None:
        with repl.console.status(f"[dim]Indexing ({mode})...[/dim]"):
            try:
                if deep:
                    await cog.run_deep()
                else:
                    await cog.run_incremental()
            except Exception as exc:
                repl.console.print(f"[red]Index failed:[/red] {exc}")
                return
        if not silent:
            repl.console.print(f"[green]Index complete ({mode}).[/green]")
            repl.console.print("[dim]→ Type a task to start using the indexed context[/dim]")
        return

    job_id = repl._job_registry.new_id()
    repl._job_registry.register(
        JobRecord(job_id=job_id, name=f"cognition:{mode}", kind="cognition")
    )
    repl._cognition_job_id = job_id

    def _progress(processed: int, total: int, rel_path: str) -> None:
        repl._job_registry.update(job_id, current_phase=f"{processed}/{total}")

    async def _run_cognition() -> None:
        repl._job_registry.update(job_id, status=JobStatus.RUNNING, current_phase="scanning")
        try:
            if deep:
                snapshot = await cog.run_deep()
                summary = snapshot.summary if snapshot else {}
                preview = (
                    f"{summary.get('total_files', '?')} files, "
                    f"{summary.get('total_symbols', '?')} symbols"
                )
            else:
                delta = await cog.run_incremental(progress_callback=_progress)
                preview = f"{getattr(delta, 'total', 0)} file(s) indexed"
            repl._job_registry.update(
                job_id,
                status=JobStatus.COMPLETED,
                result_preview=preview[:200],
                completed_at=time.monotonic(),
            )
        except asyncio.CancelledError:
            repl._job_registry.update(
                job_id, status=JobStatus.CANCELLED, completed_at=time.monotonic()
            )
            raise
        except Exception as exc:
            repl._job_registry.update(
                job_id,
                status=JobStatus.FAILED,
                error=str(exc)[:200],
                completed_at=time.monotonic(),
            )

    task_obj = asyncio.create_task(_run_cognition(), name=f"cognition-{job_id}")
    repl._job_registry.update(job_id, task=task_obj)
    track(task_obj)
    if not silent:
        repl.console.print(
            f"[green]Index job submitted:[/green] [cyan]{job_id}[/cyan] [dim]({mode})[/dim]"
        )
        repl.console.print(
            "[dim]Track with [bold]/project index status[/bold], [bold]/tasks[/bold], "
            "or [bold]/status[/bold].[/dim]"
        )


def _print_pipeline_cache_status(repl: VeluneREPL) -> None:
    """Show whether the last prompt hit the incremental pipeline cache.

    Reads counters set by ``RepositoryCognitionService.get_snapshot_fresh``
    (cache hit/miss) and the persisted pipeline cache's own freshness metadata
    — no recompute here, this is purely a status read.
    """
    service = _get_cognition_service(repl)
    if service is None:
        return

    hits = getattr(service, "pipeline_cache_hits", 0)
    misses = getattr(service, "pipeline_cache_misses", 0)
    if hits + misses == 0:
        return

    cache = None
    try:
        cache = service._load_pipeline_cache()
    except Exception:
        pass

    freshness = "no cache yet"
    if cache is not None:
        age = max(0.0, time.time() - cache.get("computed_at", 0.0))
        freshness = f"{age:.0f}s old" + (" (stale)" if age > 30 else "")

    recomputed = getattr(service, "files_recomputed_last_run", 0)
    repl.console.print(
        f"[dim]Pipeline cache: {hits} hit(s), {misses} miss(es) · {freshness}"
        f" · {recomputed} file(s) recomputed on last background refresh[/dim]"
    )


def _cognition_status(repl: VeluneREPL) -> None:
    from rich.table import Table

    from velune.cli.constants import JOB_STATUS_STYLES

    if repl._job_registry is None:
        repl.console.print("[dim]No job registry available.[/dim]")
        return
    _print_pipeline_cache_status(repl)

    jobs = [j for j in repl._job_registry.all_jobs() if j.name.startswith("cognition")]
    if not jobs:
        repl.console.print(
            "[dim]No index jobs yet. Run [bold]/project index standard[/bold].[/dim]"
        )
        return
    table = Table(border_style="dim", padding=(0, 1))
    table.add_column("Job", style="cyan")
    table.add_column("Mode", style="dim")
    table.add_column("Status")
    table.add_column("Phase", style="dim")
    table.add_column("Result", style="dim")
    for j in jobs:
        mode = j.name.split(":", 1)[-1]
        style = JOB_STATUS_STYLES.get(j.status.value, "")
        status_cell = f"[{style}]{j.status.value}[/{style}]" if style else j.status.value
        table.add_row(
            j.job_id,
            mode,
            status_cell,
            j.current_phase or "—",
            (j.result_preview or j.error or "—")[:48],
        )
    repl.console.print(table)


def _cognition_cancel(repl: VeluneREPL) -> None:
    if repl._job_registry is None:
        repl.console.print("[dim]No job registry available.[/dim]")
        return
    job_id = getattr(repl, "_cognition_job_id", None)
    if job_id and repl._job_registry.cancel(job_id):
        repl.console.print(f"[yellow]Cancelled cognition job {job_id}.[/yellow]")
        return
    for j in repl._job_registry.all_jobs():
        if j.name.startswith("cognition") and j.status.value in ("running", "pending"):
            if repl._job_registry.cancel(j.job_id):
                repl.console.print(f"[yellow]Cancelled cognition job {j.job_id}.[/yellow]")
                return
    repl.console.print("[dim]No running cognition job to cancel.[/dim]")


def _workspace_cognition_settings(repl: VeluneREPL) -> tuple[bool, bool]:
    """Return (index_on_init, watch_files) from ``VeluneConfig.workspace``.

    Defaults to (True, True) — matching the config schema's own defaults —
    whenever config isn't available, so a missing/partial config never
    silently disables the feature it's supposed to gate.
    """
    try:
        config = repl.container.get("runtime.config")
        return bool(config.workspace.index_on_init), bool(config.workspace.watch_files)
    except Exception:
        return True, True


def _render_repo_detected_banner(repl: VeluneREPL, summary: dict) -> list[str]:
    """Print a compact 'Repository Detected' banner; return the labels of what was found.

    The welcome screen already shows the project and its index, and a line would replace it, so
    nothing is printed while it is up.
    """
    from velune.cli import design

    badges: list[str] = []
    if summary.get("project_type"):
        badges.append(str(summary["project_type"]))
    tech = summary.get("tech_stack")
    if isinstance(tech, dict):
        for key, val in tech.items():
            if not val or str(key).endswith("_claims"):
                continue
            if isinstance(val, list | tuple):
                badges.extend(str(v) for v in val)
            elif isinstance(val, dict):
                badges.extend(str(k) for k in val)
            else:
                badges.append(str(val))
    seen: set[str] = set()
    unique_badges = [b for b in badges if b.lower() != "unknown" and not (b in seen or seen.add(b))]
    ui = repl._fullscreen_ui
    if not unique_badges or (ui is not None and ui.showing_home):
        return unique_badges

    checks = "  ".join(f"[{design.OK}]✓[/{design.OK}] {b}" for b in unique_badges[:8])
    repl.console.print(f"[bold]Repository detected[/bold]  {checks}")
    repl.console.print(
        f"[{design.MUTED}]Indexing in the background — /project index status to track, "
        f"/project index rebuild to force a full re-index.[/{design.MUTED}]"
    )
    return unique_badges


async def auto_detect_on_entry(repl: VeluneREPL) -> None:
    """Fire-and-forget: detect a project on REPL entry, show a banner, and run
    the first index in the background. Never blocks the prompt — every failure
    mode here degrades to "say nothing, do nothing" rather than surfacing an
    error for something the user never explicitly asked for.

    Continuous re-indexing after this point is owned by
    ``RepositoryIntelligenceEngine`` (see velune/intelligence/subsystems.py),
    which is lifecycle-managed and starts its own change-detection loop
    automatically during Tier-1 background warm-up — this function only needs
    to trigger the *first* index so a brand-new session isn't stale until the
    engine's own poll interval ticks.
    """
    cog = _get_cognition_service(repl)
    if cog is None or repl._job_registry is None:
        return
    if cog.unsafe_reason():
        return

    index_on_init, _watch_files = _workspace_cognition_settings(repl)
    if not index_on_init:
        return

    try:
        summary = await asyncio.to_thread(cog.quick_summary)
    except Exception as exc:
        _log.debug("auto_detect_on_entry: quick_summary failed: %s", exc)
        return

    if not _render_repo_detected_banner(repl, summary):
        return  # nothing recognizable here — stay quiet in unrelated directories

    await _submit_cognition_job(repl, cog, deep=False, silent=True)
