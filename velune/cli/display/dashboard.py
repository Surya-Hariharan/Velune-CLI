"""System dashboard: session, state, background jobs, alerts and provider health.

Rendered once per ``/dashboard`` call as an ordinary Rich renderable. There is
deliberately no ``Live`` view and no stdin reader: inside the full-screen REPL
the console is not interactive (``Live`` draws nothing until it stops) and
prompt_toolkit owns the keyboard (a second reader steals keystrokes). Running
``/dashboard`` again shows fresh numbers.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from rich import box
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from velune.cli import design
from velune.cli.statusbar import _context_bar

if TYPE_CHECKING:
    from velune.cli.display.system_snapshot import LiveSessionState, SystemSnapshot
    from velune.core.task_registry import JobRegistry
    from velune.proactive.alerts import AlertStore

JOB_STATUS_COLOR: dict[str, str] = {
    "running": design.WARN,
    "completed": design.OK,
    "failed": design.DANGER,
    "cancelled": design.MUTED,
    "pending": design.INFO,
}

_SEV_COLOR: dict[str, str] = {
    "danger": design.DANGER,
    "warn": design.WARN,
    "info": design.MUTED,
}

_HEALTH_COLOR: dict[str, str] = {
    "healthy": design.OK,
    "degraded": design.WARN,
    "unavailable": design.DANGER,
}

_FRESHNESS_COLOR: dict[str, str] = {
    "synced": design.OK,
    "stale": design.WARN,
    "unknown": design.MUTED,
    "no-index": design.MUTED,
}


def _panel(body: RenderableType, title: str, title_color: str, border: str = design.FAINT) -> Panel:
    return Panel(
        body,
        title=f"[bold {title_color}]{title}[/]",
        border_style=border,
        box=box.ROUNDED,
        padding=design.PADDING_COMPACT,
    )


def _health_value(manifest: Any) -> str:
    health = manifest.health
    return health.value if hasattr(health, "value") else str(health)


def _health(manifest: Any) -> str:
    """``"<colored status>  <latency>"`` for one provider manifest."""
    value = _health_value(manifest)
    latency = getattr(manifest, "estimated_latency_ms", None)
    lat = f"  [{design.MUTED}]{latency}ms[/]" if latency else ""
    return f"[{_HEALTH_COLOR.get(value, design.MUTED)}]{value}[/]{lat}"


def _manifests(health_monitor: Any | None) -> dict[str, Any] | None:
    if health_monitor is None:
        return None
    try:
        return health_monitor.get_all_manifests()
    except Exception:
        return None


def _session_panel(
    live: LiveSessionState | None, snap: SystemSnapshot | None, manifests: dict[str, Any] | None
) -> Panel:
    provider_id = live.provider_id if live else None
    if not provider_id:
        provider = f"[{design.MUTED}]no provider[/]"
    else:
        manifest = (manifests or {}).get(provider_id)
        provider = f"[{design.WHITE}]{provider_id}[/]"
        if manifest is not None:
            provider += f"  {_health(manifest)}"
    model = (live.model_id if live else None) or "no model"
    mode = live.mode_label if live else "NORMAL"

    body = Text.from_markup(
        f"{provider}  {design.SEP}  [{design.WHITE}]{model}[/]  {design.SEP}  [{design.MUTED}]{mode}[/]"
    )
    line2 = Text()
    if snap is not None:
        line2.append(snap.workspace, style=design.MUTED)
        if snap.git_branch:
            dirty = snap.working_tree_dirty
            state = "✓clean" if dirty == 0 else (f"{dirty} dirty" if dirty > 0 else "")
            line2.append(f"  git:{snap.git_branch} {state}".rstrip(), style=design.MUTED)
    if live is not None:
        pct = live.context_pct
        color = design.OK if pct < 70 else (design.WARN if pct < 90 else design.DANGER)
        line2.append(f"   ctx {_context_bar(pct)} {pct:.0f}%", style=color)
    if line2:
        body.append("\n")
        body.append_text(line2)
    return _panel(body, "Session", design.ACCENT)


def _index_panel(snap: SystemSnapshot | None) -> Panel:
    if snap is None or not snap.index.exists:
        body = f"[{design.MUTED}]not indexed — run /index[/]"
    else:
        ix = snap.index
        body = (
            f"[{_FRESHNESS_COLOR.get(ix.freshness, design.MUTED)}]{ix.freshness}[/]\n"
            f"[{design.WHITE}]{ix.files}[/] [{design.MUTED}]files[/]  "
            f"[{design.WHITE}]{ix.symbols}[/] [{design.MUTED}]symbols[/]"
        )
    return _panel(body, "Index", design.INFO)


def _memory_panel(snap: SystemSnapshot | None) -> Panel:
    tables = snap.memory_tables if snap else []
    if not tables:
        body = f"[{design.MUTED}]no records yet[/]"
    else:
        top = sorted(tables, key=lambda t: t.rows, reverse=True)[:3]
        body = "\n".join(f"[{design.WHITE}]{t.rows}[/] [{design.MUTED}]{t.table}[/]" for t in top)
    return _panel(body, "Memory", design.INFO)


def _integrations_panel(snap: SystemSnapshot | None) -> Panel:
    if snap is None:
        body = f"[{design.MUTED}]unavailable[/]"
    else:
        ig = snap.integrations
        body = (
            f"[{design.WHITE}]{ig.plugins}[/] [{design.MUTED}]plugins[/]  "
            f"[{design.WHITE}]{ig.mcp_servers}[/] [{design.MUTED}]mcp[/]\n"
            f"[{design.WHITE}]{ig.sessions}[/] [{design.MUTED}]sessions[/]  "
            f"[{design.MUTED}]config {'✓' if ig.config_exists else '—'}[/]"
        )
    return _panel(body, "Integrations", design.INFO)


def _jobs_table(jobs: JobRegistry | None) -> Table:
    table = Table(
        title=f"[bold {design.WHITE}]Background Jobs[/]",
        box=box.SIMPLE_HEAD,
        border_style=design.FAINT,
        padding=design.PADDING_COMPACT,
        show_edge=False,
        expand=True,
    )
    table.add_column("ID", style=design.MUTED, no_wrap=True)
    table.add_column("Task", style=design.WHITE, overflow="ellipsis", ratio=3)
    table.add_column("Status", no_wrap=True)
    table.add_column("Phase", style=design.MUTED, overflow="ellipsis", ratio=1)
    table.add_column("Elapsed", justify="right", no_wrap=True)
    table.add_column("Result", style=design.MUTED, overflow="ellipsis", ratio=2)

    all_jobs = jobs.all_jobs() if jobs is not None else None
    if not all_jobs:
        note = "job registry unavailable" if jobs is None else "no jobs yet — use /council --bg"
        table.add_row("—", f"[{design.MUTED}]{note}[/]", "", "", "", "")
        return table
    for job in all_jobs:
        elapsed_s = (job.completed_at or time.monotonic()) - job.submitted_at
        status = job.status.value
        table.add_row(
            job.job_id,
            job.name,
            f"[{JOB_STATUS_COLOR.get(status, design.MUTED)}]{status}[/]",
            job.current_phase or "—",
            f"{elapsed_s:.0f}s",
            job.result_preview or job.error or "—",
        )
    return table


def _alerts_panel(alerts: AlertStore | None) -> Panel:
    if alerts is None:
        body = f"[{design.MUTED}]alert store unavailable[/]"
    else:
        items = alerts.all_alerts()[:10]
        body = (
            "\n".join(
                f"[{_SEV_COLOR.get(a.severity.value, design.MUTED)}]{a.title}[/]  "
                f"[{design.MUTED}]{a.body[:60]}[/]"
                for a in items
            )
            or f"[{design.MUTED}]No active alerts[/]"
        )
    return _panel(body, "Alerts", design.WARN, border=design.WARN)


def _health_panel(health_monitor: Any | None, manifests: dict[str, Any] | None) -> Panel:
    if health_monitor is None:
        body = f"[{design.MUTED}]Health monitor not available[/]"
    elif manifests is None:
        body = f"[{design.MUTED}]Health check failed[/]"
    elif not manifests:
        body = f"[{design.MUTED}]No providers registered[/]"
    else:
        # Every known provider has a manifest, so listing them all is mostly a
        # column of "unconfigured". Show the ones in use; count the rest.
        shown = {pid: m for pid, m in manifests.items() if _health_value(m) != "unconfigured"}
        lines = [f"[{design.WHITE}]{pid}[/]  {_health(m)}" for pid, m in shown.items()]
        if hidden := len(manifests) - len(shown):
            lines.append(f"[{design.MUTED}]{hidden} unconfigured — /connect to add[/]")
        body = "\n".join(lines)
    return _panel(body, "Provider Health", design.INFO, border=design.INFO)


def _row(*panels: Panel) -> Table:
    """Panels side by side, sharing the width equally."""
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in panels:
        grid.add_column(ratio=1)
    grid.add_row(*panels)
    return grid


def build_dashboard(
    *,
    jobs: JobRegistry | None = None,
    alerts: AlertStore | None = None,
    health_monitor: Any | None = None,
    snapshot: SystemSnapshot | None = None,
    live: LiveSessionState | None = None,
) -> Group:
    """The whole dashboard as one renderable; every source may be ``None``."""
    manifests = _manifests(health_monitor)
    return Group(
        _session_panel(live, snapshot, manifests),
        _row(_index_panel(snapshot), _memory_panel(snapshot), _integrations_panel(snapshot)),
        _jobs_table(jobs),
        _row(_alerts_panel(alerts), _health_panel(health_monitor, manifests)),
    )
