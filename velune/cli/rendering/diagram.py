"""Text diagrams in replies: arrow lists, ASCII box art and charts, all in one frame.

Models draw diagrams as plain text inside a code fence. Shown as source code they get line
numbers, a grey background and crooked boxes. Here an arrow list (``[A] --(feeds)--> [B]``)
becomes a tree, box art gets straight borders, and anything that is not fully understood is
shown exactly as written. Redrawing never drops text: when in doubt, the original wins.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from rich import box
from rich.cells import cell_len, set_cell_size
from rich.console import RenderableType
from rich.panel import Panel
from rich.text import Text

from velune.cli import design

Edge = tuple[str, str, str]  # source, target, label

#: Fences that may hold a diagram. Any other language is code, whatever it contains.
_TEXT_LEXERS = frozenset({"", "text", "txt", "plain", "plaintext"})
_DIAGRAM_LEXERS = frozenset({"ascii", "chart", "diagram", "graph"})
_CHART_GLYPHS = frozenset("█▇▆▅▄▃▂▁▏▎▍▌▋▊▉░▒▓┌┐└┘├┤┬┴┼─│╭╮╯╰═║")
_BARS = frozenset("█▇▆▅▄▃▂▁▏▎▍▌▋▊▉░▒▓")

_BORDER = re.compile(r"\+[-=]{2,}\+")
_BRACKET_EDGE = re.compile(r"\][^\[\]\n]*[-─=]*[>→▶][^\[\]\n]*\[")

# ── detection ────────────────────────────────────────────────────────────────


def is_diagram(code: str, lexer: str, *, streaming: bool = False) -> bool:
    """Whether a fence is a diagram. A fence still arriving counts from its first sign."""
    if lexer in _DIAGRAM_LEXERS:
        return True
    if lexer not in _TEXT_LEXERS:
        return False
    if sum(ch in _CHART_GLYPHS for ch in code) >= 3:
        return True
    lines = [line for line in code.splitlines() if len(line) <= _MAX_LINE]
    needed = 1 if streaming else 2
    return (
        sum(bool(_BORDER.search(line)) for line in lines) >= needed
        or sum(bool(_BRACKET_EDGE.search(line)) for line in lines) >= needed
        or parse_edges(code, lexer) is not None
    )


# ── arrow lists ──────────────────────────────────────────────────────────────

_LABEL = r"((?:[^-─<>()\[\]|]|(?<=\w)-(?=\w))+?)"
_ARROW = re.compile(
    rf"\s*(?:[-─]{{1,3}}\s*[(\[|]\s*{_LABEL}\s*[)\]|]\s*[-─]{{1,3}}[>▶]"  # --(label)-->
    rf"|[-─]{{2,3}}\s*{_LABEL}\s*[-─]{{1,3}}[>▶]"  # --label-->
    r"|[-─=]+[>▶]|[→▶])\s*"
)
_NOTE = re.compile(r"\s+\(([^()]+)\)$")
_MAX_EDGES = 80
#: Longer lines are data, not a drawing, and would be slow to search on every streaming update.
_MAX_LINE = 400


def _split_line(line: str) -> tuple[list[str], list[str], str, bool] | None:
    """``[A] --(x)--> [B] (note)`` as (nodes, labels, note, all nodes bracketed)."""
    if len(line) > _MAX_LINE:
        return None
    arrows = list(_ARROW.finditer(line))
    if not arrows:
        return None
    note = ""
    if found := _NOTE.search(line, arrows[-1].end()):
        note, line = found.group(1), line[: found.start()]
    starts = [0, *(a.end() for a in arrows)]
    ends = [*(a.start() for a in arrows), len(line)]
    nodes: list[str] = []
    bracketed = True
    for start, end in zip(starts, ends, strict=True):
        name = line[start:end].strip()
        if len(name) > 2 and name[0] == "[" and name[-1] == "]":
            name = name[1:-1].strip()
        else:
            bracketed = False
        if not name or len(name) > 60 or re.search(r"[<>|\[\]→▶]|--", name):
            return None
        nodes.append(name)
    return nodes, [(a.group(1) or a.group(2) or "").strip() for a in arrows], note, bracketed


def parse_edges(code: str, lexer: str = "") -> tuple[list[Edge], dict[int, str]] | None:
    """The edges of an arrow list and the notes on them, or None if any line is not one."""
    edges: list[Edge] = []
    notes: dict[int, str] = {}
    explicit = lexer in _DIAGRAM_LEXERS  # labels, brackets or the fence say it is a graph
    for line in code.splitlines():
        if not line.strip():
            continue
        parts = _split_line(line.strip())
        if parts is None:
            return None
        nodes, labels, note, bracketed = parts
        explicit = explicit or bracketed or any(labels)
        edges += zip(nodes, nodes[1:], labels, strict=False)
        if note:
            notes[len(edges) - 1] = note
    if not 2 <= len(edges) <= _MAX_EDGES:
        return None
    # Plain "a -> b" lines are also how renames, type signatures and logs look, so they count
    # only when they connect to each other.
    connected = {src for src, _, _ in edges} & {dst for _, dst, _ in edges}
    return (edges, notes) if explicit or connected else None


def render_graph(
    labels: dict[str, str],
    edges: list[Edge],
    *,
    notes: dict[int, str] | None = None,
    ascii_only: bool = False,
) -> Text:
    """Draw a directed graph as a tree. A node already drawn is marked instead of repeated."""
    tee, corner, bar, dash, head, again = (
        ("|-", "`-", "|  ", "-", ">", " (see above)")
        if ascii_only
        else ("├─", "└─", "│  ", "─", "▶", " ↩")
    )
    children: dict[str, list[tuple[str, str, str]]] = {}
    for index, (src, dst, text) in enumerate(edges):
        children.setdefault(src, []).append((dst, text, (notes or {}).get(index, "")))
    targets = {dst for _, dst, _ in edges}
    lines: list[Text] = []
    shown: set[str] = set()

    def emit(node: str, prefix: str, connector: str, edge: str, note: str) -> None:
        seen = node in shown
        line = Text(prefix + connector, style=design.FAINT)
        if edge:
            line.append(f" {edge} ", style=design.MUTED).append(dash)
        if connector:
            line.append(f"{head} ")
        line.append(labels[node], style=design.MUTED if seen else f"bold {design.INFO}")
        line.append(again if seen else "", style=design.MUTED)
        line.append(f" ({note})" if note else "", style=design.MUTED)
        lines.append(line)
        if seen:
            return
        shown.add(node)
        below = prefix + ("" if not connector else bar if connector == tee else "   ")
        kids = children.get(node, [])
        for number, (kid, text, kid_note) in enumerate(kids, 1):
            emit(kid, below, corner if number == len(kids) else tee, text, kid_note)

    # Nodes nothing points to first, then loops that none of those reach.
    for node in [n for n in labels if n not in targets] + list(labels):
        if node not in shown:
            emit(node, "", "", "", "")
    return Text("\n").join(lines)


# ── box art ──────────────────────────────────────────────────────────────────

# Unicode box art is read as its ASCII equivalent and drawn again.
_TO_ASCII = str.maketrans("┌┐└┘╭╮╯╰├┤─═┬┴│║▼▲▶◀", "++++++++++----||v^><")
_CONNECTORS = re.compile(r"^[|vV^\s]+$")
_LINK = re.compile(r"^(<?)(-*)(>?)$")
#: Everything a redraw may change. What is left must be identical before and after.
_DRAWING = re.compile(r"[\s+\-=|<>─│┌┐└┘├┤▶◀▼▲]")


@dataclass
class _Row:
    """One row of side-by-side boxes."""

    centers: list[float]
    sections: list[list[tuple[list[str], list[str]]]] = field(default_factory=lambda: [[]])

    def cells(self, index: int) -> list[str]:
        return [cells[index] for section in self.sections for cells, _gaps in section]

    def links(self, index: int) -> list[str]:
        return [gaps[index] for section in self.sections for _cells, gaps in section]


def _borders(line: str) -> list[re.Match[str]]:
    """The box borders on *line*, or none if it holds anything else."""
    return list(_BORDER.finditer(line)) if not _BORDER.sub("", line).strip() else []


def _content(line: str, boxes: int) -> tuple[list[str], list[str]] | None:
    """*line* as (text in each box, text between boxes)."""
    parts = line.split("|")
    if len(parts) != 2 * boxes + 1 or parts[0].strip() or parts[-1].strip():
        return None
    return parts[1::2], [gap.strip() for gap in parts[2:-1:2]]


def _read_row(lines: list[str], start: int) -> tuple[_Row, int] | None:
    """The row of boxes whose top border is ``lines[start]``, and the line after it."""
    top = _borders(lines[start])
    row = _Row([(m.start() + m.end() - 1) / 2 for m in top])
    index = start + 1
    while index < len(lines):
        if (content := _content(lines[index], len(top))) is not None:
            row.sections[-1].append(content)
        elif len(_borders(lines[index])) == len(top) and row.sections[-1]:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if _content(following, len(top)) is None:
                return row, index + 1
            row.sections.append([])  # a divider inside the boxes
        else:
            return None
        index += 1
    return None


def _align(cells: list[str]) -> tuple[list[str], int]:
    """A box's lines without their outer padding, and the width they need."""
    centered = any(c.startswith("  ") and c.endswith("  ") and c.strip() for c in cells)
    if centered:
        lines = [c.strip() for c in cells]
    else:  # keep indentation inside the box, such as a list
        used = [len(c) - len(c.lstrip()) for c in cells if c.strip()]
        lines = [c[min(used, default=0) :].rstrip() for c in cells]
    width = max(map(cell_len, lines), default=0)
    if centered:
        lines = [" " * ((width - cell_len(c)) // 2) + c for c in lines]
    return [set_cell_size(c, width) for c in lines], width


def _draw_link(text: str, limit: int | None, ascii_only: bool) -> str:
    """``<--->`` with drawn heads and at most *limit* dashes; other text unchanged."""
    link = _LINK.match(text)
    if link is None or not text:
        return text
    left, dashes, right = link.groups()
    shaft = len(dashes) if limit is None else min(len(dashes), limit)
    if ascii_only:
        return left + "-" * max(shaft, 1) + right
    return ("◀" if left else "") + "─" * shaft + ("▶" if right else "")


def _draw_row(row: _Row, width: int, ascii_only: bool) -> tuple[list[str], list[int]]:
    """The row's lines with even boxes, and the column of each box's center."""
    h, v, top, middle, bottom = (
        ("-", "|", "++", "++", "++") if ascii_only else ("─", "│", "┌┐", "├┤", "└┘")
    )
    count = len(row.centers)
    aligned = [_align(row.cells(i)) for i in range(count)]
    sizes = [w + 4 for _, w in aligned]
    lefts: list[int] = []
    # As drawn; then with shorter links; then packed to the left as well.
    for limit, packed in ((None, False), (1, False), (1, True), (0, True)):
        gaps = [
            max((cell_len(_draw_link(t, limit, ascii_only)) for t in row.links(i)), default=0) + 2
            for i in range(count - 1)
        ]
        lefts = []
        for i, size in enumerate(sizes):
            earliest = lefts[-1] + sizes[i - 1] + gaps[i - 1] if i else 0
            wanted = 0 if packed else round(row.centers[i] - (size - 1) / 2)
            lefts.append(max(earliest, wanted))
        if lefts[-1] + sizes[-1] <= width:
            break

    def place(pieces: list[str]) -> str:
        line = ""
        for left, piece in zip(lefts, pieces, strict=True):
            line += " " * (left - cell_len(line)) + piece
        return line

    def border(ends: str) -> str:
        return place([ends[0] + h * (size - 2) + ends[1] for size in sizes])

    out = [border(top)]
    index = 0
    for number, section in enumerate(row.sections):
        if number:
            out.append(border(middle))
        for _cells, links in section:
            line = ""
            for i in range(count):
                if i:
                    room = lefts[i] - cell_len(line)
                    text = _draw_link(links[i - 1], limit, ascii_only)
                    line += " " * ((room - cell_len(text)) // 2) + text
                line += " " * (lefts[i] - cell_len(line)) + f"{v} {aligned[i][0][index]} {v}"
            out.append(line)
            index += 1
    out.append(border(bottom))
    return out, [left + (size - 1) // 2 for left, size in zip(lefts, sizes, strict=True)]


def _draw_connectors(line: str, row: _Row, centers: list[int], ascii_only: bool) -> str | None:
    """A line of ``|`` and ``v`` marks, each moved under the center of its box."""
    marks: dict[int, str] = {}
    for column, mark in enumerate(line):
        if mark == " ":
            continue
        nearest = min(range(len(centers)), key=lambda i: abs(row.centers[i] - column))
        if centers[nearest] in marks:
            return None  # two marks for one box: not a plain connector line
        mark = mark.lower()
        marks[centers[nearest]] = mark if ascii_only else {"|": "│", "v": "▼", "^": "▲"}[mark]
    return "".join(marks.get(column, " ") for column in range(max(marks) + 1))


def straighten_boxes(code: str, width: int, *, ascii_only: bool = False) -> str | None:
    """*code* with its boxes drawn straight, or None if that is not certain to be right."""
    lines = code.expandtabs(4).translate(_TO_ASCII).splitlines()
    originals = code.expandtabs(4).splitlines()
    out: list[str] = []
    before: list[str] = []
    after: list[str] = []
    row: _Row | None = None
    centers: list[int] = []
    index = 0
    while index < len(lines):
        if _borders(lines[index]):
            read = _read_row(lines, index)
            if read is None:
                return None
            row, following = read
            drawn, centers = _draw_row(row, width, ascii_only)
            before += lines[index:following]
            after += drawn
            out += drawn
            index = following
            continue
        line = lines[index]
        if line.strip() and _CONNECTORS.match(line):
            if row is None:
                return None
            moved = _draw_connectors(line, row, centers, ascii_only)
            if moved is None:
                return None
            out.append(moved)
        elif "|" in line or _BORDER.search(line):
            return None  # part of a box this reader does not understand
        else:
            out.append(originals[index])
        index += 1
    if row is None or _DRAWING.sub("", "".join(before)) != _DRAWING.sub("", "".join(after)):
        return None
    return "\n".join(line.rstrip() for line in out)


# ── the frame ────────────────────────────────────────────────────────────────


def _title(code: str) -> str:
    if any(ch in _BARS for ch in code):
        return "chart"
    if "├──" in code or "└──" in code:
        return "tree" if "┌" not in code else "diagram"
    joined = Counter(bool(re.search(r"\+[-=]+\+[-=]+\+|[┬┼]", ln)) for ln in code.splitlines())
    return "table" if joined[True] >= 2 else "diagram"


def frame(body: Text, width: int, title: str = "diagram") -> Iterator[RenderableType]:
    """*body* in the frame every diagram gets, cropped (never wrapped) to *width*."""
    room = max(width - 4, 1)
    lines = body.split("\n", allow_blank=True)
    cut = any(line.cell_len > room for line in lines)
    for line in lines:
        line.truncate(room, overflow="ellipsis")
    shown = Text("\n", no_wrap=True, overflow="crop").join(lines)
    shown.no_wrap = True
    yield Panel(
        shown,
        box=box.ROUNDED,
        title=Text(title, style=design.MUTED),
        title_align="left",
        border_style=design.FAINT,
        padding=(0, 1),
        expand=False,
    )
    if cut:
        yield Text("  Cut to fit. Widen the window to see the rest.", style=design.MUTED)


def render_diagram(
    code: str, lexer: str, width: int, *, streaming: bool = False, ascii_only: bool = False
) -> Iterator[RenderableType]:
    """A diagram fence, redrawn once it has fully arrived."""
    title = _title(code)
    body = Text(code.expandtabs(4), style=design.WHITE)
    if not streaming and title == "diagram":
        if parsed := parse_edges(code, lexer):
            edges, notes = parsed
            names = {name: name for src, dst, _ in edges for name in (src, dst)}
            body = render_graph(names, edges, notes=notes, ascii_only=ascii_only)
        elif straight := straighten_boxes(code, max(width - 4, 1), ascii_only=ascii_only):
            body = Text(straight, style=design.WHITE)
    yield from frame(body, width, title)
