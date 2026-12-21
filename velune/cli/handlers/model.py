"""Model management slash command handlers: /model /models /pull /delete."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from rich.table import Table

from velune.cli import design
from velune.models.identity import model_endpoint, model_key, same_model
from velune.providers.connections import disconnected
from velune.providers.registry import provider_for

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.core.types.model import ModelDescriptor

_log = logging.getLogger("velune.cli.handlers.model")

# Row styles for the model picker. Previously each of these was a hardcoded
# ANSI name (ansicyan/ansiyellow/ansimagenta/ansigray), which is why the picker
# never matched the monochrome theme the rest of the CLI uses — and one of them,
# "ansicenter", was not a real color at all and raised on parse.
_SEL_BG = f"bg:{design.LIGHT_BG} "


def _sel(style: str, selected: bool) -> str:
    """Apply the selected-row background to *style*."""
    return f"{_SEL_BG}{style}" if selected else style


def _provider_display_name(provider_id: str) -> str:
    """Canonical provider display name from the catalog — the single source of
    truth also used by ``/providers`` and ``/connect``, not an ad hoc mapping."""
    from velune.providers import catalog

    meta = catalog.get(provider_id)
    return meta.display_name if meta is not None else provider_id


def _print_no_models_guidance(repl: VeluneREPL, *, has_registered_models: bool) -> None:
    """Explain an empty model catalog as a setup step, not a failure.

    Having no models configured yet is the expected state on a fresh install —
    rendering it through ``render_error`` painted a red "Error: No models
    available" panel, which reads as something having gone wrong. The wording
    is shared with the ``/model`` palette (:func:`empty_state_guidance`) so the
    two surfaces cannot drift apart.
    """
    from rich.panel import Panel

    from velune.cli.model_palette import empty_state_guidance

    headline, detail, remedies = empty_state_guidance(has_registered_models)
    body = [f"[{design.MUTED}]{detail}[/{design.MUTED}]", ""]
    body.extend(
        f"  [{design.WHITE}]{label}[/{design.WHITE}]\n"
        f"    [{design.ACCENT_SOFT}]{command}[/{design.ACCENT_SOFT}]"
        for label, command in remedies
    )
    repl.console.print(
        Panel(
            "\n".join(body),
            title=f"[bold {design.ACCENT}]{headline}[/bold {design.ACCENT}]",
            title_align="left",
            border_style=design.FAINT,
            padding=(1, 2),
        )
    )


#: Former ``/model`` subcommands, now served by ``/connect``.
MOVED_TO_CONNECT = frozenset(
    {"discover", "connect", "locate", "locations", "register", "recheck", "relocate"}
)


async def sync_local_models(repl: VeluneREPL) -> bool:
    """Use the same reconciliation for typed commands and the live picker."""
    from velune.models.registry import ModelCapabilityRegistry

    try:
        registry = repl.container.get("runtime.model_registry")
        if not isinstance(registry, ModelCapabilityRegistry):
            return False
        changed = await registry.sync_ollama_store()
        active = getattr(repl, "active_model", None)
        if active and active.provider_id == "ollama" and active.metadata.get("root"):
            if registry.get(active.model_id, "ollama") is None:
                repl.active_model = None
                from velune.cli.model_prefs import clear_active_model, load_active_model

                pref = load_active_model()
                if pref and pref.provider_id == "ollama" and pref.model_id == active.model_id:
                    clear_active_model()
        return changed
    except Exception as exc:
        _log.debug("Cannot refresh Ollama stores: %s", exc)
        return False


async def cmd_model(repl: VeluneREPL, args: str) -> None:
    parts = args.strip().split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub == "list":
        return await cmd_models(repl, "")
    await sync_local_models(repl)
    if sub == "use":
        return await _model_use(repl, rest)
    if sub == "status":
        return await _model_status(repl)
    if sub == "remove":
        return await _model_remove(repl, rest)
    if sub in MOVED_TO_CONNECT:
        # Finding, locating and connecting models is /connect's job now. Say so
        # rather than treating the word as the start of a chat message.
        repl.console.print(
            f"[{design.WARN}]/model {sub} has moved.[/{design.WARN}] "
            f"[{design.MUTED}]→ /connect finds, locates and connects models "
            f"(Ollama, LM Studio, external drives). /model only switches.[/{design.MUTED}]"
        )
        return

    model_registry = repl._require("runtime.model_registry", "model registry")
    if model_registry is None:
        return
    provider_registry = repl._require("runtime.provider_registry", "provider registry")
    if provider_registry is None:
        return

    # An exact model id after `/model` still jumps straight to it (unchanged
    # fast path: `/model gpt-4o`). Anything else typed after `/model` is not a
    # command token — it's the start of the user's actual message (e.g.
    # `/model Explain how authentication works`). That text is not a target to
    # look up; it's carried through the palette and handed back to the prompt
    # box once a model is chosen (or unchanged, on Esc) so it never gets
    # silently swallowed or misreported as "model not found".
    leftover = args.strip()
    if leftover:
        model, several = _lookup(repl, model_registry, leftover)
        if several:
            return
        if model:
            # Route through activate_model like /model use does.
            # Setting repl.active_model directly skipped persistence, the recents
            # list, and the default-provider write, so `/model <name>` silently
            # behaved differently from every other way of switching models.
            await activate_model(repl, model)
            return
        leftover_text = leftover
    else:
        leftover_text = ""

    models = [m for m in model_registry.list_all() if not disconnected(m.provider_id)]
    if not models:
        _print_no_models_guidance(repl, has_registered_models=False)
        return

    selected = await _show_model_picker(repl, models)
    if selected:
        await activate_model(repl, selected)
    if leftover_text:
        repl._pending_prompt_text = leftover_text


RECOMMENDED_MODELS = [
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


async def _show_model_picker(
    repl: VeluneREPL, models: list[ModelDescriptor]
) -> ModelDescriptor | None:
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.layout import Layout
    from prompt_toolkit.layout.containers import Window
    from prompt_toolkit.layout.controls import FormattedTextControl

    from velune.cli.autocomplete import fuzzy_score
    from velune.cli.model_prefs import load_favorites, load_recents, toggle_favorite
    from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor

    selected_index = [0]
    filter_text = [""]
    result: list[ModelDescriptor | None] = [None]

    def match_score(query: str, m: ModelDescriptor) -> int:
        if not query:
            return 1
        s1 = fuzzy_score(query, m.model_id)
        s2 = fuzzy_score(query, m.display_name or "")
        s3 = fuzzy_score(query, m.provider_id)
        s4 = fuzzy_score(query, _provider_display_name(m.provider_id))
        return max(s1, s2, s3, s4)

    def check_reasoning(m: ModelDescriptor) -> bool:
        if m.capabilities and hasattr(m.capabilities, "reasoning"):
            if getattr(m.capabilities, "reasoning", CapabilityLevel.NONE) >= CapabilityLevel.BASIC:
                return True
        name = m.model_id.lower()
        return any(x in name for x in ("reasoner", "r1", "o1", "o3", "thinking"))

    def check_vision(m: ModelDescriptor) -> bool:
        if m.capabilities and hasattr(m.capabilities, "multimodal"):
            if getattr(m.capabilities, "multimodal", CapabilityLevel.NONE) >= CapabilityLevel.BASIC:
                return True
        name = m.model_id.lower()
        return any(x in name for x in ("vision", "vl", "multimodal", "gpt-4o", "claude", "gemini"))

    def _get_flat_items() -> list[dict]:
        # 1. Load favorites and recents
        favorites = load_favorites()
        recents = load_recents()

        # 2. Add recommended models if they aren't registered yet
        all_models = list(models)
        registered_ids = {m.model_id.lower() for m in all_models}
        for rec in RECOMMENDED_MODELS:
            if rec["provider_id"] == "ollama" or disconnected(rec["provider_id"]):
                continue
            if rec["model_id"].lower() not in registered_ids:
                caps_list = rec["capabilities"]
                if isinstance(caps_list, list):
                    caps = ModelCapabilityProfile(
                        coding=CapabilityLevel.ADVANCED
                        if "coding" in caps_list
                        else CapabilityLevel.NONE,
                        reasoning=CapabilityLevel.ADVANCED
                        if "reasoning" in caps_list
                        else CapabilityLevel.NONE,
                        planning=CapabilityLevel.ADVANCED
                        if "planning" in caps_list
                        else CapabilityLevel.NONE,
                        multimodal=CapabilityLevel.ADVANCED
                        if "vision" in caps_list
                        else CapabilityLevel.NONE,
                        tool_use=CapabilityLevel.ADVANCED
                        if "tool_use" in caps_list
                        else CapabilityLevel.NONE,
                    )
                else:
                    caps = ModelCapabilityProfile()
                desc = ModelDescriptor(
                    model_id=rec["model_id"],
                    provider_id=rec["provider_id"],
                    display_name=rec["display_name"],
                    context_length=rec["context_length"],
                    capabilities=caps,
                    is_local=rec["is_local"],
                    speed_tier=rec["speed_tier"],
                )
                all_models.append(desc)

        # 3. Filter using fuzzy search
        query = filter_text[0].strip().lower()
        if query:
            scored = []
            for m in all_models:
                score = match_score(query, m)
                if score > 0:
                    scored.append((score, m))
            filtered = [m for _, m in sorted(scored, key=lambda t: -t[0])]
        else:
            filtered = sorted(all_models, key=lambda m: (not m.is_local, m.model_id))

        # Group models into categories
        favs_group = []
        recents_group = []
        installed_group = []
        cloud_group = []
        rec_group = []

        connected_providers = set()
        provider_registry = repl.container.get("runtime.provider_registry")
        for m in all_models:
            if provider_registry.check_provider_available(m.provider_id):
                connected_providers.add(m.provider_id)

        for m in filtered:
            mid = m.model_id
            is_fav = mid in favorites
            is_rec = mid in recents

            # Determine if installed/connected
            is_installed = m.is_local or m.provider_id in connected_providers

            if is_fav:
                favs_group.append(m)
            if is_rec:
                recents_group.append(m)
            if is_installed:
                installed_group.append(m)
            if not m.is_local:
                cloud_group.append(m)

            is_recommended = any(
                rec["model_id"].lower() == mid.lower() for rec in RECOMMENDED_MODELS
            )
            if is_recommended:
                rec_group.append(m)

        categories = [
            ("Recent Models", recents_group),
            ("Favorites", favs_group),
            ("Installed Models", installed_group),
            ("Cloud Models", cloud_group),
            ("Recommended", rec_group),
        ]

        flat = []
        for cat_name, models_in_cat in categories:
            # Skip optional categories like "Recent Models" or "Favorites" if empty and no search
            if not models_in_cat and cat_name in ("Recent Models", "Favorites") and not query:
                continue
            flat.append(
                {
                    "type": "header",
                    "category": cat_name,
                    "model": None,
                    "text": FormattedText(
                        [(f"bold fg:{design.ACCENT_SOFT}", f"\n  — {cat_name} —\n")]
                    ),
                }
            )
            if not models_in_cat:
                placeholder_text = (
                    "     (no favorited models - press 'f' to favorite a highlighted model)\n"
                    if cat_name == "Favorites"
                    else "     (no matching models)\n"
                )
                flat.append(
                    {
                        "type": "placeholder",
                        "category": cat_name,
                        "model": None,
                        "text": FormattedText([(f"fg:{design.MUTED}", placeholder_text)]),
                    }
                )
            else:
                for m in models_in_cat:
                    flat.append({"type": "model", "category": cat_name, "model": m, "text": None})
        return flat

    def _render_list() -> FormattedText:
        flat_items = _get_flat_items()
        selectable_indexes = [i for i, item in enumerate(flat_items) if item["type"] == "model"]

        if selectable_indexes:
            selected_index[0] = min(selected_index[0], len(selectable_indexes) - 1)
            selected_index[0] = max(0, selected_index[0])
            highlighted_flat_index = selectable_indexes[selected_index[0]]
        else:
            highlighted_flat_index = -1

        lines: list[tuple[str, str]] = []
        lines.append(
            (
                "bold",
                "  Select a model  (type to filter · ↑↓ navigate · Enter select · [f] favorite · Esc cancel)\n",
            )
        )
        if filter_text[0]:
            lines.append((f"fg:{design.INFO}", f"  Filter: {filter_text[0]}\n"))

        # Table Column Headers — one accent for the primary column, the rest
        # neutral, matching the design system rather than a rainbow of ANSI hues.
        rule = (f"fg:{design.FAINT}", "  " + "—" * 115 + "\n")
        gap = (f"fg:{design.FAINT}", "  ")
        lines.append(rule)
        lines.append((f"bold fg:{design.ACCENT}", f"  {'Model ID / Name':<34}"))
        for header, width in (
            ("Provider", 12),
            ("Context", 8),
            ("Speed", 8),
            ("Reasoning", 14),
            ("Vision", 11),
            ("Status", 12),
        ):
            lines.append(gap)
            lines.append((f"bold fg:{design.SECONDARY}", f"{header:<{width}}"))
        lines.append(gap)
        lines.append((f"bold fg:{design.SECONDARY}", "Capabilities\n"))
        lines.append(rule)

        if not selectable_indexes:
            lines.append((f"fg:{design.WARN}", "\n  No models match your query.\n"))
            return FormattedText(lines)

        favorites = load_favorites()
        provider_registry = repl.container.get("runtime.provider_registry")
        connected_providers = set()
        for m in models:
            if provider_registry.check_provider_available(m.provider_id):
                connected_providers.add(m.provider_id)

        for i, item in enumerate(flat_items):
            if item["type"] != "model":
                lines.extend(item["text"])
                continue

            m = item["model"]
            is_sel = i == highlighted_flat_index
            is_cur = same_model(m, repl.active_model)

            # Determine if installed/connected
            is_installed = m.is_local or m.provider_id in connected_providers

            status = (
                "active"
                if is_cur
                else (
                    "installed" if is_installed else "downloadable" if m.is_local else "needs a key"
                )
            )

            # Row styles — design tokens throughout, with the selected row
            # carrying a surface background instead of an inverted ANSI block.
            prefix = "❯ " if is_sel else "  "
            row_bg = _SEL_BG if is_sel else ""

            status_color = {
                "active": design.OK,
                "installed": design.SECONDARY,
            }.get(status, design.MUTED)

            model_name_style = _sel(f"bold fg:{design.ACCENT}", is_sel)
            star_style = _sel(f"fg:{design.ACCENT}", is_sel)
            provider_style = _sel(f"fg:{design.MUTED}", is_sel)
            ctx_style = _sel(f"fg:{design.SECONDARY}", is_sel)
            speed_style = _sel(f"fg:{design.INFO}", is_sel)
            status_style = _sel(f"fg:{status_color}", is_sel)
            caps_style = _sel(f"fg:{design.MUTED}", is_sel)

            has_reasoning = check_reasoning(m)
            has_vision = check_vision(m)

            r_style = _sel(f"fg:{design.OK if has_reasoning else design.MUTED}", is_sel)
            v_style = _sel(f"fg:{design.OK if has_vision else design.MUTED}", is_sel)

            # 1. Star + Selection prefix + Name (34 chars total)
            is_fav = m.model_id in favorites
            star_char = "★ " if is_fav else "  "
            name_val = m.display_name or m.model_id
            name_padded = f"{name_val:<30}"[:30]

            lines.append((star_style, f"  {prefix}{star_char}"))
            lines.append((model_name_style, name_padded))

            # 2. Provider (12 chars) — canonical display name from the provider
            # catalog (the same source /providers and /connect use), not the
            # raw internal id ("google" -> "Gemini", "xai" -> "xAI").
            lines.append((row_bg, "  "))
            lines.append((provider_style, f"{_provider_display_name(m.provider_id):<12}"[:12]))

            # 3. Context (8 chars)
            if m.context_length >= 1_000_000:
                ctx_str = f"{m.context_length / 1_000_000:g}M"
            else:
                ctx_str = f"{m.context_length // 1000}k"
            lines.append((row_bg, "  "))
            lines.append((ctx_style, f"{ctx_str:<8}"[:8]))

            # 4. Speed (8 chars)
            lines.append((row_bg, "  "))
            lines.append((speed_style, f"{m.speed_tier:<8}"[:8]))

            # 5. Reasoning (14 chars)
            lines.append((row_bg, "  "))
            lines.append((r_style, f"Reasoning: {('Yes' if has_reasoning else 'No'):<3}"))

            # 6. Vision (11 chars)
            lines.append((row_bg, "  "))
            lines.append((v_style, f"Vision: {('Yes' if has_vision else 'No'):<3}"))

            # 7. Status (12 chars)
            lines.append((row_bg, "  "))
            lines.append((status_style, f"{status:<12}"[:12]))

            # 8. Capabilities
            caps_list = []
            if m.capabilities:
                if getattr(m.capabilities, "coding", CapabilityLevel.NONE) >= CapabilityLevel.BASIC:
                    caps_list.append("coding")
                if (
                    getattr(m.capabilities, "planning", CapabilityLevel.NONE)
                    >= CapabilityLevel.BASIC
                ):
                    caps_list.append("planning")
                if (
                    getattr(m.capabilities, "summarization", CapabilityLevel.NONE)
                    >= CapabilityLevel.BASIC
                ):
                    caps_list.append("summary")
                if (
                    getattr(m.capabilities, "tool_use", CapabilityLevel.NONE)
                    >= CapabilityLevel.BASIC
                ):
                    caps_list.append("tool_use")
            caps_str = ", ".join(caps_list) if caps_list else "general"
            lines.append((row_bg, "  "))
            lines.append((caps_style, caps_str))

            lines.append((row_bg, "\n"))

        return FormattedText(lines)

    kb = KeyBindings()

    @kb.add("up")
    def _up(event) -> None:
        flat_items = _get_flat_items()
        selectable_indexes = [i for i, item in enumerate(flat_items) if item["type"] == "model"]
        if selectable_indexes:
            selected_index[0] = (selected_index[0] - 1) % len(selectable_indexes)

    @kb.add("down")
    def _down(event) -> None:
        flat_items = _get_flat_items()
        selectable_indexes = [i for i, item in enumerate(flat_items) if item["type"] == "model"]
        if selectable_indexes:
            selected_index[0] = (selected_index[0] + 1) % len(selectable_indexes)

    # Mouse wheel — same convention as the main REPL transcript (fullscreen.py).
    @kb.add(Keys.ScrollUp, eager=True)
    def _scroll_up(event) -> None:
        _up(event)

    @kb.add(Keys.ScrollDown, eager=True)
    def _scroll_down(event) -> None:
        _down(event)

    @kb.add("enter")
    def _enter(event) -> None:
        flat_items = _get_flat_items()
        selectable_indexes = [i for i, item in enumerate(flat_items) if item["type"] == "model"]
        if selectable_indexes:
            flat_index = selectable_indexes[selected_index[0]]
            result[0] = flat_items[flat_index]["model"]
        event.app.exit()

    @kb.add("f")
    def _favorite(event) -> None:
        flat_items = _get_flat_items()
        selectable_indexes = [i for i, item in enumerate(flat_items) if item["type"] == "model"]
        if selectable_indexes:
            flat_index = selectable_indexes[selected_index[0]]
            model_to_fav = flat_items[flat_index]["model"]
            toggle_favorite(model_to_fav.model_id)

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(event) -> None:
        event.app.exit()

    @kb.add("backspace")
    def _backspace(event) -> None:
        filter_text[0] = filter_text[0][:-1]
        selected_index[0] = 0

    @kb.add("<any>")
    def _type(event) -> None:
        ch = event.data
        if ch and ch.isprintable():
            filter_text[0] += ch
            selected_index[0] = 0

    app = Application(
        layout=Layout(
            Window(
                content=FormattedTextControl(_render_list, focusable=True),
            )
        ),
        key_bindings=kb,
        full_screen=False,
        mouse_support=True,
    )

    from velune.cli.interactive import host

    async def follow_store() -> None:
        while True:
            await asyncio.sleep(1)
            if await sync_local_models(repl):
                registry = repl.container.get("runtime.model_registry")
                models[:] = [m for m in registry.list_all() if not disconnected(m.provider_id)]
                app.invalidate()

    watch = asyncio.create_task(follow_store())
    try:
        await host.run_over(app)
    finally:
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)
    return result[0]


async def cmd_models(repl: VeluneREPL, args: str) -> None:
    from velune.core.types.model import CapabilityLevel

    model_registry = repl._require("runtime.model_registry", "model registry")
    if model_registry is None:
        return
    await sync_local_models(repl)
    all_models = [m for m in model_registry.list_all() if not disconnected(m.provider_id)]

    from velune.cli import ui

    if not all_models:
        _print_no_models_guidance(repl, has_registered_models=False)
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Model", "Provider", "Type", "Speed", "Context", "Top Skill"):
        table.add_column(col, style=design.MUTED)

    skill_attrs = ["coding", "reasoning", "planning", "summarization"]
    for m in all_models:
        caps = m.capabilities
        top_skill = "general"
        if caps is not None:
            for attr in skill_attrs:
                level = getattr(caps, attr, CapabilityLevel.NONE)
                if isinstance(level, int) and level >= CapabilityLevel.ADVANCED:
                    top_skill = attr
                    break
        is_active = same_model(m, repl.active_model)
        name_col = f"[bold]{m.model_id}[/bold] [green](active)[/green]" if is_active else m.model_id
        table.add_row(
            name_col,
            model_endpoint(m) or m.provider_id,
            "local" if m.is_local else "cloud",
            m.speed_tier,
            f"{m.context_length // 1000}k",
            top_skill,
        )
    repl.console.print(ui.header("Available Models"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print()
    repl.console.print(
        "[dim]→ /model use <id> to activate a model  ·  /pull to download more from Ollama[/dim]"
    )


def _activation_blocker(model: ModelDescriptor) -> str | None:
    """Reason activation must be refused, or None if *model* may activate.

    Deliberately narrow and fast (no network calls): only refuses when the
    provider's credential is definitively unusable — missing entirely, or
    actively rejected by the provider (``KeyState.INVALID``). A stale or
    never-verified key is still allowed to activate — see keystore.py's
    ``KeyState`` docstring: stale means "due for a re-check", not "broken",
    and every provider call already goes through validation/retry/health
    machinery of its own. This just stops the one case that can never work:
    activating a cloud model with no usable credential at all, which
    previously always "succeeded" and only failed later, mid-turn.
    """
    from velune.providers import catalog

    meta = catalog.get(model.provider_id)
    if meta is None:
        from velune.models.registry import no_adapter_reason

        return no_adapter_reason(model)
    if not meta.requires_key:
        return None  # local/keyless provider — nothing to validate here

    from velune.providers.keystore import KeyState, verification_state

    state = verification_state(model.provider_id)
    if state is KeyState.MISSING:
        return (
            f"No credential configured for '{model.provider_id}'. "
            f"Run /connect {model.provider_id} first."
        )
    if state is KeyState.INVALID:
        return (
            f"'{model.provider_id}' rejected its stored credential. "
            f"Run /connect {model.provider_id} to replace it."
        )
    return None


async def _pick_server(repl: VeluneREPL, model: ModelDescriptor) -> ModelDescriptor | None:
    """*model*, or the engine's version of it when it is an Ollama mixture-of-experts model."""
    from rich.markup import escape

    from velune.cli.interactive import run_with_status
    from velune.providers import engine_manager
    from velune.providers.engine_select import engine_choice, moe_file

    config = getattr(getattr(repl, "runtime", None), "config", None)
    providers = getattr(config, "providers", None)
    if model.provider_id != "ollama" or not getattr(providers, "moe_engine", True):
        return model
    strict = engine_manager.strict_resources()
    try:
        path = await asyncio.to_thread(moe_file, model)
        if path is None:
            return model
        if disconnected("velune-engine"):
            if strict:
                repl.console.print(
                    "Engine disconnected. Use /connect velune-engine to restore protected routing."
                )
                return None
            return model
        # The first hardware assessment measures available memory at server startup.
        if engine_manager.is_installed():
            await _free_memory(repl, repl.active_model, "velune-engine")
        choice = await run_with_status(
            engine_choice(model, path),
            pending="Mixture-of-experts model: checking the Velune engine…",
            ok=lambda found: (
                "Velune engine selected"
                if found.model is not None
                else "Engine unavailable"
                if strict
                else "Ollama selected"
            ),
            fail="Engine check failed" if strict else "Engine check failed, using Ollama",
            is_ok=lambda _found: True,
        )
    except Exception as exc:  # choosing a server must never stop a model switch
        _log.debug("Engine choice failed for %s: %s", model.model_id, exc)
        if strict:
            repl.console.print("[yellow]Resource checks failed. Model switch cancelled.[/yellow]")
            return None
        repl.console.print(
            f"[dim]Using Ollama after an engine check error ({type(exc).__name__}).[/dim]"
        )
        return model
    if choice.model is None:
        if strict:
            repl.console.print(
                f"[yellow]Model switch cancelled. {escape(choice.reason)}. Strict limits prevent Ollama fallback.[/yellow]"
            )
            if getattr(repl.active_model, "provider_id", None) != "velune-engine":
                await asyncio.to_thread(engine_manager.stop)
            return None
        repl.console.print(
            f"[dim]Using Ollama for {escape(model.model_id)}: {escape(choice.reason)}.[/dim]"
        )
        return model
    registry = repl.container.get_optional("runtime.model_registry")
    if registry is not None:
        registry.register(choice.model)
    return choice.model


async def _free_memory(repl: VeluneREPL, previous: Any, provider_id: str) -> None:
    """Only one server holds a model: stop the engine, or unload Ollama's previous model."""
    from velune.providers import engine_manager

    try:
        if provider_id != "velune-engine":
            if engine_manager.is_running():
                await asyncio.to_thread(engine_manager.stop)
        elif previous is not None and previous.provider_id == "ollama":
            provider = repl.container.get("runtime.provider_registry").get("ollama")
            await getattr(provider, "_inner", provider).unload(previous.model_id)
    except Exception as exc:
        _log.debug("Could not free the previous model's memory: %s", exc)


async def activate_model(repl: VeluneREPL, model: ModelDescriptor) -> None:
    """Set *model* as active and persist it as the default for next launch.

    Refuses — rather than silently "succeeding" and failing later, mid-turn —
    when the provider has no usable credential at all. See
    :func:`_activation_blocker` for exactly what is and isn't checked.
    """
    if disconnected(model.provider_id):
        repl.console.print(
            f"Provider disconnected. Use /connect {model.provider_id}.", markup=False
        )
        return
    blocker = _activation_blocker(model)
    if blocker is not None:
        from velune.cli import design

        repl.console.print(
            f"[{design.DANGER}]Cannot activate {model.model_id}:[/{design.DANGER}] {blocker}"
        )
        return

    requested_provider = model.provider_id
    selected = await _pick_server(repl, model)
    if selected is None:
        return
    model = selected

    registry = None
    try:
        registry = repl.container.get("runtime.model_registry")
    except Exception:
        registry = None

    if model.is_local and registry is not None and hasattr(registry, "recheck"):
        from velune.models.registry import is_available

        if not is_available(model):
            # Re-test before refusing: the drive may be back, the daemon restarted.
            model = await registry.recheck(model, force=True)
            if not is_available(model):
                from velune.cli.handlers.model_local import print_unavailable

                print_unavailable(
                    repl,
                    model,
                    headline=f"Cannot switch to {model.model_id} right now — it is unavailable.",
                )
                if repl.active_model is not None:
                    repl.console.print(f"[dim]Still using {repl.active_model.model_id}.[/dim]")
                return

    previous, repl.active_model = repl.active_model, model
    if requested_provider == model.provider_id:
        await _free_memory(repl, previous, model.provider_id)
    if model.is_local and registry is not None and hasattr(registry, "remember_local"):
        # Remember the endpoint/path/metadata so this model survives the drive
        # or server being unavailable at a later start (see local_models.py).
        registry.remember_local(model)

    # Resize the context meter here rather than waiting for the next render.
    # It was only re-synced during _refresh_status_state, so between the switch
    # and the next frame the tracker still reported the previous model's window
    # — switching 200k Claude to a 16k local model showed headroom that did not
    # exist, while ContextBudget was already using the real value.
    tracker = getattr(repl, "_context_tracker", None)
    if tracker is not None:
        tracker.max_tokens = model.context_length

    from velune.cli.model_prefs import add_recent, save_active_model

    endpoint = model_endpoint(model)
    save_active_model(model.provider_id, model.model_id, endpoint=endpoint or None)
    add_recent(model.model_id)
    _persist_default_provider(repl, model.provider_id)
    repl.console.print(
        f"[green]Active model:[/green] [cyan]{model.model_id}[/cyan] "
        f"[dim]{model.provider_id} · ctx {model.context_length:,} · "
        f"{endpoint or ('local' if model.is_local else 'cloud')}[/dim]"
    )


def _persist_default_provider(repl: VeluneREPL, provider_id: str) -> None:
    """Write providers.default_provider into velune.toml.

    Routes through :mod:`velune.providers.default_provider` — the single
    writer of this key, also used by ``velune provider add``/``velune
    provider default`` (``cli/commands/providers.py``). The two used to write
    the same TOML key independently, from different triggers, neither aware
    the other existed.
    """
    from pathlib import Path

    from velune.providers.default_provider import set_default_provider

    try:
        workspace = Path(repl.container.get("runtime.workspace"))
        config_path = repl.container.get("runtime.config_path")
        config_path = Path(config_path) if config_path else (workspace / "velune.toml")
        set_default_provider(provider_id, config_path=config_path)
    except Exception as exc:
        _log.debug("Could not persist default provider: %s", exc)


def restore_active_model(repl: VeluneREPL) -> None:
    """Restore the persisted default model from the registry, if available."""
    if repl.active_model is not None:
        return
    from velune.cli.model_prefs import load_active_model

    pref = load_active_model()
    if pref is None or disconnected(pref.provider_id):
        return
    try:
        registry = repl.container.get("runtime.model_registry")
        # Only the model that was chosen. The same id elsewhere is another model: falling back to
        # it could quietly move a local conversation to a cloud provider.
        model = registry.get(pref.model_id, pref.provider_id, pref.endpoint)
    except Exception:
        model = None
    if model is not None:
        # Restored even when it is currently unavailable (drive unplugged,
        # daemon stopped): the user's choice is kept, and the first prompt
        # rechecks it and explains what is wrong instead of silently switching.
        repl.active_model = model


def _lookup(repl: VeluneREPL, registry: Any, name: str) -> tuple[ModelDescriptor | None, bool]:
    """``(model, False)`` for a typed name, or ``(None, True)`` after listing what it could be."""
    from velune.models.registry import select_model

    found = select_model(registry, name)
    if found.ambiguous:
        repl.console.print(
            f"[{design.WARN}]Several models are called {name}.[/{design.WARN}] "
            "Choose one by its full name:"
        )
        for ref in found.refs:
            repl.console.print(f"  /model use {ref}", markup=False)
    return found.model, found.ambiguous


async def _model_use(repl: VeluneREPL, name: str) -> None:
    if not name:
        repl.console.print("[yellow]Usage: /model use <model-id>[/yellow]")
        return
    registry = repl._require("runtime.model_registry", "model registry")
    if registry is None:
        return
    model, several = _lookup(repl, registry, name)
    if several:
        return
    if model is None:
        # Not catalogued yet (fresh launch, server just started): look once more.
        try:
            await registry.refresh()
            await sync_local_models(repl)
        except Exception as exc:
            _log.debug("discovery during /model use failed: %s", exc)
        model, several = _lookup(repl, registry, name)
        if several:
            return
    if model is None:
        from velune.cli.rendering.error_panel import render_error
        from velune.core.errors.catalog import ModelNotFoundError

        repl.console.print(render_error(ModelNotFoundError(f"'{name}'")))
        repl.console.print("[dim]→ Run [bold]/connect[/bold] to find or add models.[/dim]")
        return
    await activate_model(repl, model)


async def _model_status(repl: VeluneREPL) -> None:
    from rich.panel import Panel

    if repl.active_model is None:
        restore_active_model(repl)
    if repl.active_model is None:
        repl.console.print(
            "[yellow]No active model.[/yellow] "
            "[dim]Use [bold]/connect[/bold] for a cloud key or [bold]/connect ollama[/bold] "
            "for local models, then [bold]/model[/bold].[/dim]"
        )
        return
    m = repl.active_model
    reachable = "[dim]unknown[/dim]"
    extra_lines: list[str] = []
    try:
        registry = repl.container.get("runtime.model_registry")
    except Exception:
        registry = None
    if m.is_local and registry is not None and hasattr(registry, "recheck"):
        from velune.models.registry import is_available

        m = await registry.recheck(m)
        repl.active_model = m
        reachable = "[green]available[/green]" if is_available(m) else "[red]unavailable[/red]"
        record = registry.registration(*model_key(m))
        if record is not None:
            if record.endpoint:
                extra_lines.append(f"endpoint   {record.endpoint}")
            if record.source_path:
                extra_lines.append(f"storage    {record.source_path}")
            extra_lines.append(f"verified   {record.last_verified or 'never'}")
    else:
        try:
            provider_registry = repl.container.get("runtime.provider_registry")
            provider = provider_for(provider_registry, m)
            if provider is not None and hasattr(provider, "health_check"):
                ok = await provider.health_check()
                reachable = "[green]reachable[/green]" if ok else "[red]unreachable[/red]"
        except Exception as exc:
            _log.debug("health check for %s failed: %s", m.provider_id, exc)
        try:
            from velune.providers.keystore import key_source

            extra_lines.append(f"key        {key_source(m.provider_id).describe()}")
        except Exception as exc:
            _log.debug("key source for %s unavailable: %s", m.provider_id, exc)
    body = (
        f"[bold cyan]{m.model_id}[/bold cyan]\n"
        f"provider   {m.provider_id}\n"
        f"location   {'local' if m.is_local else 'cloud'}\n"
        f"context    {m.context_length:,} tokens\n"
        f"status     {reachable}"
    )
    if extra_lines:
        body += "\n" + "\n".join(extra_lines)
    repl.console.print(Panel(body, title="Active Model", border_style="dim"))
    from velune.cli.handlers.model_local import availability_lines

    for line in availability_lines(m):
        repl.console.print(line)


async def _model_remove(repl: VeluneREPL, name: str) -> None:
    if not name:
        repl.console.print("[yellow]Usage: /model remove <model-id>[/yellow]")
        return
    registry = repl._require("runtime.model_registry", "model registry")
    if registry is None:
        return
    model, several = _lookup(repl, registry, name)
    if several:
        return
    removed = model is not None and registry.remove(
        model.model_id, model.provider_id, model_endpoint(model) or None
    )
    from velune.cli.model_prefs import clear_active_model, load_active_model

    pref = load_active_model()
    if pref and (same_model(pref, model) if model else pref.model_id == name):
        clear_active_model()
        if repl.active_model and same_model(repl.active_model, pref):
            repl.active_model = None
    if removed:
        repl.console.print(
            f"[green]Removed [cyan]{name}[/cyan] from the registry.[/green] "
            "[dim](Model files were not touched.)[/dim]"
        )
    else:
        repl.console.print(
            f"[yellow]'{name}' was not in the registry.[/yellow] "
            "[dim](Use [bold]/delete[/bold] to remove an installed Ollama model.)[/dim]"
        )


async def cmd_pull(repl: VeluneREPL, args: str) -> None:
    from velune.providers.ollama_manager import OllamaManager

    manager = OllamaManager()

    if not await manager.is_running():
        repl.console.print(
            "[red]Ollama is not running.[/red]\n[dim]Start it with: ollama serve[/dim]"
        )
        return

    if args.strip():
        success = await manager.pull_model(args.strip(), repl.console)
        if success:
            await _refresh_model_registry(repl)
    else:
        from velune.cli.interactive import BACK, CANCEL, run_standalone
        from velune.cli.interactive.widgets.model_pull import ModelPullWidget

        local_models = await manager.list_local_models()
        hardware = repl.container.get("runtime.hardware")
        ram_gb = float(hardware.total_ram_gb) if hardware else 16.0
        chosen = await run_standalone(
            ModelPullWidget(local_models=local_models, hardware_ram_gb=ram_gb)
        )
        if chosen not in (BACK, CANCEL):
            if chosen in local_models:
                repl.console.print(f"[yellow]{chosen} is already installed.[/yellow]")
                return
            success = await manager.pull_model(chosen, repl.console)
            if success:
                await _refresh_model_registry(repl)


async def cmd_delete(repl: VeluneREPL, args: str) -> None:
    if not args.strip():
        repl.console.print("[yellow]Usage: /delete <model-id>[/yellow]")
        return
    from velune.cli.handlers.confirm import confirm_destructive
    from velune.providers.ollama_manager import OllamaManager

    model_id = args.strip()
    if not await confirm_destructive(
        repl, f"Delete {model_id} from Ollama? This cannot be undone."
    ):
        return
    manager = OllamaManager()
    if await manager.delete_model(model_id):
        repl.console.print(f"[green]Deleted: {model_id}[/green]")
        await _refresh_model_registry(repl)
    else:
        repl.console.print(f"[red]Failed to delete {model_id}[/red]")


async def _refresh_model_registry(repl: VeluneREPL) -> None:
    model_registry = repl.container.get("runtime.model_registry")
    if not model_registry:
        return
    try:
        await model_registry.refresh()
        count = len(model_registry.list_all())
        repl.console.print(f"[dim]Model registry refreshed: {count} models available.[/dim]")
    except Exception:
        pass
