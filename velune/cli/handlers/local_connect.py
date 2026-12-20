"""The local-model branch of ``/connect``.

``/connect`` is the single place to find, locate and connect models. Cloud
providers take a key; local ones (Ollama, LM Studio, llama.cpp, any
OpenAI-compatible server) need no key, so connecting one means *finding its
models*: scan what is already there, browse to a folder or drive (an external
SSD, say), or type a path.

The heavy lifting — inspecting a path, registering an Ollama store in place,
importing a GGUF, offering to serve a store on another drive, re-checking and
relocating — lives in :mod:`velune.cli.handlers.model_local`; this module is the
menu that reaches it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from velune.cli import design
from velune.models.identity import model_endpoint, model_ref

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.local_connect")

_PATH_HINT = "A folder, a .gguf file, or an Ollama model store (e.g. E:\\Ollama\\models)"


async def connect_local(repl: VeluneREPL, provider_id: str, arg: str = "") -> None:
    """Connect a keyless local provider. *arg* is an optional path (Ollama only)."""
    if provider_id == "ollama":
        await _connect_ollama(repl, arg.strip())
    elif provider_id == "velune-engine":
        from velune.cli.handlers.engine_connect import connect_engine

        await connect_engine(repl)
    else:
        await _connect_server(repl, provider_id)


def _models_of(repl: VeluneREPL, provider_id: str) -> list:
    try:
        registry = repl.container.get("runtime.model_registry")
    except Exception:
        return []
    return [m for m in registry.list_all() if m.provider_id == provider_id]


async def _refresh(repl: VeluneREPL, provider_id: str, label: str) -> None:
    from velune.cli.interactive import run_with_status

    registry = repl._require("runtime.model_registry", "model registry")
    if registry is None:
        return
    await run_with_status(
        registry.refresh_provider(provider_id),
        pending=f"Looking for {label} models…",
        ok=lambda _r: f"Checked {label}",
        fail=lambda _r: f"Could not check {label}",
        is_ok=lambda _r: True,
    )


async def _connect_ollama(repl: VeluneREPL, arg: str) -> None:
    from velune.cli.handlers import model_local
    from velune.cli.interactive import BACK, CANCEL, Option, single_select

    if arg:
        # `/connect ollama E:\Ollama\models` — straight to inspect-and-register.
        await model_local.cmd_model_register(repl, arg)
        return

    while True:
        await _refresh(repl, "ollama", "Ollama")
        found = _models_of(repl, "ollama")
        from velune.models.registry import is_available

        ready = [m for m in found if is_available(m)]
        down = [m for m in found if not is_available(m)]

        options: list[Option] = []
        if found:
            options.append(
                Option(
                    "use",
                    "Use a model found on this machine",
                    f"{len(found)} found, {len(ready)} ready",
                )
            )
        options.append(
            Option("browse", "Browse for a folder or drive", "An external SSD, USB drive or folder")
        )
        options.append(Option("path", "Type a path", "A folder, .gguf file or model store"))
        options.append(Option("locations", "Saved locations", "See or remove searched folders"))
        if down:
            options.append(
                Option("recheck", "Re-check unavailable models", f"{len(down)} not responding")
            )
            options.append(
                Option("relocate", "Point a model at a new location", "A drive got a new letter")
            )

        choice = await single_select(
            "Connect Ollama",
            options,
            subtitle="Find models on this machine or on a drive",
            palette=True,
            frame_title="Connect Ollama",
        )
        if choice in (BACK, CANCEL):
            return
        if choice == "use":
            await _use_found(repl, found)
            return
        if choice == "browse":
            if await _browse_and_register(repl):
                return
        elif choice == "path":
            if await _type_path_and_register(repl):
                return
        elif choice == "locations":
            await _manage_locations(repl)
        elif choice == "recheck":
            for m in down[:8]:
                await model_local.cmd_model_recheck(repl, model_ref(m))
        elif choice == "relocate":
            await _relocate(repl, down)


async def _use_found(repl: VeluneREPL, found: list) -> None:
    from velune.cli.handlers import model_local
    from velune.cli.handlers.model import activate_model
    from velune.cli.interactive import BACK, CANCEL, Option, single_select
    from velune.models.registry import is_available, unavailable_reason

    options = [
        Option(
            m.model_id,
            m.model_id,
            "ready" if is_available(m) else (unavailable_reason(m) or "unavailable"),
        )
        for m in found
    ]
    picked = await single_select(
        "Use a model",
        options,
        filterable=True,
        palette=True,
        frame_title="Connect Ollama",
    )
    if picked in (BACK, CANCEL):
        return
    model = next((m for m in found if m.model_id == picked), None)
    if model is None:
        return
    if is_available(model):
        await activate_model(repl, model)
    else:
        model_local.print_unavailable(repl, model, headline=f"{model.model_id} is not available.")


async def _browse_and_register(repl: VeluneREPL) -> bool:
    """Browse to a folder and register it. True when something was chosen."""
    from velune.cli.handlers import model_local
    from velune.cli.interactive import BACK, CANCEL, browse_directory
    from velune.providers.ollama_store import OllamaModelStore

    repl.console.print(
        f"[{design.FAINT}]Pick your drive (an external SSD shows with its name), then the "
        f"folder with your models — an Ollama store has manifests/ and blobs/.[/{design.FAINT}]"
    )
    try:
        chosen = await browse_directory(
            title="Pick a drive or folder", validate=OllamaModelStore.is_valid_root
        )
    except Exception as exc:
        repl.console.print(f"[{design.DANGER}]Could not open the browser:[/{design.DANGER}] {exc}")
        return False
    if chosen in (BACK, CANCEL):
        return False
    await model_local.cmd_model_register(repl, str(chosen))
    return True


async def _type_path_and_register(repl: VeluneREPL) -> bool:
    from velune.cli.handlers import model_local
    from velune.cli.interactive import BACK, CANCEL, text_input

    entered = await text_input(
        "Path to your models",
        hint=_PATH_HINT,
        validate=lambda raw: None if raw.strip() else "Enter a path, or press Esc to go back.",
        palette=True,
        frame_title="Connect Ollama",
    )
    if entered in (BACK, CANCEL):
        return False
    await model_local.cmd_model_register(repl, str(entered))
    return True


async def _manage_locations(repl: VeluneREPL) -> None:
    """Show every folder Velune searches; let the user remove a registered one."""
    from velune.cli.interactive import BACK, CANCEL, Option, confirm, single_select
    from velune.providers.ollama_locations import OllamaLocationRegistry

    registry = OllamaLocationRegistry()
    roots = registry.resolve_roots()
    if not roots:
        repl.console.print(f"[{design.FAINT}]No model locations yet.[/{design.FAINT}]")
        return
    options: list[Option] = []
    for rr in roots:
        if rr.disconnected:
            status = "drive not connected"
        elif not rr.exists:
            status = "not present"
        elif rr.is_valid:
            status = "connected"
        else:
            status = "not an Ollama store"
        options.append(Option(str(rr.path), str(rr.path), f"{rr.source} · {status}"))
    picked = await single_select(
        "Model locations",
        options,
        subtitle="Choose a saved folder to remove it (model files are never touched)",
        palette=True,
        frame_title="Connect Ollama",
    )
    if picked in (BACK, CANCEL):
        return
    root = next((r for r in roots if str(r.path) == picked), None)
    if root is None or root.source != "registered":
        repl.console.print(
            f"[{design.FAINT}]That folder comes from Ollama's defaults or OLLAMA_MODELS, "
            f"not from Velune, so it cannot be removed here.[/{design.FAINT}]"
        )
        return
    if await confirm(f"Stop searching {picked}?", default=False) is True:
        registry.remove(picked)
        repl.console.print(f"[{design.OK}]Removed {picked}.[/{design.OK}]")


async def _connect_server(repl: VeluneREPL, provider_id: str) -> None:
    """LM Studio, llama.cpp, OpenAI-compatible: no key, so list what answers."""
    from velune.cli.handlers.model import activate_model
    from velune.cli.interactive import BACK, CANCEL, Option, single_select
    from velune.models.registry import is_available
    from velune.providers import catalog

    meta = catalog.get(provider_id)
    label = meta.display_name if meta else provider_id
    await _refresh(repl, provider_id, label)
    found = _models_of(repl, provider_id)
    if not found:
        repl.console.print(
            f"[{design.WARN}]No {label} models found.[/{design.WARN}] "
            f"[{design.FAINT}]Start its server, load a model, then run /connect {provider_id} "
            f"again.[/{design.FAINT}]"
        )
        return
    repl.console.print(f"[{design.OK}]{label}: {len(found)} model(s) found.[/{design.OK}]")
    # The value is the full name: two servers can offer the same model id.
    servers = {model_endpoint(m) for m in found}
    picked = await single_select(
        f"{label} models",
        [
            Option(
                model_ref(m),
                m.model_id,
                ("ready" if is_available(m) else "unavailable")
                + (f" · {model_endpoint(m)}" if len(servers) > 1 else ""),
            )
            for m in found
        ],
        filterable=True,
        palette=True,
        frame_title=f"Connect {label}",
    )
    if picked in (BACK, CANCEL):
        return
    model = next((m for m in found if model_ref(m) == picked), None)
    if model is not None and is_available(model):
        await activate_model(repl, model)


async def _relocate(repl: VeluneREPL, down: list) -> None:
    """Re-point an unavailable model at where its files live now."""
    from velune.cli.handlers import model_local
    from velune.cli.interactive import BACK, CANCEL, Option, single_select, text_input
    from velune.models.registry import unavailable_reason

    picked = await single_select(
        "Which model moved?",
        [Option(m.model_id, m.model_id, unavailable_reason(m) or "") for m in down],
        filterable=True,
        palette=True,
        frame_title="Connect Ollama",
    )
    if picked in (BACK, CANCEL):
        return
    model = next((m for m in down if m.model_id == picked), None)
    if model is None:
        return
    entered = await text_input(
        f"New location of {model.model_id}",
        hint=_PATH_HINT,
        validate=lambda raw: None if raw.strip() else "Enter a path, or press Esc to go back.",
        palette=True,
        frame_title="Connect Ollama",
    )
    if entered in (BACK, CANCEL):
        return
    await model_local.cmd_model_relocate(repl, f"{model.provider_id}/{model.model_id} {entered}")
