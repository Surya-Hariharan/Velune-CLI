"""The memory browser: pick a memory, then what to do with it.

Built from the same pickers as ``/connect`` and ``/session``. The list is filtered by typing,
so single letters are never shortcuts: actions are a second step, opened with Enter.
"""

from __future__ import annotations

import textwrap
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from velune.cli.display.memory_view import PIN, detail_lines, grouped, one_line
from velune.cli.interactive import Option, ask, single_select

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.memory.store import Memory

_ADD = "+add"
_FILE = "file:"


def _wrapped(text: str, columns: int) -> str:
    """*text* folded to the detail pane, which clips and is about 40% of the screen."""
    width = max(20, min(46, columns * 2 // 5))
    lines = [part for line in text.splitlines() for part in (textwrap.wrap(line, width) or [""])]
    return "\n".join(f"  {line}" for line in lines)


def build_options(memories: list[Memory], files: list[Path], columns: int = 120) -> list[Option]:
    """The browser's rows: memories by group, a way to add one, and the instruction files."""
    now = time.time()
    rows = []
    for group, items in grouped(memories):
        for memory in items:
            facts = "\n".join(f"{label}: {value}" for label, value in detail_lines(memory, now))
            mark = f"{PIN} " if memory.pinned else ""
            rows.append(
                Option(
                    id=memory.id,
                    label=mark + one_line(memory.text),
                    group=group,
                    detail=_wrapped(f"{memory.text}\n\n{facts}\nId: {memory.id}", columns),
                )
            )
    rows.append(
        Option(
            id=_ADD,
            label="+ Add a memory",
            group="Add",
            detail=_wrapped(
                "Save something for this project.\nFor every project: /memory add --user <text>",
                columns,
            ),
        )
    )
    for path in files:
        rows.append(
            Option(
                id=f"{_FILE}{path}",
                label=path.name,
                group="Instruction files",
                detail=_wrapped(
                    f"Also read at the start of every turn. Edit it in your editor:\n{path}",
                    columns,
                ),
            )
        )
    return rows


async def browse(repl: VeluneREPL, store: Any) -> None:
    """Show the list until the user closes it."""
    from velune.cli.handlers.memory import _add, _say
    from velune.context.instructions import load_project_instructions
    from velune.memory.store import MemoryRejected

    index = 0
    while True:
        files = load_project_instructions(repl.container.get("runtime.workspace")).sources
        options = build_options(await store.entries(), list(files), repl.console.width)
        chosen = await single_select(
            "Memory",
            options,
            filterable=True,
            initial_index=min(index, len(options) - 1),
            palette=True,
            frame_title="Memory",
        )
        if not isinstance(chosen, str):
            return  # Esc or Ctrl+C
        index = next((i for i, option in enumerate(options) if option.id == chosen), 0)
        if chosen.startswith(_FILE):
            continue
        try:
            if chosen == _ADD:
                text = await ask("What should Velune remember?")
                if text:
                    # Straight to the store: typed text is never read as options.
                    await _add(repl, store, "", text=text)
            else:
                await _act(repl, store, await store.get(chosen))
        except MemoryRejected as exc:
            _say(repl, str(exc), "warning")


async def _act(repl: VeluneREPL, store: Any, memory: Memory) -> None:
    from velune.cli.handlers.memory import _edit, forget_after_asking

    other = "project" if memory.scope == "user" else "user"
    choice = await single_select(
        one_line(memory.text, 40),
        [
            Option(id="edit", label="Edit the text"),
            Option(id="unpin", label="Unpin (recall if relevant)")
            if memory.pinned
            else Option(id="pin", label="Pin (send every turn)"),
            Option(id=other, label=f"Use in {'every' if other == 'user' else 'this'} project"),
            Option(id="forget", label="Forget it"),
        ],
        palette=True,
        frame_title="Memory",
    )
    if choice == "edit":
        await _edit(repl, store, memory.id)
    elif choice == "forget":
        question = f"Forget “{one_line(memory.text, 60)}”?"
        await forget_after_asking(repl, question, lambda: store.forget(memory.id))
    elif isinstance(choice, str):
        await _edit(repl, store, f"{memory.id} --{choice}")
