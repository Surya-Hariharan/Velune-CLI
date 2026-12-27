"""Session management slash command handlers: /session /new (archive)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from rich.table import Table

from velune.cli import design
from velune.cli.session_stats import SessionStats

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.session_mgmt")


@dataclass(frozen=True, slots=True)
class _Turn:
    role: str
    content: str


async def cmd_session(repl: VeluneREPL, args: str) -> None:
    from pathlib import Path as _Path

    workspace = str(repl.container.get("runtime.workspace") or "")
    model_id = repl.active_model.model_id if repl.active_model else "unknown"
    parts = args.strip().split(None, 1)
    sub = parts[0].lower() if parts else ""
    sub_args = parts[1] if len(parts) > 1 else ""

    if sub in {"rename", "export", "resume", "summary"} and sub_args:
        target = sub_args.split(None, 1)[0] if sub == "rename" else sub_args.strip()
        meta = repl._session_store.load_meta(target)
        if meta is not None and not _in_workspace(repl, meta):
            return

    if not sub:
        await _session_picker(repl, workspace)

    elif sub == "save":
        session_id = _save_current(repl, workspace, model_id)
        repl.console.print(f"[green]Session saved:[/green] [cyan]{session_id}[/cyan]")

    elif sub == "list":
        await _cmd_session_list(repl, workspace)

    elif sub == "resume":
        if not sub_args:
            repl.console.print("[yellow]Usage: /resume <id>[/yellow]")
            return
        await _cmd_session_resume(repl, sub_args.strip())

    elif sub == "summary":
        if not sub_args:
            repl.console.print("[yellow]Usage: /session summary <id>[/yellow]")
            return
        await _cmd_session_summary(repl, sub_args.strip())

    elif sub == "export":
        target = sub_args.strip()
        if not target:
            target = _save_current(repl, workspace, model_id)
        md = repl._session_store.export_markdown(target)
        if md is None:
            repl.console.print(f"[red]Session '{target}' not found.[/red]")
            return
        out_path = _Path(workspace) / f"velune-session-{target}.md"
        out_path.write_text(md, encoding="utf-8")
        repl.console.print(f"[green]Exported to:[/green] {out_path}")

    elif sub == "import":
        if not sub_args:
            repl.console.print("[yellow]Usage: /session import <path>[/yellow]")
            return
        await _cmd_session_import(repl, sub_args.strip(), workspace)

    elif sub == "rename":
        rename_parts = sub_args.strip().split(None, 1)
        if len(rename_parts) < 2:
            repl.console.print("[yellow]Usage: /session rename <id> <new title>[/yellow]")
            return
        await _cmd_session_rename(repl, rename_parts[0], rename_parts[1])

    elif sub == "search":
        if not sub_args:
            repl.console.print("[yellow]Usage: /session search <query>[/yellow]")
            return
        await _cmd_session_search(repl, sub_args.strip(), workspace)

    else:
        repl.console.print(
            f"[red]Unknown subcommand: {sub!r}[/red]  "
            "[dim]Use list | resume <id> | summary <id> | save | export | import | "
            "rename <id> <title> | search <query>[/dim]"
        )


async def _cmd_session_import(repl: VeluneREPL, raw_path: str, workspace: str) -> None:
    """Import a single conversation JSON (not a whole-system backup archive)."""
    import json
    from pathlib import Path as _Path

    path = _Path(raw_path).expanduser()
    if not path.is_absolute():
        path = _Path(workspace) / path
    if not path.is_file():
        repl.console.print(f"[red]File not found: {path}[/red]")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        repl.console.print(f"[red]Could not parse {path}: {exc}[/red]")
        return

    try:
        meta = repl._session_store.import_session(data, workspace=workspace)
    except ValueError as exc:
        repl.console.print(f"[red]{exc}[/red]")
        return

    repl.console.print(
        f"[green]Imported[/green] [cyan]{meta.id}[/cyan] — {meta.title} "
        f"[dim]({meta.turn_count} turns)[/dim]"
    )
    repl.console.print(f"[dim]Use /resume {meta.id} to load it.[/dim]")


async def _cmd_session_rename(repl: VeluneREPL, session_id: str, new_title: str) -> None:
    try:
        meta = repl._session_store.rename(session_id, new_title)
    except ValueError as exc:
        repl.console.print(f"[red]{exc}[/red]")
        return
    if meta is None:
        repl.console.print(f"[red]Session '{session_id}' not found.[/red]")
        return
    repl.console.print(f"[green]Renamed[/green] [cyan]{session_id}[/cyan] to {meta.title}")


async def _cmd_session_search(repl: VeluneREPL, query: str, workspace: str) -> None:
    """Search session *content* (not just titles) for *query*."""
    hits = repl._session_store.search_content(query, workspace=workspace)
    if not hits:
        repl.console.print(f"[dim]No sessions matched '{query}'.[/dim]")
        return

    repl.console.print(f"[cyan]{len(hits)} session(s) matched '{query}':[/cyan]\n")
    for hit in hits:
        m = hit.meta
        repl.console.print(
            f"[bold cyan]{m.id}[/bold cyan]  {m.title}  "
            f"[dim]({m.updated_at[:16].replace('T', ' ')} · {hit.match_count} match(es))[/dim]"
        )
        for snippet in hit.snippets:
            repl.console.print(f"    [dim]…{snippet}…[/dim]")
    repl.console.print("\n[dim]Use /resume <id> to load one.[/dim]")


async def _session_picker(repl: VeluneREPL, workspace: str) -> None:
    """Interactive session picker: archived snapshots, resumable on Enter."""
    from velune.cli.interactive import BACK, CANCEL, Option, single_select

    metas = repl._session_store.list(workspace=workspace, limit=50)
    if not metas:
        repl.console.print(
            "[dim]No saved sessions yet. /new archives the current "
            "conversation; /session save snapshots it explicitly.[/dim]"
        )
        return

    options = [
        Option(
            id=m.id,
            label=m.title,
            meta=f"{m.updated_at[:16].replace('T', ' ')} · {m.model_id} · {m.turn_count} turns",
            group=m.project_name,
        )
        for m in metas
    ]
    chosen = await single_select("Resume a session", options, filterable=True)
    if chosen in (BACK, CANCEL):
        return
    await _resume_snapshot(repl, chosen)


def _in_workspace(repl: VeluneREPL, meta) -> bool:
    from velune.cli.sessions import SessionStore

    workspace = str(repl.container.get("runtime.workspace") or "")
    if workspace and meta.workspace and SessionStore._same_workspace(meta.workspace, workspace):
        return True
    repl.console.print("[yellow]Open the session's original workspace to use it.[/yellow]")
    return False


async def _resume_snapshot(repl: VeluneREPL, session_id: str) -> bool:
    """Load an archived snapshot into the live conversation context."""
    loaded = repl._session_store.load(session_id)
    if loaded is None:
        return False
    meta, conversation = loaded
    if not _in_workspace(repl, meta):
        return False
    # Archive the live conversation before replacing it so in-progress turns
    # are never silently discarded, then adopt the resumed session's id so
    # exit writes back to that slot instead of the REPL's original random id.
    repl._archive_current_session()
    from velune.cli.handlers.plan_flow import reset_plan
    from velune.cli.handlers.tool_chat import reset_todos

    # The checklist and the plan belonged to the conversation being replaced.
    reset_todos(repl)
    reset_plan(repl)
    await repl._end_episodic_session()
    repl._conversation = conversation
    repl._session_id = session_id
    repl._last_turn_journal = None
    repl._context_tracker.update(conversation)
    repl.session_tokens = meta.total_tokens
    repl.session_cost = 0.0
    repl._stats = SessionStats(resumed_tokens=meta.total_tokens or 0)
    await repl._start_episodic_session()
    from rich.markup import escape

    repl.console.print(
        f"[green]Resumed[/green] [cyan]{escape(meta.title)}[/cyan] "
        f"[dim]({meta.turn_count} turns · {escape(meta.model_id or '')})[/dim]"
    )
    return True


async def _cmd_session_list(repl: VeluneREPL, workspace: str) -> None:
    """List sessions from the canonical JSON `SessionStore` — the same store
    `velune session list` (the top-level CLI command) reads. Previously this
    queried the separate SQLite episodic tier instead, which mints its own
    independent session id — the two could show different, unsynced session
    lists depending on whether you asked from the shell or the REPL. Now both
    surfaces read the one source of truth.
    """
    from velune.cli import ui

    try:
        sessions = repl._session_store.list(workspace=workspace, limit=10)
    except Exception as exc:
        repl.console.print(ui.notification(f"Could not load sessions: {exc}", kind="error"))
        return

    if not sessions:
        repl.console.print(ui.notification("No sessions found for this workspace.", kind="info"))
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("ID", "Started", "Model", "Tokens", "Title"):
        table.add_column(col, style=design.MUTED)

    for m in sessions:
        dt = m.created_at[:16].replace("T", " ") if m.created_at else "—"
        table.add_row(m.id, dt, m.model_id or "—", str(m.total_tokens), m.title)

    repl.console.print(ui.header("Recent Sessions"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print()


def _save_current(
    repl: VeluneREPL, workspace: str, model_id: str, *, title: str | None = None
) -> str:
    """Save the live conversation under the session's own id, so saving twice updates one file."""
    meta = repl._session_store.save(
        repl._conversation,
        workspace=workspace,
        model_id=model_id,
        mode=repl._mode_manager.current.value,
        total_tokens=repl.session_tokens,
        session_id=repl._session_id,
        title=title,
    )
    return meta.id


async def _cmd_session_resume(repl: VeluneREPL, session_id: str) -> None:
    try:
        if await _resume_snapshot(repl, session_id):
            return
    except Exception as exc:
        repl.console.print(f"[red]Could not load session '{session_id}': {exc}[/red]")
        return
    try:
        episodic = repl.container.get("runtime.episodic_session_memory")
        turns = await episodic.get_recent_turns(session_id, limit=20)
    except Exception as exc:
        repl.console.print(f"[red]Could not load session: {exc}[/red]")
        return

    if not turns:
        repl.console.print(f"[red]Session '{session_id}' not found or has no turns.[/red]")
        return

    # Same as the snapshot path: archive the live conversation, then give the restored one
    # a new id, so saving it can never overwrite the archive just written.
    import uuid

    repl._archive_current_session()
    from velune.cli.handlers.plan_flow import reset_plan
    from velune.cli.handlers.tool_chat import reset_todos

    # The checklist and the plan belonged to the conversation being replaced.
    reset_todos(repl)
    reset_plan(repl)
    await repl._end_episodic_session()
    repl._conversation = [{"role": t.role, "content": t.content} for t in turns]
    repl._session_id = uuid.uuid4().hex[:8]
    repl.session_tokens = 0
    repl.session_cost = 0.0
    repl._stats = SessionStats()
    repl._last_turn_journal = None
    await repl._start_episodic_session()
    repl.console.print(
        f"[green]Resumed[/green] [cyan]{session_id}[/cyan] "
        f"[dim]({len(repl._conversation)} turns loaded into context)[/dim]"
    )


async def _cmd_session_summary(repl: VeluneREPL, session_id: str) -> None:
    from rich.panel import Panel

    def show(text: str) -> None:
        repl.console.print(
            Panel(
                text,
                title=f"[bold cyan]Session Summary — {session_id}[/bold cyan]",
                border_style="cyan",
            )
        )

    # The ids /session list shows are saved-session ids; read those first.
    episodic = None
    loaded = repl._session_store.load(session_id)
    if loaded is not None:
        meta, conversation = loaded
        if meta.summary:
            show(meta.summary)
            return
        turns = [
            _Turn(m["role"], str(m.get("content") or ""))
            for m in conversation
            if m.get("role") in ("user", "assistant")
        ]
    else:
        try:
            episodic = repl.container.get("runtime.episodic_session_memory")
        except Exception as exc:
            repl.console.print(f"[red]Could not access episodic memory: {exc}[/red]")
            return
        existing = await episodic.get_session_summary(session_id)
        if existing:
            show(existing)
            return
        turns = await episodic.get_session_history(session_id)
    if not turns:
        repl.console.print(
            f"[yellow]No session '{session_id}' with turns. "
            "/session list shows the saved sessions.[/yellow]"
        )
        return

    model, provider = await repl._resolve_active_model_and_provider()
    if not model or not provider:
        repl.console.print("[yellow]No model available to generate summary.[/yellow]")
        return

    turn_text = "\n".join(f"{t.role.upper()}: {t.content[:300]}" for t in turns[:20])
    from velune.core.types.inference import InferenceRequest

    req = InferenceRequest(
        model_id=model.model_id,
        messages=[
            {
                "role": "user",
                "content": (
                    "Summarize this conversation in 2–3 sentences, "
                    "focusing on what was accomplished:\n\n" + turn_text
                ),
            }
        ],
        temperature=0.3,
        max_tokens=256,
    )
    with repl.console.status("[cyan]Generating summary...[/cyan]"):
        response = await provider.infer(req)
    summary_text = response.content.strip()
    if episodic is not None:
        await episodic.set_session_summary(session_id, summary_text)
    show(summary_text)
