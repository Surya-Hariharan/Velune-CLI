"""Provider slash commands for connecting and disconnecting services.

``/providers`` (and its ``/provider`` / ``/prov`` aliases) used to live here
too, wrapping the same palette in a management menu. It was removed because it
duplicated this entry point: two commands both meant "connect a provider" and
neither was canonical. Its management-only operations (discover / refresh /
test / remove / status) were preserved, not deleted — they are served by the
``velune provider ...`` CLI in ``cli/commands/providers.py``, which already
implemented each of them against the same provider subsystem.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.providers")


def _palette(repl: VeluneREPL):
    from velune.cli.provider_ui import ProviderPalette

    return ProviderPalette(console=repl.console, container=repl.container, repl=repl)


async def cmd_login(repl: VeluneREPL, args: str) -> None:
    """Connect a provider: pick one, paste the key, watch it verify.

    The shortest path to "I want to paste a key" — it lands directly on the
    provider picker rather than a management menu. ``/connect anthropic`` skips
    the picker entirely.

    ``/connect``'s grammar is a single optional provider-id argument. Anything
    beyond a recognized id — or the whole string, if the first token isn't a
    provider id at all — is not part of the command; it's carried through as
    the user's leftover message and handed back to the prompt once the
    connect flow finishes (mirroring ``/model``'s mixed-input handling), the
    same way an unmatched free-text token must never be silently dropped or
    misread as an unknown-provider error.
    """
    from velune.providers import catalog

    stripped = args.strip()
    if not stripped:
        await _palette(repl).run()
        return

    parts = stripped.split(None, 1)
    candidate = parts[0].lower()
    leftover = parts[1].strip() if len(parts) > 1 else ""

    meta = catalog.get(candidate)
    if meta is not None and not meta.requires_key:
        # Local provider: whatever follows is a path (`/connect ollama E:\models`),
        # not a message for the prompt.
        await _palette(repl).run(candidate, arg=leftover)
        return
    if meta is not None:
        await _palette(repl).run(candidate)
    else:
        leftover = stripped
        await _palette(repl).run()

    if leftover:
        repl._pending_prompt_text = leftover


async def cmd_disconnect(repl: VeluneREPL, args: str) -> None:
    """Disable one provider, or delegate to the service's own disconnect command."""
    from velune.cli.model_prefs import clear_active_model, load_active_model
    from velune.providers import catalog
    from velune.providers.connections import set_connected

    parts = args.strip().split(None, 1)
    target = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) == 2 else ""
    if target in {"mcp", "resource"} and rest:
        handler = repl._cmd_mcp if target == "mcp" else repl._cmd_resource
        await handler(f"disconnect {rest}")
        return
    name = rest.lower() if target == "cloud" else target
    meta = catalog.get(name)
    if not meta or (target == "cloud" and not meta.requires_key) or (rest and target != "cloud"):
        repl.console.print(
            "Use /disconnect ollama, /disconnect cloud <provider>, "
            "/disconnect <provider>, /disconnect mcp <name> or /disconnect resource <id>."
        )
        return
    pid = meta.id
    registry = repl.container.get("runtime.provider_registry")
    try:
        set_connected(pid, False)
    except OSError as exc:
        repl.console.print(f"Could not save disconnect preference: {exc}", markup=False)
        return
    if getattr(repl.active_model, "provider_id", None) == pid:
        repl.active_model = None
    pref = load_active_model()
    if pref and pref.provider_id == pid:
        clear_active_model()
    await registry.disconnect(pid)
    if pid == "ollama":
        from velune.providers.ollama_manager import stop_started_server

        await asyncio.to_thread(stop_started_server)
    elif pid == "velune-engine":
        from velune.providers.engine_manager import stop

        await asyncio.to_thread(stop)
    repl.console.print(
        f"Disconnected {meta.display_name}. Reconnect with /connect {pid}.", markup=False
    )
