"""Memory and context slash command handlers: /memory /todos /context."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from velune.cli import ui
from velune.cli.display.memory_view import MemoryDisplayView, one_line

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.memory")


async def cmd_memory(repl: VeluneREPL, args: str) -> None:
    """Dispatch ``/memory``. Every action goes through the shared ``MemoryStore``."""
    from velune.memory.store import MemoryRejected

    name, _, rest = args.strip().partition(" ")
    name, rest = name.lower(), rest.strip()
    if name == "clear":
        # It used to empty a buffer the model never read. Do not guess which delete was meant.
        _say(
            repl,
            "/memory clear is gone. Use /new to start a fresh conversation, or "
            "/memory forget session to delete this session's history.",
        )
        return
    action = _ACTIONS.get(name)
    if action is None:
        _say(repl, f"Unknown option: {name}", "error")
        _say(repl, "Use add, search, show, edit, forget, auto or status.")
        return
    store = await _store(repl)
    if store is None:
        _say(repl, "Memory is still starting. Try again in a moment.", "warning")
        return
    try:
        await action(repl, store, rest)
    except MemoryRejected as exc:
        _say(repl, str(exc), "warning")
    except Exception as exc:
        _log.debug("/memory %s failed", name, exc_info=True)
        _say(repl, f"That did not work: {exc}", "error")


async def _store(repl: VeluneREPL) -> Any | None:
    """The memory store, waiting briefly while it starts."""
    key = "runtime.memory_store"
    waiter = getattr(repl.container, "wait_ready", None)
    try:
        if waiter is not None:
            await waiter(key, timeout=3.0)
        store = repl.container.get(key)
        return store if await store.wait_until_ready() else None
    except Exception:
        return None


def _say(repl: VeluneREPL, message: str, kind: str = "info") -> None:
    repl.console.print(ui.notification(message, kind=kind))


def parse_flags(words: str, flags: dict[str, bool]) -> tuple[dict[str, str], str]:
    """Split the leading ``--flags`` off *words*. *flags* says which ones take a value.

    Only leading flags count, so the text of a memory may itself contain ``--``.
    """
    from velune.memory.store import MemoryRejected

    found: dict[str, str] = {}
    rest = words.strip()
    while rest.startswith("--"):
        flag, _, rest = rest.partition(" ")
        rest = rest.strip()
        name, has_value, value = flag[2:].partition("=")
        if name not in flags:
            known = ", ".join(f"--{f}" for f in flags)
            raise MemoryRejected(f"Unknown option {flag}. Use {known}.")
        if flags[name] and not has_value:
            value, _, rest = rest.partition(" ")
            rest = rest.strip()
            if not value:
                raise MemoryRejected(f"--{name} needs a value.")
        found[name] = value
    return found, rest


async def _browse(repl: VeluneREPL, store: Any, args: str) -> None:
    """The memory browser, or a plain list where there is no full-screen UI."""
    if getattr(repl, "_fullscreen_ui", None) is None:
        MemoryDisplayView(repl.console).render_memories(await store.entries())
        return
    from velune.cli.handlers.memory_browser import browse

    await browse(repl, store)


async def _add(repl: VeluneREPL, store: Any, args: str, *, text: str = "") -> None:
    flags, rest = parse_flags(args, {"user": False, "kind": True, "pin": False})
    memory, created = await store.add(
        text or rest,
        scope="user" if "user" in flags else "project",
        kind=flags.get("kind", "fact"),
        pinned="pin" in flags,
        session_id=getattr(repl, "_episodic_session_id", None),
    )
    if not created:
        _say(repl, f"Already remembered ({memory.id}).")
        return
    where = "every project" if memory.scope == "user" else "this project"
    sent = "sent every turn" if memory.pinned else "recalled when relevant"
    _say(repl, f"Remembered for {where} ({memory.id}), {sent}.", "success")


async def _search(repl: VeluneREPL, store: Any, args: str) -> None:
    if not args:
        _say(repl, "Say what to look for: /memory search auth tokens")
        return
    memories = await store.search(args)
    turns = await store.search_history(args)
    view = MemoryDisplayView(repl.console)
    if memories:
        view.render_memories(memories)
    if turns:
        view.render_turns(turns)
    if not memories and not turns:
        _say(repl, "Nothing found.")


async def _show(repl: VeluneREPL, store: Any, args: str) -> None:
    MemoryDisplayView(repl.console).render_memory(await store.get(args), time.time())


async def _edit(repl: VeluneREPL, store: Any, args: str) -> None:
    ref, _, rest = args.partition(" ")
    memory = await store.get(ref)
    flags, text = parse_flags(
        rest, {"kind": True, "pin": False, "unpin": False, "user": False, "project": False}
    )
    if not flags and not text:
        from velune.cli.interactive import ask

        text = await ask("Edit this memory", default=memory.text) or ""
        if not text or text == memory.text:
            _say(repl, "Nothing changed.")
            return
    changed = await store.update(
        memory.id,
        text=text or None,
        kind=flags.get("kind"),
        pinned=True if "pin" in flags else False if "unpin" in flags else None,
        scope="user" if "user" in flags else "project" if "project" in flags else None,
    )
    moved = f" It is now {changed.id}." if changed.id != memory.id else ""
    _say(repl, f"Updated {memory.id}.{moved}", "success")


async def _forget(repl: VeluneREPL, store: Any, args: str) -> None:
    what, _, rest = args.partition(" ")
    rest, after = rest.strip(), ""
    if what == "session":
        current = getattr(repl, "_episodic_session_id", None) or ""
        session = rest or current
        if not session:
            _say(repl, "Name a session: /memory forget session <id>. /session list shows them.")
            return
        question = f"Delete the recorded history of session {session}?"
        after = "Its saved transcript in ~/.velune/sessions is separate and still there."
        if session == current:
            after += " This conversation also stays in context until /new."

        def work() -> Any:
            return store.forget_session(session)

    elif what == "auto":
        question = "Delete everything Velune saved by itself in this project?"
        work = store.forget_auto
    elif what == "history":
        flags, _ = parse_flags(rest, {"older-than": True})
        try:
            days = float(flags["older-than"])
        except (KeyError, ValueError):
            _say(repl, "Say how old: /memory forget history --older-than 90")
            return
        question = f"Delete every recorded turn older than {days:g} days?"
        after = "Saved transcripts in ~/.velune/sessions are separate and still there."

        def work() -> Any:
            return store.forget_history(days)

    elif what:
        memory = await store.get(what)
        question = f"Forget “{one_line(memory.text, 60)}”?"

        def work() -> Any:
            return store.forget(memory.id)

    else:
        _say(repl, "Say what to forget: an id, session, auto, or history --older-than <days>.")
        return
    await forget_after_asking(repl, question, work, after)


async def forget_after_asking(
    repl: VeluneREPL, question: str, work: Callable[[], Awaitable[Any]], after: str = ""
) -> None:
    """Run the delete *work* once the user confirms, and report what it did."""
    from velune.cli.handlers.confirm import confirm_destructive

    # Printed, not put in the picker's title: a title is cut off on a narrow terminal.
    _say(repl, question, "warning")
    if not await confirm_destructive(repl, "Delete? This cannot be undone."):
        _say(repl, "Cancelled.")
        return
    done = await work()
    if not done.count:
        _say(repl, "There was nothing to delete.")
        return
    _say(repl, f"Deleted {done.count}." if done.count > 1 else "Deleted.", "success")
    if not done.vectors_removed:
        _say(
            repl,
            "The meaning index still holds a copy, because its extra is not installed. Velune "
            "will not recall it; velune purge-data -c memory removes the files.",
            "warning",
        )
    if after:
        _say(repl, after)


async def _auto(repl: VeluneREPL, store: Any, args: str) -> None:
    from velune.tools.memory import NAME, Remember, auto_save_enabled

    config = repl.container.get("runtime.config")
    workspace = repl.container.get("runtime.workspace")
    choice = args.lower()
    if choice not in ("", "on", "off"):
        _say(repl, "Use /memory auto on or /memory auto off.")
        return
    if choice:
        from velune.cli.handlers.settings import _update_runtime_config, save_setting_to_toml

        _update_runtime_config(repl, "memory", "auto_save", choice == "on")
        if not save_setting_to_toml(repl, "memory", "auto_save", choice == "on"):
            _say(repl, "For this session only: velune.toml could not be written.", "warning")
    enabled = auto_save_enabled(config, workspace)
    if choice:
        registry = repl.container.get("runtime.tool_registry")
        if enabled:
            registry.register(Remember(repl.container), replace=True)
        elif registry.has(NAME):
            registry.unregister(NAME)
        if choice == "on" and not enabled:
            _say(
                repl,
                "Still off: ~/.velune/velune.toml turns it off, and this folder is not trusted.",
                "warning",
            )
            return
    _say(
        repl,
        "Automatic saving is on. The model may save short facts about this project, and you "
        "see each one."
        if enabled
        else "Automatic saving is off. Only you can add memories.",
    )


async def _status(repl: VeluneREPL, store: Any, args: str) -> None:
    from velune.tools.memory import auto_save_enabled

    health = await repl.container.get("runtime.memory_lifecycle").health()
    enabled = auto_save_enabled(
        repl.container.get("runtime.config"), repl.container.get("runtime.workspace")
    )
    _, left_out = await store.pinned()
    MemoryDisplayView(repl.console).render_status(health, auto_save=enabled, left_out=left_out)


_ACTIONS: dict[str, Callable[[Any, Any, str], Awaitable[None]]] = {
    "": _browse,
    "add": _add,
    "search": _search,
    "show": _show,
    "edit": _edit,
    "forget": _forget,
    "auto": _auto,
    "status": _status,
    "stats": _status,  # the old name
}


async def cmd_todos(repl: VeluneREPL, args: str) -> None:
    """Show the model's current task checklist."""
    from rich.markup import escape

    from velune.cli.handlers.tool_chat import todo_tool
    from velune.tools.todo import MARKS, progress

    tool = todo_tool(repl)
    items = list(getattr(tool, "items", []) or [])
    if not items:
        repl.console.print(
            "[dim]No checklist yet. The model keeps one for multi-step tasks "
            "(it needs a model with tool support).[/dim]"
        )
        return
    repl.console.print(f"[cyan]Todos:[/cyan] [dim]{escape(progress(items))}[/dim]")
    for item in items:
        style = "bold" if item.status == "in_progress" else "dim"
        repl.console.print(f"  [{style}]{MARKS[item.status]} {escape(item.content)}[/{style}]")


async def cmd_context(repl: VeluneREPL, args: str) -> None:
    from pathlib import Path

    from velune.context.instructions import load_project_instructions
    from velune.context.token_counter import estimate_tokens

    try:
        workspace = Path(repl.container.get("runtime.workspace") or ".")
    except Exception:
        workspace = Path.cwd()
    instructions = load_project_instructions(workspace)
    if instructions:
        names = ", ".join(
            p.name if p.parent == workspace.resolve() else str(p) for p in instructions.sources
        )
        repl.console.print(
            f"[cyan]Instructions:[/cyan] {names} "
            f"[dim](~{estimate_tokens(instructions.text):,} tokens, sent every turn)[/dim]"
        )
    else:
        repl.console.print(
            "[dim]Instructions: none — run [bold]/init[/bold] to create VELUNE.md.[/dim]"
        )

    if not repl._conversation:
        repl.console.print("[dim]No conversation context yet.[/dim]")
        return

    used = estimate_tokens(" ".join(m["content"] for m in repl._conversation))
    limit = repl.active_model.context_length if repl.active_model else 8192
    pct = (used / limit) * 100 if limit > 0 else 0.0
    turns = len(repl._conversation)
    repl.console.print(
        f"[cyan]Context:[/cyan] {used:,} / {limit:,} tokens "
        f"[dim]({pct:.1f}% used · {turns} turns)[/dim]"
    )
    if pct > 85:
        repl.console.print(
            "[yellow]Context window nearly full. Type /compact to summarize older messages, "
            "or /new to start fresh.[/yellow]"
        )
