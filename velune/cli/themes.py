"""The canonical Velune colour-theme registry.

One registry, one active-theme state. Every colour the CLI paints originates
from a :class:`Theme` here and reaches call sites through the role-named
constants in :mod:`velune.cli.design` — nothing downstream should carry a raw
``#rrggbb`` literal of its own.

Why a token set rather than a single accent swap
------------------------------------------------
A theme is a coherent colour *system*: swapping only the accent leaves the
neutrals tuned for the original hue and the result reads as the default theme
wearing a hat. Each theme below therefore carries its own background, panel,
selection, and border neutrals, subtly temperature-matched to its accent (a
warm near-black under Amber, a cool one under Azure), plus its own severity
trio picked to stay distinguishable *against that background*.

Contrast
--------
Every text colour has a WCAG contrast of at least 4.5:1 on the background, the panel and a
selected row, in truecolor and in prompt_toolkit's 256-colour conversion;
``tests/test_theme_contrast.py`` checks it. ``border`` is for lines, not text.
All themes are dark: ``--plain`` prints on the terminal's own background.

Relationship to accessibility settings
--------------------------------------
A theme defines the palette. Colourblind mode and reduced motion are
independent modifiers layered on top and are *not* themes — see
``design.set_colorblind_mode`` / ``design.set_reduced_motion``. Colourblind
mode overrides whatever severity trio the active theme supplies, because the
Okabe-Ito hues exist precisely to be theme-independent.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Theme id used whenever none is configured, or a configured one is unknown.
DEFAULT_THEME_ID = "velune"


@dataclass(frozen=True, slots=True)
class Theme:
    """A complete colour system.

    Field names are *roles*, not hues: ``primary`` is "the brand accent for
    this theme", which is amber under Amber Gold. Renaming a role would ripple
    through every surface, so the roles are deliberately generic.
    """

    id: str
    name: str
    description: str

    # --- Brand / accent ---------------------------------------------------
    #: Primary accent — wordmark, prompt glyph, headings, command palette.
    primary: str
    #: Dimmer primary — secondary elements, arrows, selected-row text.
    secondary: str
    #: Companion accent, a distinct hue from ``primary``. The model palette
    #: occupies the same screen rectangle the command palette just vacated, so
    #: it needs a different hue or the swap reads as the list re-sorting itself.
    accent: str
    #: Dimmer companion accent.
    accent_soft: str

    # --- Neutrals ---------------------------------------------------------
    background: str  #: Fullscreen REPL background.
    foreground: str  #: Primary body text.
    foreground_dim: str  #: Neutral secondary text.
    muted: str  #: Dim/secondary text.
    border: str  #: Frame glyphs, separators, dividers.
    panel: str  #: Panel / palette surface background.
    selection: str  #: Selected-row background.

    # --- Semantic ---------------------------------------------------------
    success: str
    warning: str
    error: str
    info: str

    # --- Brand gradient (wordmark, progress fills) ------------------------
    gradient: tuple[str, str, str]


#: The default identity. Its secondary, muted and error colours were lightened slightly
#: from the original values, which were hard to read on a selected row.
_VELUNE = Theme(
    id="velune",
    name="Velune",
    description="Electric indigo and cyan-blue on near-black — the default identity",
    primary="#818cf8",
    secondary="#757dde",
    accent="#38bdf8",
    accent_soft="#0ea5e9",
    background="#0a0a0a",
    foreground="#e8e8e6",
    foreground_dim="#a3a3a1",
    muted="#868684",
    border="#4a4a48",
    panel="#131311",
    selection="#1e1e1c",
    success="#7a9b82",
    warning="#b3966e",
    error="#b57472",
    info="#96a8ae",
    gradient=("#a78bfa", "#60a5fa", "#2dd4bf"),
)

_AMBER = Theme(
    id="amber",
    name="Amber Gold",
    description="Warm amber and soft brass on a warm near-black",
    primary="#f0b429",
    secondary="#c98f1e",
    accent="#e8894a",
    accent_soft="#c4703a",
    background="#0c0a07",
    foreground="#ece7dd",
    foreground_dim="#a8a094",
    muted="#8e867a",
    border="#4d463b",
    panel="#15110c",
    selection="#211a11",
    success="#9aa06a",
    warning="#d9a441",
    error="#c37460",
    info="#b0a58c",
    gradient=("#f7d774", "#f0b429", "#d97706"),
)

_EMERALD = Theme(
    id="emerald",
    name="Emerald",
    description="Deep emerald and sea-green on a cool near-black",
    primary="#34d399",
    secondary="#10a37f",
    accent="#5eead4",
    accent_soft="#2dbcaa",
    background="#070b09",
    foreground="#e3ece7",
    foreground_dim="#98a89f",
    muted="#7b8c84",
    border="#3d4b44",
    panel="#0d1310",
    selection="#151f1a",
    success="#4ade80",
    warning="#c2a05a",
    error="#c9736c",
    info="#8fb3a6",
    gradient=("#6ee7b7", "#34d399", "#0d9488"),
)

_CRIMSON = Theme(
    id="crimson",
    name="Crimson",
    description="Restrained crimson and dusty rose on a deep neutral black",
    primary="#e5484d",
    secondary="#c86367",
    accent="#f0918f",
    accent_soft="#c96b6b",
    background="#0b0708",
    foreground="#ede4e4",
    foreground_dim="#a89a9b",
    muted="#8d8081",
    border="#4b3e3f",
    panel="#140e0f",
    selection="#1f1618",
    success="#82a37f",
    warning="#c9a05e",
    error="#f0625f",
    info="#ab989b",
    gradient=("#fda4af", "#e5484d", "#9f1239"),
)

_AZURE = Theme(
    id="azure",
    name="Azure",
    description="Clear azure and steel blue on a cool slate black",
    primary="#3b9eff",
    secondary="#3787d8",
    accent="#67cfff",
    accent_soft="#3ba3c9",
    background="#070a0d",
    foreground="#e2e9f0",
    foreground_dim="#96a4b3",
    muted="#778593",
    border="#3c4652",
    panel="#0c1116",
    selection="#141c24",
    success="#6ba888",
    warning="#c4a15f",
    error="#cf7070",
    info="#8fa8bd",
    gradient=("#93c5fd", "#3b9eff", "#1d4ed8"),
)


_GRAPHITE = Theme(
    id="graphite",
    name="Graphite",
    description="Silver on neutral charcoal, one amber accent",
    primary="#d0d5dc",
    secondary="#9aa3af",
    accent="#f2a65a",
    accent_soft="#c9853f",
    background="#0b0c0e",
    foreground="#e9ebee",
    foreground_dim="#b3b9c1",
    muted="#9097a1",
    border="#666d77",
    panel="#15171a",
    selection="#24272c",
    success="#7fc296",
    warning="#dfb45c",
    error="#ec8080",
    info="#9fb6cc",
    gradient=("#f2a65a", "#d0d5dc", "#9aa3af"),
)

_ABYSS = Theme(
    id="abyss",
    name="Abyss",
    description="Deep-sea cyan with soft violet",
    primary="#4fd1e0",
    secondary="#35a5b5",
    accent="#b79cf5",
    accent_soft="#9a7fdd",
    background="#030d12",
    foreground="#dcecf1",
    foreground_dim="#a3bcc5",
    muted="#819ca6",
    border="#557582",
    panel="#0b1b22",
    selection="#11293a",
    success="#62cf9c",
    warning="#e3b85f",
    error="#f08585",
    info="#82bfdc",
    gradient=("#b79cf5", "#4fd1e0", "#35a5b5"),
)

_VERDIGRIS = Theme(
    id="verdigris",
    name="Verdigris",
    description="Aged-copper green with warm copper",
    primary="#62c7ac",
    secondary="#48a08a",
    accent="#dd9a6a",
    accent_soft="#c08359",
    background="#08100e",
    foreground="#e1ece8",
    foreground_dim="#a9bcb6",
    muted="#879c95",
    border="#5a736b",
    panel="#111c19",
    selection="#1b2e29",
    success="#8fce78",
    warning="#dcb65b",
    error="#ea8778",
    info="#8cc4c9",
    gradient=("#dd9a6a", "#62c7ac", "#48a08a"),
)

_ORCHID = Theme(
    id="orchid",
    name="Orchid",
    description="Orchid purple with clear sky blue",
    primary="#da8fe6",
    secondary="#b675c3",
    accent="#74c7ec",
    accent_soft="#55a3c8",
    background="#0f0912",
    foreground="#eee4f1",
    foreground_dim="#bfaec5",
    muted="#9f8da6",
    border="#755f7d",
    panel="#1a111f",
    selection="#2c1e34",
    success="#7fcb9a",
    warning="#e2b765",
    error="#f3808f",
    info="#abb2ea",
    gradient=("#74c7ec", "#da8fe6", "#b675c3"),
)

_SOLSTICE = Theme(
    id="solstice",
    name="Solstice",
    description="Bright gold with cool daylight blue",
    primary="#ffd166",
    secondary="#d1a441",
    accent="#8fb8ff",
    accent_soft="#739cde",
    background="#100d05",
    foreground="#f3ecda",
    foreground_dim="#c3b797",
    muted="#a29678",
    border="#786c4d",
    panel="#1e1a0f",
    selection="#30291a",
    success="#9ccb74",
    warning="#f5a14a",
    error="#f28072",
    info="#a9c0d8",
    gradient=("#8fb8ff", "#ffd166", "#d1a441"),
)

_GLACIER = Theme(
    id="glacier",
    name="Glacier",
    description="Pale ice blue with mint",
    primary="#a5d8ff",
    secondary="#74aedb",
    accent="#8ee3cf",
    accent_soft="#63b9a5",
    background="#090d14",
    foreground="#e8f0f8",
    foreground_dim="#afbdcc",
    muted="#8d9cad",
    border="#647588",
    panel="#121924",
    selection="#202b3b",
    success="#7bcfa3",
    warning="#e4be73",
    error="#f28b94",
    info="#9fb9f0",
    gradient=("#8ee3cf", "#a5d8ff", "#74aedb"),
)

_EMBER = Theme(
    id="ember",
    name="Ember",
    description="Glowing coral-orange with candle yellow",
    primary="#ff8a5b",
    secondary="#da744f",
    accent="#f5c26b",
    accent_soft="#cb9b48",
    background="#110906",
    foreground="#f4e7e1",
    foreground_dim="#c6afa6",
    muted="#a68e84",
    border="#7c6259",
    panel="#211510",
    selection="#33201a",
    success="#9cc27c",
    warning="#f0b84e",
    error="#ff7a7a",
    info="#c9b0a0",
    gradient=("#f5c26b", "#ff8a5b", "#da744f"),
)

_MULBERRY = Theme(
    id="mulberry",
    name="Mulberry",
    description="Berry pink with lavender",
    primary="#f27aa8",
    secondary="#d3749d",
    accent="#b9a5f0",
    accent_soft="#9482cd",
    background="#11070c",
    foreground="#f3e4ea",
    foreground_dim="#c5aab6",
    muted="#a58996",
    border="#7b5d6b",
    panel="#1f1118",
    selection="#331d28",
    success="#83c794",
    warning="#e6b566",
    error="#ff8076",
    info="#b5b3d9",
    gradient=("#b9a5f0", "#f27aa8", "#d3749d"),
)

_LICHEN = Theme(
    id="lichen",
    name="Lichen",
    description="Yellow-green moss with pale lake blue",
    primary="#b8d468",
    secondary="#92ab4a",
    accent="#7fc7d9",
    accent_soft="#5fa3b4",
    background="#0b0e06",
    foreground="#ebeedf",
    foreground_dim="#b7bea2",
    muted="#969d80",
    border="#6d7555",
    panel="#181d11",
    selection="#262e1a",
    success="#74cf8c",
    warning="#e8b454",
    error="#ee8872",
    info="#a3bfb4",
    gradient=("#7fc7d9", "#b8d468", "#92ab4a"),
)

_NOCTURNE = Theme(
    id="nocturne",
    name="Nocturne",
    description="Periwinkle and rose on midnight navy",
    primary="#9d9bff",
    secondary="#9c9ade",
    accent="#ff9ec4",
    accent_soft="#d67b9f",
    background="#07071a",
    foreground="#e6e6f7",
    foreground_dim="#b0b1d0",
    muted="#9a9bb9",
    border="#6c6e9c",
    panel="#0f1028",
    selection="#1e2044",
    success="#72cfa5",
    warning="#e7bb66",
    error="#f58491",
    info="#8fbcf0",
    gradient=("#ff9ec4", "#9d9bff", "#9c9ade"),
)

#: Registration order — this is the order the theme palette lists them in, so
#: the default stays first and the rest follow the brief's stated sequence.
_ORDERED: tuple[Theme, ...] = (
    _VELUNE,
    _AMBER,
    _EMERALD,
    _CRIMSON,
    _AZURE,
    _GRAPHITE,
    _ABYSS,
    _VERDIGRIS,
    _ORCHID,
    _SOLSTICE,
    _GLACIER,
    _EMBER,
    _MULBERRY,
    _LICHEN,
    _NOCTURNE,
)

THEMES: dict[str, Theme] = {theme.id: theme for theme in _ORDERED}


def list_themes() -> list[Theme]:
    """Every registered theme, in display order."""
    return list(_ORDERED)


def get(theme_id: str) -> Theme | None:
    """The theme registered under *theme_id*, or None if there isn't one."""
    return THEMES.get(str(theme_id).strip().lower())


def default_theme() -> Theme:
    """The fallback theme. Always present."""
    return THEMES[DEFAULT_THEME_ID]


def resolve(theme_id: str | None) -> tuple[Theme, bool]:
    """Resolve *theme_id* to a theme, reporting whether it was recognised.

    Returns ``(theme, ok)``. An unknown or empty id yields
    ``(default_theme(), False)`` so a corrupt or hand-edited config downgrades
    to the default instead of raising — the caller decides whether to report
    the miss, and deliberately never rewrites the config to "fix" it, since
    silently overwriting a value the user typed would destroy the evidence of
    their typo.
    """
    if not theme_id:
        return default_theme(), True
    found = get(theme_id)
    if found is None:
        return default_theme(), False
    return found, True
