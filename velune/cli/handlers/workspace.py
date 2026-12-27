"""Workspace/project slash command handlers: /project and workspace switching."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from rich.table import Table

from velune.cli import design
from velune.cli.session_stats import SessionStats
from velune.models.identity import shown_name

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.workspace")


def _unquote(text: str) -> str:
    """Drop one pair of surrounding quotes, as Windows' "Copy as path" adds them."""
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _resolve_project_path(repl: VeluneREPL, raw: str) -> Path:
    """*raw* as a path, a relative one taken from the open project's folder."""
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    return Path(repl.container.get("runtime.workspace")) / path


async def cmd_project(repl: VeluneREPL, args: str) -> None:
    """Manage project workspaces: open, close, status, add, list, switch."""
    parts = args.strip().split(None, 1)
    sub = parts[0].lower() if parts else ""
    sub_args = _unquote(parts[1]) if len(parts) > 1 else ""

    if sub == "index":
        return await repl._cmd_cognition(sub_args)

    if sub == "open":
        await _project_open(repl, sub_args.strip())
        return

    if sub == "close":
        await _project_close(repl)
        return

    if sub == "status":
        await _project_status(repl)
        return

    if sub == "add":
        target = _resolve_project_path(repl, sub_args.strip() or ".")
        if not target.is_dir():
            repl.console.print(f"[red]Not a directory: {target}[/red]")
            return
        info = repl._workspace_registry.register(target)
        kind = info.project_type or ("git repo" if info.is_git else "folder")
        repl.console.print(
            f"[green]Registered workspace:[/green] [cyan]{info.name}[/cyan] [dim]({kind})[/dim]"
        )
        return

    if sub == "list":
        await _project_list(repl)
        return

    if sub and sub not in ("switch",):
        await _project_switch_target(repl, _unquote(args.strip()))
        return

    if sub == "switch" and sub_args:
        await _project_switch_target(repl, sub_args.strip())
        return

    await _project_picker(repl)


async def _project_open(repl: VeluneREPL, raw_path: str) -> None:
    """Register and activate *raw_path* as the workspace (no cognition)."""
    target = _resolve_project_path(repl, raw_path or ".")
    if not target.is_dir():
        repl.console.print(f"[red]Path does not exist or is not a directory:[/red] {target}")
        return
    target = target.resolve()
    repl._workspace_registry.register(target)
    current = Path(repl.container.get("runtime.workspace")).resolve()
    if target == current:
        repl.console.print(f"[dim]Already in this workspace:[/dim] [cyan]{target.name}[/cyan]")
        return
    await switch_workspace(repl, target)
    repl.console.print("[dim]→ Workspace registered. Run [bold]/index[/bold] to analyze it.[/dim]")


async def _project_close(repl: VeluneREPL) -> None:
    """Leave the current project, reverting the workspace to the launch directory."""
    home = Path.home().resolve()
    current = Path(repl.container.get("runtime.workspace")).resolve()
    if current == home:
        repl.console.print("[dim]No project is open.[/dim]")
        return
    await switch_workspace(repl, home)
    repl.console.print("[dim]Project closed.[/dim]")


def _git_changes(workspace: Path) -> str:
    """The working tree in a few words: ``clean``, ``dirty (2 modified)`` or ``unknown``."""
    import subprocess

    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            stdin=subprocess.DEVNULL,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=2.0,
            encoding="utf-8",
            errors="replace",
        )
    except Exception:
        return "unknown"
    if res.returncode != 0:
        return "unknown"
    lines = res.stdout.splitlines()
    untracked = sum(line.startswith("??") for line in lines)
    modified = len(lines) - untracked
    parts = [
        f"{count} {label}"
        for count, label in ((modified, "modified"), (untracked, "untracked"))
        if count
    ]
    return f"dirty ({', '.join(parts)})" if parts else "clean"


def _git_branch(repl: VeluneREPL, workspace: Path, is_git: bool) -> str:
    cached = repl._cached_branch
    if cached and cached != "unknown":
        return cached
    if not is_git:
        return "non-git"
    from velune.repository.tracker import GitTracker

    try:
        return GitTracker(workspace).get_active_branch()
    except Exception:
        return "unknown"


async def _memory_summary(repl: VeluneREPL) -> str:
    """Counts from each memory store. A store that cannot be read counts as empty."""
    saved = turns = nodes = 0
    try:
        saved = len(await repl.container.get("runtime.memory_store").entries())
    except Exception:
        pass
    try:
        episodic = repl.container.get("runtime.episodic_session_memory")
        if episodic:
            turns = await episodic.count_turns()
    except Exception:
        pass
    try:
        graph = repl.container.get("runtime.knowledge_graph")
        if graph:
            nodes = (await graph.stats()).node_count
    except Exception:
        pass
    return f"Saved: {saved} memories · History: {turns} turns · Graph: {nodes} entities"


def _mcp_summary(repl: VeluneREPL) -> str:
    try:
        states = [s["state"] for s in repl._mcp_registry.status()]
    except Exception:
        states = []
    return f"{states.count('connected')} connected / {len(states)} configured"


def _print_recent_jobs(repl: VeluneREPL) -> None:
    from velune.cli import ui
    from velune.cli.display.dashboard import JOB_STATUS_COLOR

    if not repl._job_registry:
        return
    try:
        jobs = sorted(repl._job_registry.all_jobs(), key=lambda j: j.submitted_at, reverse=True)[:5]
    except Exception:
        return
    if not jobs:
        return
    table = Table(box=None, show_header=False, padding=(0, 2, 0, 2))
    table.add_column(style=design.MUTED, no_wrap=True)
    table.add_column(overflow="ellipsis", no_wrap=True)
    table.add_column(no_wrap=True)
    for job in jobs:
        status = job.status.value
        table.add_row(
            job.job_id, job.name, f"[{JOB_STATUS_COLOR.get(status, design.MUTED)}]{status}[/]"
        )
    repl.console.print(ui.header("Recent Tasks"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print()


def _alert_titles(repl: VeluneREPL) -> list[str]:
    if not repl._alert_store:
        return []
    try:
        return [a.title for a in repl._alert_store.all_alerts()]
    except Exception:
        return []


async def _project_status(repl: VeluneREPL) -> None:
    from velune.cli import ui
    from velune.providers.keystore import list_configured_providers
    from velune.repository.index_state import IndexState

    workspace = Path(repl.container.get("runtime.workspace")).resolve()
    is_git = (workspace / ".git").exists()
    state_path = workspace / ".velune" / "index_state.json"
    index_state = IndexState.load(state_path) if state_path.exists() else None
    profile = repl._project_profile or repl._load_project_profile()
    frameworks = getattr(profile, "detected_frameworks", None)
    try:
        providers = list_configured_providers()
    except Exception:
        providers = []

    table = Table(box=None, pad_edge=False, padding=design.PADDING_DEFAULT, show_header=False)
    table.add_column(style=design.MUTED, no_wrap=True)
    table.add_column(overflow="fold")
    table.add_row("Workspace", workspace.name)
    table.add_row("Path", str(workspace))
    table.add_row("Git Branch", _git_branch(repl, workspace, is_git))
    table.add_row("Repository Status", _git_changes(workspace) if is_git else "non-git")
    table.add_row(
        "Indexed Files",
        f"{len(index_state.file_index)} files indexed"
        if index_state
        else "not indexed — run /index",
    )
    table.add_row("Language", getattr(profile, "primary_language", "unknown"))
    table.add_row("Framework", ", ".join(frameworks) if frameworks else "generic / none")
    table.add_row("", "")
    table.add_row(
        "Current Model", shown_name(repl.active_model) if repl.active_model else "none selected"
    )
    table.add_row("Connected Providers", ", ".join(providers) if providers else "none connected")
    table.add_row("MCP Status", _mcp_summary(repl))
    table.add_row("Memory Status", await _memory_summary(repl))

    repl.console.print(ui.header("Workspace Overview"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print()
    _print_recent_jobs(repl)

    warnings = _alert_titles(repl)
    if not is_git:
        warnings.append("Not a git repository")
    if not index_state:
        warnings.append("Workspace is not indexed — run /index to analyze files")
    if not repl.active_model:
        warnings.append("No active model selected — run /model to choose one")
    if not providers:
        warnings.append("No AI providers configured — run /connect to add API keys")

    repl.console.print(ui.header("Pending Warnings"))
    repl.console.print(ui.rule())
    for warning in warnings:
        repl.console.print(ui.notification(warning, kind="warning"))
    if not warnings:
        repl.console.print(
            ui.notification("No pending warnings. System is healthy.", kind="success")
        )
    repl.console.print()


async def _project_list(repl: VeluneREPL) -> None:
    from velune.cli import ui

    workspaces = repl._workspace_registry.list()
    if not workspaces:
        repl.console.print(
            ui.notification("No workspaces registered. Use /project add <path>.", kind="info")
        )
        return
    current = str(Path(repl.container.get("runtime.workspace")).resolve())
    table = Table(box=None, pad_edge=False, padding=(0, 2, 0, 0))
    table.add_column("Project", no_wrap=True)
    table.add_column("Type · last opened · path", style=design.MUTED, overflow="fold")
    for w in workspaces:
        name = f"[bold]{w.name}[/bold] [{design.OK}](current)[/]" if w.path == current else w.name
        kind = w.project_type or ("git" if w.is_git else "folder")
        opened = w.last_opened[:16].replace("T", " ")
        table.add_row(name, f"{kind} · {opened}\n[{design.MUTED}]{w.path}[/]")
    repl.console.print(table)
    repl.console.print()


async def _project_picker(repl: VeluneREPL) -> None:
    from velune.cli.interactive import BACK, CANCEL, Option, single_select

    workspaces = repl._workspace_registry.list()
    if not workspaces:
        repl.console.print(
            "[dim]No workspaces registered yet. Use /project add <path> to register one.[/dim]"
        )
        return
    current = str(Path(repl.container.get("runtime.workspace")).resolve())
    options = [
        Option(
            id=w.path,
            label=w.name,
            meta=w.project_type or ("git" if w.is_git else ""),
            group="Projects",
            badge="current" if w.path == current else None,
        )
        for w in workspaces
    ]
    chosen = await single_select("Project workspaces", options, filterable=True)
    if chosen in (BACK, CANCEL) or chosen == current:
        return
    await switch_workspace(repl, Path(chosen))


async def _project_switch_target(repl: VeluneREPL, target: str) -> None:
    """Resolve *target* as a registered name or a filesystem path, then switch."""
    info = repl._workspace_registry.find_by_name(target)
    if info is not None:
        await switch_workspace(repl, Path(info.path))
        return
    path = _resolve_project_path(repl, target)
    if path.is_dir():
        await switch_workspace(repl, path)
        return
    repl.console.print(
        f"[red]No project or subcommand named {target!r}.[/red]  "
        "[dim]Subcommands: open, close, status, list, add, switch. "
        "/project list shows the registered projects.[/dim]"
    )


async def switch_workspace(repl: VeluneREPL, new_path: Path) -> None:
    """Swap the active project workspace inside the running session."""
    from velune.cli.workspaces import switch_workspace as _sw

    new_path = new_path.resolve()
    old_path = Path(repl.container.get("runtime.workspace")).resolve()
    if new_path == old_path:
        repl.console.print("[dim]Already in this workspace.[/dim]")
        return

    repl.console.print(f"[dim]Switching workspace → {new_path.name}...[/dim]")

    try:
        repl._archive_current_session()
    except Exception as exc:
        _log.warning("Could not archive session before switch: %s", exc)
    await repl._end_episodic_session()

    await repl._release_workspace_extensions()
    notes = await _sw(repl.container, new_path)

    import uuid

    repl._session_id = uuid.uuid4().hex[:8]
    repl._last_autosave = 0.0
    repl._conversation = []
    repl.session_tokens = 0
    repl.session_cost = 0.0
    repl._stats = SessionStats()
    from velune.context.utilization import ContextUtilizationTracker

    repl._context_tracker = ContextUtilizationTracker()
    from velune.cli.handlers.plan_flow import reset_plan
    from velune.cli.handlers.tool_chat import reset_integration_tools, reset_todos

    reset_integration_tools(repl)
    reset_todos(repl)
    reset_plan(repl)
    repl._project_profile = repl._load_project_profile()
    repl._workspace_registry.touch(new_path)
    trusted = await repl._rescope_to_workspace()
    await repl._start_episodic_session()
    if trusted and repl.active_model:
        await repl._resume_last_conversation()

    kind = None
    if repl._project_profile:
        if isinstance(repl._project_profile, dict):
            kind = repl._project_profile.get("display_name")
        else:
            kind = getattr(repl._project_profile, "display_name", None)
    detail = f" [dim]({kind})[/dim]" if kind else ""
    repl.console.print(
        f"[green]Workspace:[/green] [cyan]{new_path.name}[/cyan]{detail}  "
        f"[dim]{notes[0] if notes else ''}[/dim]"
    )
    for note in notes[1:]:
        repl.console.print(f"  [yellow]{note}[/yellow]")
