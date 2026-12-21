"""``velune memory``: the same actions as ``/memory``, for the terminal and for scripts."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Awaitable, Callable
from typing import Any

import typer
from rich.console import Console

from velune.cli import ui
from velune.cli.context import CLIContext
from velune.cli.display.memory_view import MemoryDisplayView
from velune.memory.store import MemoryRejected

console = Console()
memory_cmd = typer.Typer(help="See, add, edit and delete what Velune remembers.")

_ID = typer.Argument(..., help="Memory id, or the start of one")
_KIND = "fact, preference, convention or decision"


def _run(ctx: typer.Context, action: Callable[[Any, CLIContext], Awaitable[Any]]) -> Any:
    """Run *action* with the stores open. A refusal is printed and exits with 1."""
    cli_context = ctx.obj
    if not isinstance(cli_context, CLIContext):
        raise typer.BadParameter("CLI context was not properly initialized")
    from velune.core.event_loop import submit

    async def work() -> Any:
        lifecycle = cli_context.container.get("runtime.lifecycle")
        try:
            await lifecycle.startup()
            return await action(cli_context.container.get("runtime.memory_store"), cli_context)
        finally:
            # Also after a failure: a store left open keeps the process alive.
            await lifecycle.shutdown()

    try:
        return submit(work())
    except MemoryRejected as exc:
        if cli_context.json_mode:
            print(json.dumps({"error": str(exc)}))
        else:
            console.print(str(exc), style="yellow", markup=False)
        raise typer.Exit(code=1) from exc


def _json(ctx: typer.Context) -> bool:
    return bool(getattr(ctx.obj, "json_mode", False))


def _done(ctx: typer.Context, message: str, **data: Any) -> None:
    if _json(ctx):
        print(json.dumps(data))
    else:
        console.print(ui.success(message))


def _rows(keys: tuple[str, ...], rows: list[tuple[str, ...]]) -> list[dict[str, str]]:
    return [dict(zip(keys, row, strict=True)) for row in rows]


@memory_cmd.command("list")
def memory_list(
    ctx: typer.Context,
    history: bool = typer.Option(False, "--history", help="List recorded turns instead"),
    session: str = typer.Option("", "--session", "-s", help="Recorded turns of one session"),
    limit: int = typer.Option(20, "--limit", "-l", min=1, help="With --history: how many"),
) -> None:
    """List saved memories, or the turns recorded in past sessions."""
    if history or session:

        async def turns(_store: Any, cli: CLIContext) -> Any:
            episodic = cli.container.get("runtime.episodic_session_memory")
            return await episodic.inspect_turns(session, limit)

        found = _run(ctx, turns)
        if _json(ctx):
            print(json.dumps({"turns": _rows(("id", "session_id", "role", "content"), found)}))
        elif found:
            MemoryDisplayView(console).render_turns(found)
        else:
            console.print("No recorded turns.", style="dim")
        return
    memories = _run(ctx, lambda store, _: store.entries())
    if _json(ctx):
        print(json.dumps({"memories": [m.to_dict() for m in memories]}))
    else:
        MemoryDisplayView(console).render_memories(memories)


@memory_cmd.command("add")
def memory_add(
    ctx: typer.Context,
    text: str = typer.Argument(..., help="What to remember"),
    user: bool = typer.Option(False, "--user", help="For every project, not just this one"),
    kind: str = typer.Option("fact", "--kind", help=_KIND),
    pin: bool = typer.Option(False, "--pin", help="Send it with every message"),
) -> None:
    """Remember something."""
    scope = "user" if user else "project"
    memory, created = _run(
        ctx, lambda store, _: store.add(text, scope=scope, kind=kind, pinned=pin)
    )
    message = f"Remembered ({memory.id})." if created else f"Already remembered ({memory.id})."
    _done(ctx, message, created=created, memory=memory.to_dict())


@memory_cmd.command("search")
def memory_search(
    ctx: typer.Context, words: str = typer.Argument(..., help="Words to find")
) -> None:
    """Search memories and past sessions."""

    async def search(store: Any, _: CLIContext) -> Any:
        return await store.search(words), await store.search_history(words)

    memories, turns = _run(ctx, search)
    if _json(ctx):
        found = _rows(("when", "session_id", "role", "content"), turns)
        print(json.dumps({"memories": [m.to_dict() for m in memories], "turns": found}))
        return
    view = MemoryDisplayView(console)
    if memories:
        view.render_memories(memories)
    if turns:
        view.render_turns(turns)
    if not memories and not turns:
        console.print("Nothing found.", style="dim")


@memory_cmd.command("show")
def memory_show(ctx: typer.Context, memory_id: str = _ID) -> None:
    """Show one memory in full."""
    memory = _run(ctx, lambda store, _: store.get(memory_id))
    if _json(ctx):
        print(json.dumps(memory.to_dict()))
    else:
        MemoryDisplayView(console).render_memory(memory, time.time())


@memory_cmd.command("edit")
def memory_edit(
    ctx: typer.Context,
    memory_id: str = _ID,
    text: str = typer.Argument("", help="New text"),
    kind: str = typer.Option("", "--kind", help=_KIND),
    pin: bool | None = typer.Option(None, "--pin/--unpin", help="Send it with every message"),
    user: bool | None = typer.Option(None, "--user/--project", help="Where it applies"),
) -> None:
    """Change a memory's text, kind, pin or scope."""
    if not text and not kind and pin is None and user is None:
        raise typer.BadParameter("Give the new text or an option to change.")
    scope = None if user is None else "user" if user else "project"
    memory = _run(
        ctx,
        lambda store, _: store.update(
            memory_id, text=text or None, kind=kind or None, pinned=pin, scope=scope
        ),
    )
    _done(ctx, f"Updated ({memory.id}).", memory=memory.to_dict())


@memory_cmd.command("forget")
def memory_forget(
    ctx: typer.Context,
    what: str = typer.Argument(..., help="A memory id, or: session, auto, history"),
    session: str = typer.Option("", "--session", "-s", help="With session: which one"),
    older_than: float | None = typer.Option(None, "--older-than", min=0, help="With history: days"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask"),
) -> None:
    """Delete a memory, a session's turns, everything saved automatically, or old history.

    Saved transcripts in ~/.velune/sessions are separate and are not touched.
    """
    if what == "session" and not session.strip():
        raise typer.BadParameter("Name the session.", param_hint="--session")
    if what == "history" and older_than is None:
        raise typer.BadParameter("Say how many days to keep.", param_hint="--older-than")
    target = {
        "session": f"the recorded turns of session {session}",
        "auto": "everything Velune saved by itself in this project",
        "history": f"every recorded turn older than {older_than or 0:g} days",
    }.get(what, f"memory {what}")
    if not yes:
        if _json(ctx) or not sys.stdin.isatty():
            raise typer.BadParameter("Nobody is here to confirm. Add --yes.", param_hint="--yes")
        typer.confirm(f"Delete {target}? This cannot be undone.", abort=True)

    async def forget(store: Any, _: CLIContext) -> Any:
        if what == "session":
            return await store.forget_session(session)
        if what == "auto":
            return await store.forget_auto()
        if what == "history":
            return await store.forget_history(older_than)
        return await store.forget(what)

    done = _run(ctx, forget)
    if not _json(ctx) and not done.count:
        console.print("There was nothing to delete.", style="dim")
        return
    _done(ctx, f"Deleted {done.count}.", deleted=done.count, vectors_removed=done.vectors_removed)
    if not _json(ctx) and not done.vectors_removed:
        console.print(
            ui.warning(
                "The meaning index still holds a copy, because its extra is not installed. "
                "`velune purge-data -c memory` removes the files."
            )
        )


@memory_cmd.command("status")
def memory_status(ctx: typer.Context) -> None:
    """Show what is stored, and why anything is switched off."""
    from velune.tools.memory import auto_save_enabled

    async def status(store: Any, cli: CLIContext) -> Any:
        manager = cli.container.get("runtime.memory_lifecycle")
        return await manager.health(), (await store.pinned())[1]

    health, left_out = _run(ctx, status)
    enabled = auto_save_enabled(ctx.obj.container.get("runtime.config"), ctx.obj.workspace)
    if _json(ctx):
        payload = {"workspace": str(ctx.obj.workspace), "auto_save": enabled}
        print(json.dumps({**payload, "health": health.to_dict()}))
        return
    MemoryDisplayView(console).render_status(health, auto_save=enabled, left_out=left_out)


memory_cmd.command("stats", hidden=True)(memory_status)  # the old name
