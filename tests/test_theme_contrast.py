"""Every theme is readable, in truecolor and in the 256 colours most terminals fall back to."""

from __future__ import annotations

import pytest
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.output.vt100 import _256_colors
from rich.color import Color

from velune.cli import design, themes
from velune.cli.interactive import panel
from velune.cli.theme_palette import _VISIBLE_ROWS, ThemePalette

SURFACES = ("background", "panel", "selection")
TEXT = (
    *("primary", "secondary", "accent", "accent_soft", "foreground", "foreground_dim"),
    *("muted", "success", "warning", "error", "info"),
)
#: Themes from before the contrast rule. They keep their surfaces and faint borders.
ORIGINAL = {"velune", "amber", "emerald", "crimson", "azure"}


def _rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


def _as_256(value: str) -> tuple[int, int, int]:
    return tuple(Color.from_ansi(_256_colors[_rgb(value)]).get_truecolor())


def _luminance(rgb) -> float:
    parts = [c / 255 for c in rgb]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b) -> float:
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", themes.list_themes(), ids=lambda t: t.id)
@pytest.mark.parametrize("shown", [_rgb, _as_256], ids=["truecolor", "256"])
def test_text_is_readable_on_every_surface(theme, shown):
    limit = 4.5 if shown is _rgb or theme.id not in ORIGINAL else 3.7
    surfaces = [shown(getattr(theme, name)) for name in SURFACES]
    for role in TEXT:
        worst = min(_contrast(shown(getattr(theme, role)), s) for s in surfaces)
        assert worst >= limit, f"{theme.id}.{role}: {worst:.2f}"
    assert surfaces[2] not in surfaces[:2], "a selected row must stand out"
    if theme.id not in ORIGINAL:
        assert len(set(surfaces)) == 3
        assert min(_contrast(shown(theme.border), s) for s in surfaces[:2]) >= 3


def test_pickers_follow_a_theme_change():
    before = design.active_theme()
    try:
        design.apply_theme(themes.get("ember"))
        assert themes.get("ember").panel in panel.TITLE
        design.apply_theme(themes.get("glacier"))
        assert themes.get("glacier").panel in panel.TITLE
        assert themes.get("glacier").muted in panel.MUTED
    finally:
        design.apply_theme(before)


def test_the_theme_list_scrolls_instead_of_overflowing(monkeypatch):
    palette = ThemePalette()
    monkeypatch.setattr(palette, "query", lambda: "")
    for index, theme in enumerate(themes.list_themes()):
        palette.model.matches("")
        palette.model.selected_index = index
        text = "".join(part for _, part in palette.render_themes())
        assert theme.name in text
        assert text.count("●") == _VISIBLE_ROWS
        details = "".join(part for _, part in palette.render_details())
        assert all(name in details for name in ("surface", "selection", "border", "info"))


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"COLORTERM": "truecolor"}, ColorDepth.TRUE_COLOR),
        ({"COLORTERM": "24bit"}, ColorDepth.TRUE_COLOR),
        ({}, None),
        ({"COLORTERM": "truecolor", "NO_COLOR": "1"}, None),
        ({"COLORTERM": "truecolor", "PROMPT_TOOLKIT_COLOR_DEPTH": "DEPTH_4_BIT"}, None),
    ],
)
def test_exact_colours_are_used_when_the_terminal_offers_them(monkeypatch, env, expected):
    from velune.cli.fullscreen import _color_depth

    for name in ("COLORTERM", "NO_COLOR", "PROMPT_TOOLKIT_COLOR_DEPTH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert _color_depth() is expected
