"""Shared "command palette" panel chrome for standalone interactive widgets.

The REPL's floating command palette (``velune.cli.command_palette``) is the
surface users learn the app through: a framed, surfaced panel with a search
column on the left and a detail column on the right. Every other picker in the
app — choosing a provider to connect, entering its API key — used a bare
left-aligned list on the default background, so the same act of "pick a thing"
looked like two different products depending on which command you reached it
from.

This module holds the chrome those widgets share with the palette so the look
is defined once. It deliberately does *not* import ``command_palette``: that
module renders through ``class:palette.*`` style names registered on the REPL's
long-lived Application, and standalone widgets run in their own throwaway
Application with no style registry. The colors therefore come straight from
``design`` as inline fragment styles, which resolve anywhere.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.layout.containers import AnyContainer, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.widgets import Frame

from velune.cli import design

if TYPE_CHECKING:
    # Looked up on every access by ``__getattr__`` below.
    PANEL_STYLE: str
    TITLE: str
    LABEL: str
    QUERY: str
    GROUP: str
    ROW: str
    SELECTED: str
    TEXT: str
    CODE: str
    MUTED: str
    WARNING: str


def _styles() -> dict[str, str]:
    """The fragment styles in the active theme, mirroring the palette.* names one-for-one."""
    surface = f"bg:{design.SURFACE}"
    return {
        # For the Frame and every Window in it, so that fragments with only a
        # foreground colour inherit the panel's background.
        "PANEL_STYLE": f"{surface} fg:{design.FAINT}",
        "TITLE": f"{surface} fg:{design.WHITE} bold",
        "LABEL": f"{surface} fg:{design.MUTED} bold",
        "QUERY": f"{surface} fg:{design.ACCENT} bold",
        "GROUP": f"{surface} fg:{design.MUTED} bold",
        "ROW": f"{surface} fg:{design.WHITE}",
        "SELECTED": f"bg:{design.LIGHT_BG} fg:{design.ACCENT_SOFT} bold",
        "TEXT": f"{surface} fg:{design.WHITE}",
        "CODE": f"{surface} fg:{design.ACCENT_SOFT}",
        "MUTED": f"{surface} fg:{design.MUTED}",
        "WARNING": f"{surface} fg:{design.WARN}",
    }


def __getattr__(name: str) -> str:
    """``panel.TITLE`` and friends, computed when read.

    As plain constants they were fixed at import, so every picker kept the first theme
    after the user switched to another.
    """
    try:
        return _styles()[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None


def _panel_style() -> str:
    """The panel background as a callable, for containers that outlive a theme change."""
    return _styles()["PANEL_STYLE"]


def framed(body: AnyContainer, title: str | Callable[[], str]) -> Frame:
    """Wrap *body* in the palette's titled, surfaced frame.

    *title* may be a callable, for hosts whose caption changes while the frame
    stays on screen — ``InlineFlow`` re-titles one long-lived frame as the user
    moves between steps. A plain string is read once, at construction.
    """

    def _caption() -> StyleAndTextTuples:
        text = title() if callable(title) else title
        return [(f"bg:{design.SURFACE} fg:{design.ACCENT} bold", f" {text.upper()} ")]

    frame = Frame(body, title=_caption)
    # Frame only takes a fixed string, but the container it builds accepts a callable.
    frame.container.style = lambda: f"class:frame {_panel_style()}"
    return frame


def two_pane(
    left: Callable[[], StyleAndTextTuples],
    right: Callable[[], StyleAndTextTuples],
) -> VSplit:
    """Search column | divider | detail column, at the palette's proportions."""
    left_window = Window(
        content=FormattedTextControl(left),
        width=Dimension(min=20, preferred=34),
        dont_extend_width=False,
        style=_panel_style,
    )
    divider = Window(width=1, char="|", style=_panel_style)
    right_window = Window(
        content=FormattedTextControl(right),
        width=Dimension(min=20, weight=2),
        style=_panel_style,
    )
    return VSplit([left_window, divider, right_window], padding=1, padding_style=_panel_style)


def window_start(total: int, selected: int, limit: int) -> int:
    """First visible row index so *selected* stays centered in a *limit* window."""
    if total <= limit:
        return 0
    return min(max(0, selected - limit // 2), total - limit)
