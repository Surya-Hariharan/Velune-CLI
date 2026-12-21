"""Aligned ``label  value`` sections, shared by ``/stats`` and ``/rig``."""

from __future__ import annotations

from collections.abc import Iterable

from rich.console import RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from velune.cli import design

#: One label width for every section, so values line up down the whole page.
_LABEL_WIDTH = 14
_BAR_CELLS = 10

#: A label and its value. Values may name hardware or models, so none is read as markup.
Row = tuple[str, "str | Text"]


def bar(percent: float) -> Text:
    """``███░░░░░░░ 31%``, coloured by how close to full it is."""
    percent = max(0.0, min(100.0, percent))
    color = {"ok": design.OK, "warn": design.WARN, "danger": design.DANGER}[
        design.context_state(percent)
    ]
    filled = round(percent / 100 * _BAR_CELLS)
    if percent > 0:
        filled = max(1, filled)  # never draw a used resource as empty
    text = Text("█" * filled, style=color)
    text.append("░" * (_BAR_CELLS - filled), style=design.MUTED)
    text.append(" <1%" if 0 < percent < 0.5 else f" {percent:.0f}%")
    return text


def section(title: str, rows: Iterable[Row]) -> list[RenderableType]:
    """A heading over its rows, or nothing when there are no rows."""
    rows = list(rows)
    if not rows:
        return []
    table = Table(box=None, show_header=False, pad_edge=True, padding=design.PADDING_DEFAULT)
    table.add_column(
        style=design.MUTED,
        no_wrap=True,
        overflow="ellipsis",
        min_width=_LABEL_WIDTH,
        max_width=_LABEL_WIDTH + 8,
    )
    table.add_column(style=design.WHITE, overflow="fold")
    for label, value in rows:
        table.add_row(Text(label), value if isinstance(value, Text) else Text(value))
    return [Text(f"  {title}", style=f"bold {design.ACCENT}"), Padding(table, (0, 0, 0, 2))]


def note(text: str) -> RenderableType:
    """A muted line below the sections."""
    return Padding(Text(text, style=design.MUTED), (0, 0, 0, 2))
