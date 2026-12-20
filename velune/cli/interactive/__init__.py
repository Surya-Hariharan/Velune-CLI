"""Reusable interactive terminal primitives, used by onboarding/setup and the
REPL alike.

High-level, one-shot helpers (``single_select``, ``text_input``, ``confirm``)
return a widget's result, or the ``BACK``/``CANCEL`` sentinel. Inside the REPL
(a host is installed, see ``host.py``) they draw into the REPL's own
Application; elsewhere they run standalone via ``runner.py``. Wizard chrome
(``chrome.WizardController``) constructs the same widgets directly so it can
host them inside persistent sidebar/header chrome instead.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from velune.cli.interactive import host
from velune.cli.interactive.result import BACK, CANCEL, WidgetResult
from velune.cli.interactive.runner import run_standalone
from velune.cli.interactive.runner import run_with_status as _run_with_status
from velune.cli.interactive.tty import is_interactive_tty
from velune.cli.interactive.widgets import (
    ConfirmWidget,
    DirBrowserWidget,
    Option,
    PaletteSelectWidget,
    PickItem,
    SelectWidget,
    StatusWidget,
    TextInputWidget,
)
from velune.cli.interactive.widgets.dir_browser import UP, USE, browse_rows, parent_of

__all__ = [
    "BACK",
    "CANCEL",
    "WidgetResult",
    "Option",
    "PickItem",
    "StatusWidget",
    "is_interactive_tty",
    "single_select",
    "text_input",
    "ask",
    "confirm",
    "browse_directory",
    "run_with_status",
]


async def single_select(
    title: str,
    options: Sequence[Option],
    *,
    subtitle: str = "",
    filterable: bool = False,
    initial_index: int = 0,
    palette: bool = False,
    frame_title: str = "",
    docked: bool = False,
) -> WidgetResult:
    """Arrow-key single choice. Returns the chosen ``Option.id``, or BACK/CANCEL.

    Inside the REPL (a host is installed) the choice is always drawn in the
    palette float above the prompt box, whatever ``palette`` says: a second
    ``Application`` started under the full-screen one draws over its output and
    leaves the screen broken when it exits. Standalone, ``palette=True`` picks
    the two-column command-palette look instead of a plain list.

    ``docked=True`` is for a question about something just printed, such as a diff
    to approve: the REPL shows it below the conversation instead of over it.
    """
    if (installed := host.active()) is not None:
        return await installed.select(
            title,
            options,
            subtitle=subtitle,
            filterable=filterable,
            initial_index=initial_index,
            frame_title=frame_title,
            docked=docked,
        )

    cls = PaletteSelectWidget if palette else SelectWidget
    extra = {"frame_title": frame_title} if palette else {}
    widget = cls(
        title=title,
        options=list(options),
        multiple=False,
        filterable=filterable,
        subtitle=subtitle,
        initial_index=initial_index,
        **extra,
    )
    return await run_standalone(widget)


async def text_input(
    title: str,
    *,
    hint: str = "",
    password: bool = False,
    default: str = "",
    optional: bool = False,
    validate: Callable[[str], str | None] | None = None,
    palette: bool = False,
    frame_title: str = "",
) -> WidgetResult:
    """Free-text field. Returns the entered string, or BACK/CANCEL.

    ``palette=True`` draws the field inside the command-palette frame, for
    steps that sit between palette-styled pickers. Under an installed host (the
    REPL) it goes further: the REPL's *own* prompt box becomes the field, so a
    flow never grows a second input area halfway through.
    """
    if palette and (installed := host.active()) is not None:
        return await installed.prompt_text(
            title,
            hint=hint,
            password=password,
            default=default,
            optional=optional,
            validate=validate,
            frame_title=frame_title,
        )

    widget = TextInputWidget(
        title=title,
        hint=hint,
        password=password,
        default=default,
        optional=optional,
        validate=validate,
        panelled=palette,
        frame_title=frame_title,
    )
    return await run_standalone(widget)


async def ask(
    title: str,
    *,
    password: bool = False,
    default: str = "",
    optional: bool = False,
) -> str | None:
    """Ask for one line of text; ``None`` means the user cancelled.

    The one way commands ask a question. Inside the REPL it uses the prompt box
    itself; outside it, a small standalone field. Never a raw stdin read, which
    would fight the full-screen app for the keyboard.
    """
    result = await text_input(
        title, password=password, default=default, optional=optional, palette=True
    )
    return result if isinstance(result, str) else None


async def run_with_status(coro, **kwargs):
    """Await *coro* behind a spinner, then show a ✓/✗ frame (see ``runner``).

    Routed through the installed host so the spinner between two steps of a
    flow appears in the same panel those steps used, instead of tearing that
    panel down to draw a one-line Application below the prompt box.

    No ``is_interactive_tty()`` gate on the host path, unlike the standalone one
    below: a host is installed only by a running REPL, which already owns an
    Application, and the host renders into that rather than to the terminal. If
    its output happens to be going nowhere the work still runs and still returns
    its value — whereas gating here would silently route a flow's middle step
    back out to a second Application.
    """
    if (installed := host.active()) is not None:
        return await installed.run_status(coro, **kwargs)
    return await _run_with_status(coro, **kwargs)


async def confirm(
    question: str,
    *,
    hint: str = "",
    default: bool = True,
    docked: bool = False,
) -> WidgetResult:
    """Yes/No choice. Returns a bool, or BACK/CANCEL. ``docked``: see ``single_select``.

    Unlike the pickers above this has no ``palette`` flag — there is only one
    way to draw a Yes/No — but it still follows an installed host, so a confirm
    reached mid-flow (``/providers`` → remove) stays in the same panel as the
    steps on either side of it.
    """
    if (installed := host.active()) is not None:
        return await installed.confirm(question, hint=hint, default=default, docked=docked)

    widget = ConfirmWidget(question=question, hint=hint, default=default)
    return await run_standalone(widget)


async def browse_directory(
    *,
    title: str = "Select a folder",
    start: Path | None = None,
    validate: Callable[[Path], bool] | None = None,
) -> WidgetResult:
    """Navigable directory browser. Returns the chosen ``Path``, or BACK/CANCEL.

    Opens on the drive/volume list unless *start* is given, so an external drive
    is reachable at once. Inside the REPL each folder is one palette select (same
    rows as the standalone widget), so the browser never starts a second
    Application.
    """
    if (installed := host.active()) is not None:
        current: Path | None = Path(start).expanduser() if start else None
        while True:
            where = "Drives / volumes" if current is None else str(current)
            options = [
                Option(id=row_id, label=label, meta=meta)
                for row_id, label, meta in browse_rows(current, validate)
            ]
            chosen = await installed.select(title, options, subtitle=where, frame_title=title)
            if chosen in (BACK, CANCEL):
                return chosen
            if chosen == USE:
                return current
            # ".." only appears inside a folder, never on the drive list.
            current = parent_of(current) if chosen == UP and current is not None else Path(chosen)

    widget = DirBrowserWidget(title=title, start=start, validate=validate)
    return await run_standalone(widget)
