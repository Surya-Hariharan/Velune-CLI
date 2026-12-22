"""Text diagrams in replies are redrawn cleanly, never lose text, and never swallow real code."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from velune.cli import design
from velune.cli.rendering.diagram import is_diagram, parse_edges, straighten_boxes
from velune.cli.rendering.markdown import CustomMarkdown

# Both diagrams are from a real reply, crooked borders included.
BOXES = """+-------------------+       +-------------------+       +-------------------+
|   Target Finder   | <---> |   Ligand Designer  | <---> |   ADME Predictor   |
| (biology expert) |       | (chemistry expert) |       | (pharmacology expert)|
+-------------------+       +-------------------+       +-------------------+
          |                           |                           |
          v                           v                           v
   Gene‑expression &   Molecular‑graph   Virtual‑screening         Toxicity & safety
   pathway analysis   generation               models
"""
EDGES = """[Target Finder] --(identifies)--> [Ligand Designer]
[Target Finder] --(provides)--> [ADME Predictor]
[Ligand Designer] --(generates)--> [Virtual Screening]
[ADME Predictor] --(feeds)--> [Toxicity & Safety]
[Virtual Screening] --(returns)--> [Ligand Designer] (refinement loop)
"""
LABELS = (
    "Target Finder",
    "Ligand Designer",
    "ADME Predictor",
    "Virtual Screening",
    "Toxicity & Safety",
    "identifies",
    "provides",
    "generates",
    "feeds",
    "returns",
    "refinement loop",
)


class _Cp1252File(io.StringIO):
    encoding = "cp1252"  # type: ignore[assignment]


def render(code: str, width: int = 80, lang: str = "", *, ascii_only=False, streaming=False) -> str:
    buf = _Cp1252File() if ascii_only else io.StringIO()
    console = Console(file=buf, width=width, color_system=None, legacy_windows=False)
    console.print(CustomMarkdown(f"```{lang}\n{code}\n```", streaming=streaming))
    return buf.getvalue()


@pytest.mark.parametrize("width", [60, 80, 150])
def test_an_arrow_list_becomes_a_tree_with_every_label(width):
    out = render(EDGES, width)
    for label in LABELS:
        assert label in out
    assert "├─ identifies ─▶ Ligand Designer" in out
    assert "Ligand Designer ↩ (refinement loop)" in out
    assert "diagram" in out and "--(" not in out
    assert all(len(line.rstrip()) <= width for line in out.splitlines())


@pytest.mark.parametrize("width", [80, 150])
def test_box_art_gets_straight_borders(width):
    lines = render(BOXES, width).splitlines()
    top = next(i for i, line in enumerate(lines) if "┌" in line)
    row = lines[top : top + 4]
    corners = [i for i, ch in enumerate(row[0]) if ch in "┌┐"]
    assert len(corners) == 6
    for line in row[1:3]:
        assert all(line[i] == "│" for i in corners)
    assert [i for i, ch in enumerate(row[3]) if ch in "└┘"] == corners
    # Each arrow head sits under the middle of its box.
    heads = [i for i, ch in enumerate(lines[top + 5]) if ch == "▼"]
    middles = [(corners[k] + corners[k + 1]) // 2 for k in (0, 2, 4)]
    assert heads == middles
    assert "(pharmacology expert)" in row[2]


def test_a_diagram_wider_than_the_window_is_cut_and_says_so():
    out = render(BOXES, 60)
    assert "Widen the window" in out
    assert all(len(line.rstrip()) <= 60 for line in out.splitlines())
    assert "Widen the window" not in render(BOXES, 150)


def test_stacked_boxes_dividers_and_lists_inside_boxes():
    code = """+--------+
| Input |
+--------+
    |
    v
+-----------+
| Parser |
+-----------+
| - lex |
|   - tokens |
+-----------+"""
    out = straighten_boxes(code, 76)
    assert out is not None
    assert "├" in out and "│ - lex      │" in out and "│   - tokens │" in out


@pytest.mark.parametrize(
    "code",
    [
        "+----+\n| a | b |\n+----+",  # more cells than boxes
        "+----+\n| a |",  # never closed
        "+---+---+\n| a | b |\n+---+---+",  # a table, not boxes
        "| only | pipes |",
        "+----+\n| a |\n+----+\n  | |\n",  # two connectors for one box
    ],
)
def test_anything_unclear_is_shown_as_written(code):
    assert straighten_boxes(code, 76) is None
    if is_diagram(code, ""):
        for line in code.splitlines():
            assert line.rstrip() in render(code)


@pytest.mark.parametrize("lang", ["python", "sql", "rust", "bash", "json"])
def test_a_fence_with_a_language_is_always_code(lang):
    for code in (EDGES, BOXES, "x = '█▇▆ ┌─┐'"):
        assert not is_diagram(code, lang)
    assert "╭" not in render("def f(a) -> int:\n    return a", lang=lang)


@pytest.mark.parametrize(
    "code",
    [
        "def f(x) -> int\ndef g(y) -> str",
        "old.txt -> new.txt\na.py -> b.py",
        "$ git status\nOn branch main",
        "a -> b",
        "if a > b:\n  c -> d",
    ],
)
def test_plain_text_with_arrows_is_not_a_graph(code):
    assert parse_edges(code) is None and not is_diagram(code, "text")


@pytest.mark.parametrize(
    ("line", "edges"),
    [
        ("A --calls--> B --> C", [("A", "B", "calls"), ("B", "C", "")]),
        ("[A] -> [B] → [C]", [("A", "B", ""), ("B", "C", "")]),
        ("A -- re-ranks --> B\nB ==> C", [("A", "B", "re-ranks"), ("B", "C", "")]),
        ("[a b] --[x y]--> [c]\n[c] ──▶ [d]", [("a b", "c", "x y"), ("c", "d", "")]),
    ],
)
def test_arrow_styles(line, edges):
    parsed = parse_edges(line)
    assert parsed is not None and parsed[0] == edges


def test_a_loop_is_drawn_once():
    out = render("[A] --> [B]\n[B] --> [A]")
    assert "A\n" not in out and out.count("↩") == 1


def test_an_ascii_console_gets_ascii_only():
    for code in (EDGES, BOXES.replace("‑", "-")):
        out = render(code, 100, ascii_only=True)
        assert out.isascii(), out
        assert "Target Finder" in out


def test_every_partial_stream_renders_and_shows_the_text_as_it_arrives():
    for code in (BOXES, EDGES):
        for cut in range(1, len(code)):
            render(code[:cut], streaming=True)
            render(code[:cut])
    partial = render(EDGES[: EDGES.index("[ADME Predictor] --")], streaming=True)
    assert "╭" in partial and "--(identifies)-->" in partial


def test_a_very_long_line_stays_fast():
    import time

    start = time.perf_counter()
    is_diagram("]" + "-" * 50_000, "", streaming=True)
    assert time.perf_counter() - start < 1


def test_headings_use_the_theme_colours():
    buf = io.StringIO()
    console = Console(file=buf, width=60, color_system="truecolor", force_terminal=True)
    console.print(CustomMarkdown("## Title\n\n`code`"))
    r, g, b = (int(design.ACCENT.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
    assert f"38;2;{r};{g};{b}" in buf.getvalue()
    assert "35m" not in buf.getvalue()  # Rich's default magenta
