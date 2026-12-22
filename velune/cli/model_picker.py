"""The full-table model picker behind ``/model``: filter, favourite and select a model."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, NamedTuple

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Layout
from prompt_toolkit.layout.containers import Window
from prompt_toolkit.layout.controls import FormattedTextControl

from velune.cli import design, model_prefs
from velune.cli.autocomplete import fuzzy_score
from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor
from velune.models.identity import same_model
from velune.providers import catalog
from velune.providers.connections import disconnected

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

Fragments = list[tuple[str, str]]

RECOMMENDED_MODELS: list[dict[str, Any]] = [
    {
        "model_id": "claude-3-5-sonnet-20241022",
        "provider_id": "anthropic",
        "display_name": "Claude 3.5 Sonnet",
        "context_length": 200000,
        "is_local": False,
        "speed_tier": "medium",
        "capabilities": ["coding", "reasoning", "planning", "vision", "tool_use"],
    },
    {
        "model_id": "gpt-4o",
        "provider_id": "openai",
        "display_name": "GPT-4o",
        "context_length": 128000,
        "is_local": False,
        "speed_tier": "fast",
        "capabilities": ["coding", "reasoning", "planning", "vision", "tool_use"],
    },
    {
        "model_id": "gemini-2.5-pro",
        # "google", not "gemini" — the registry, catalog, keystore, and
        # validators all key on "google". Selecting this entry with the wrong id
        # produced a ProviderNotFoundError at inference time.
        "provider_id": "google",
        "display_name": "Gemini 2.5 Pro",
        "context_length": 1048576,
        "is_local": False,
        "speed_tier": "medium",
        "capabilities": ["coding", "reasoning", "planning", "vision", "tool_use"],
    },
    {
        "model_id": "qwen2.5-coder:7b",
        "provider_id": "ollama",
        "display_name": "Qwen 2.5 Coder 7B",
        "context_length": 32000,
        "is_local": True,
        "speed_tier": "fast",
        "capabilities": ["coding", "reasoning", "tool_use"],
    },
    {
        "model_id": "llama3.1:8b",
        "provider_id": "ollama",
        "display_name": "Llama 3.1 8B",
        "context_length": 128000,
        "is_local": True,
        "speed_tier": "fast",
        "capabilities": ["coding", "tool_use"],
    },
    {
        "model_id": "deepseek-r1:7b",
        "provider_id": "ollama",
        "display_name": "DeepSeek R1 7B",
        "context_length": 16384,
        "is_local": True,
        "speed_tier": "fast",
        "capabilities": ["coding", "reasoning"],
    },
]

_RECOMMENDED_IDS = {rec["model_id"].lower() for rec in RECOMMENDED_MODELS}

#: Table columns after the model name: header and width.
_COLUMNS = (
    ("Provider", 12),
    ("Context", 8),
    ("Speed", 8),
    ("Reasoning", 14),
    ("Vision", 11),
    ("Status", 12),
)

_REASONING_NAMES = ("reasoner", "r1", "o1", "o3", "thinking")
_VISION_NAMES = ("vision", "vl", "multimodal", "gpt-4o", "claude", "gemini")
_LISTED_CAPABILITIES = (
    ("coding", "coding"),
    ("planning", "planning"),
    ("summarization", "summary"),
    ("tool_use", "tool_use"),
)


class _Row(NamedTuple):
    """One entry of the list: a selectable model, or fixed text (header or placeholder)."""

    model: ModelDescriptor | None
    text: Fragments


def _recommended(rec: dict[str, Any]) -> ModelDescriptor:
    def level(capability: str) -> CapabilityLevel:
        listed = capability in rec["capabilities"]
        return CapabilityLevel.ADVANCED if listed else CapabilityLevel.NONE

    return ModelDescriptor(
        model_id=rec["model_id"],
        provider_id=rec["provider_id"],
        display_name=rec["display_name"],
        context_length=rec["context_length"],
        capabilities=ModelCapabilityProfile(
            coding=level("coding"),
            reasoning=level("reasoning"),
            planning=level("planning"),
            multimodal=level("vision"),
            tool_use=level("tool_use"),
        ),
        is_local=rec["is_local"],
        speed_tier=rec["speed_tier"],
    )


def _match_score(query: str, m: ModelDescriptor) -> int:
    names = (m.model_id, m.display_name or "", m.provider_id, catalog.display_name(m.provider_id))
    return max(fuzzy_score(query, name) for name in names)


def _has(m: ModelDescriptor, capability: str) -> bool:
    level = getattr(m.capabilities, capability, CapabilityLevel.NONE)
    return level >= CapabilityLevel.BASIC


def _named_like(m: ModelDescriptor, markers: tuple[str, ...]) -> bool:
    name = m.model_id.lower()
    return any(marker in name for marker in markers)


def _context_label(tokens: int) -> str:
    return f"{tokens / 1_000_000:g}M" if tokens >= 1_000_000 else f"{tokens // 1000}k"


def _header() -> Fragments:
    # One accent for the primary column, the rest neutral.
    rule = (f"fg:{design.FAINT}", "  " + "—" * 115 + "\n")
    gap = (f"fg:{design.FAINT}", "  ")
    title = f"bold fg:{design.SECONDARY}"
    lines: Fragments = [rule, (f"bold fg:{design.ACCENT}", f"  {'Model ID / Name':<34}")]
    for header, width in _COLUMNS:
        lines += [gap, (title, f"{header:<{width}}")]
    return [*lines, gap, (title, "Capabilities\n"), rule]


class ModelPicker:
    def __init__(self, repl: VeluneREPL, models: list[ModelDescriptor]) -> None:
        self._repl = repl
        self._models = models
        self._selected = 0
        self._filter = ""
        self._result: ModelDescriptor | None = None

    # ── What is listed ───────────────────────────────────────────────────────

    def _connected_providers(self, models: list[ModelDescriptor]) -> set[str]:
        registry = self._repl.container.get("runtime.provider_registry")
        return {m.provider_id for m in models if registry.check_provider_available(m.provider_id)}

    def _with_recommended(self) -> list[ModelDescriptor]:
        """The registered models plus recommended cloud models that are not registered."""
        registered = {m.model_id.lower() for m in self._models}
        return self._models + [
            _recommended(rec)
            for rec in RECOMMENDED_MODELS
            if rec["provider_id"] != "ollama"
            and not disconnected(rec["provider_id"])
            and rec["model_id"].lower() not in registered
        ]

    def _rows(self) -> list[_Row]:
        """Every row in order. A model appears once in each group it belongs to."""
        favorites = model_prefs.load_favorites()
        recents = model_prefs.load_recents()
        query = self._filter.strip().lower()
        everything = self._with_recommended()
        connected = self._connected_providers(everything)
        if query:
            scored = [(_match_score(query, m), m) for m in everything]
            shown = [m for score, m in sorted(scored, key=lambda t: -t[0]) if score > 0]
        else:
            shown = sorted(everything, key=lambda m: (not m.is_local, m.model_id))

        groups = (
            ("Recent Models", [m for m in shown if m.model_id in recents]),
            ("Favorites", [m for m in shown if m.model_id in favorites]),
            ("Installed Models", [m for m in shown if m.is_local or m.provider_id in connected]),
            ("Cloud Models", [m for m in shown if not m.is_local]),
            ("Recommended", [m for m in shown if m.model_id.lower() in _RECOMMENDED_IDS]),
        )
        rows: list[_Row] = []
        for name, members in groups:
            if not members and name in ("Recent Models", "Favorites") and not query:
                continue
            rows.append(_Row(None, [(f"bold fg:{design.ACCENT_SOFT}", f"\n  — {name} —\n")]))
            rows += [_Row(m, []) for m in members]
            if not members:
                reason = (
                    "no favorited models - press 'f' to favorite a highlighted model"
                    if name == "Favorites"
                    else "no matching models"
                )
                rows.append(_Row(None, [(f"fg:{design.MUTED}", f"     ({reason})\n")]))
        return rows

    def _selectable(self) -> list[ModelDescriptor]:
        return [row.model for row in self._rows() if row.model is not None]

    # ── Drawing ──────────────────────────────────────────────────────────────

    def _render(self) -> FormattedText:
        rows = self._rows()
        count = sum(row.model is not None for row in rows)
        self._selected = max(0, min(self._selected, count - 1)) if count else self._selected
        lines: Fragments = [
            (
                "bold",
                "  Select a model  (type to filter · ↑↓ navigate · Enter select · [f] favorite · Esc cancel)\n",
            )
        ]
        if self._filter:
            lines.append((f"fg:{design.INFO}", f"  Filter: {self._filter}\n"))
        lines += _header()
        if not count:
            lines.append((f"fg:{design.WARN}", "\n  No models match your query.\n"))
            return FormattedText(lines)

        favorites = model_prefs.load_favorites()
        connected = self._connected_providers(self._models)
        position = 0
        for model, text in rows:
            if model is None:
                lines += text
                continue
            lines += self._model_line(
                model,
                selected=position == self._selected,
                favorite=model.model_id in favorites,
                connected=model.provider_id in connected,
            )
            position += 1
        return FormattedText(lines)

    def _model_line(
        self, m: ModelDescriptor, *, selected: bool, favorite: bool, connected: bool
    ) -> Fragments:
        background = f"bg:{design.LIGHT_BG} " if selected else ""

        def fg(colour: str) -> str:
            return f"{background}fg:{colour}"

        def flag(label: str, on: bool) -> tuple[str, str]:
            return fg(design.OK if on else design.MUTED), f"{label}: {'Yes' if on else 'No':<3}"

        if same_model(m, self._repl.active_model):
            status, status_colour = "active", design.OK
        elif m.is_local or connected:
            status, status_colour = "installed", design.SECONDARY
        else:
            status, status_colour = "needs a key", design.MUTED

        capabilities = [label for name, label in _LISTED_CAPABILITIES if _has(m, name)]
        columns = [
            (fg(design.MUTED), f"{catalog.display_name(m.provider_id):<12}"[:12]),
            (fg(design.SECONDARY), f"{_context_label(m.context_length):<8}"[:8]),
            (fg(design.INFO), f"{m.speed_tier:<8}"[:8]),
            flag("Reasoning", _has(m, "reasoning") or _named_like(m, _REASONING_NAMES)),
            flag("Vision", _has(m, "multimodal") or _named_like(m, _VISION_NAMES)),
            (fg(status_colour), f"{status:<12}"[:12]),
            (fg(design.MUTED), ", ".join(capabilities) or "general"),
        ]
        line: Fragments = [
            (fg(design.ACCENT), f"  {'❯ ' if selected else '  '}{'★ ' if favorite else '  '}"),
            (f"{background}bold fg:{design.ACCENT}", f"{m.display_name or m.model_id:<30}"[:30]),
        ]
        for column in columns:
            line += [(background, "  "), column]
        return [*line, (background, "\n")]

    # ── Keys ─────────────────────────────────────────────────────────────────

    def _move(self, step: int) -> None:
        count = len(self._selectable())
        if count:
            self._selected = (self._selected + step) % count

    def _set_filter(self, text: str) -> None:
        self._filter = text
        self._selected = 0

    def _bindings(self) -> KeyBindings:
        kb = KeyBindings()

        # Mouse wheel — same convention as the main REPL transcript (fullscreen.py).
        @kb.add("up")
        @kb.add(Keys.ScrollUp, eager=True)
        def _up(event) -> None:
            self._move(-1)

        @kb.add("down")
        @kb.add(Keys.ScrollDown, eager=True)
        def _down(event) -> None:
            self._move(1)

        @kb.add("enter")
        def _enter(event) -> None:
            models = self._selectable()
            if models:
                self._result = models[self._selected]
            event.app.exit()

        @kb.add("f")
        def _favorite(event) -> None:
            models = self._selectable()
            if models:
                model_prefs.toggle_favorite(models[self._selected].model_id)

        @kb.add("escape", eager=True)
        @kb.add("c-c")
        def _cancel(event) -> None:
            event.app.exit()

        @kb.add("backspace")
        def _backspace(event) -> None:
            self._set_filter(self._filter[:-1])

        @kb.add("<any>")
        def _type(event) -> None:
            if event.data and event.data.isprintable():
                self._set_filter(self._filter + event.data)

        return kb

    # ── Running ──────────────────────────────────────────────────────────────

    async def _follow_store(self, app: Application) -> None:
        """Pick up models installed or removed while the picker is open."""
        from velune.cli.handlers.model import sync_local_models

        while True:
            await asyncio.sleep(1)
            if await sync_local_models(self._repl):
                registry = self._repl.container.get("runtime.model_registry")
                self._models = [m for m in registry.list_all() if not disconnected(m.provider_id)]
                app.invalidate()

    async def run(self) -> ModelDescriptor | None:
        """Show the picker. Returns the chosen model, or None when it was cancelled."""
        from velune.cli.interactive import host

        app: Application = Application(
            layout=Layout(Window(content=FormattedTextControl(self._render, focusable=True))),
            key_bindings=self._bindings(),
            full_screen=False,
            mouse_support=True,
        )
        watch = asyncio.create_task(self._follow_store(app))
        try:
            await host.run_over(app)
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        return self._result
