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
    from velune.providers.connections import disconnected, set_connected

    if disconnected(provider_id):
        set_connected(provider_id, True)
        repl.console.print(f"Reconnected {provider_id}.", markup=False)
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

    from velune.cli.handlers.model import activate_model
    from velune.models.registry import is_available, unavailable_reason

    await _refresh(repl, "ollama", "Ollama")
    found = _models_of(repl, "ollama")
    options = [
        Option(
            f"model:{i}",
            m.model_id,
            "ready" if is_available(m) else unavailable_reason(m) or "unavailable",
        )
        for i, m in enumerate(found)
    ]
    options.extend(
        [
            Option("browse", "Browse for a folder or drive", "Register a store or GGUF"),
            Option("path", "Type a path", "A folder, .gguf file or model store"),
            Option("locations", "Saved locations", "Manage searched folders"),
        ]
    )
    choice = await single_select(
        "Connect Ollama",
        options,
        filterable=True,
        palette=True,
        frame_title="Connect Ollama",
        subtitle="Choose a model or add a location",
    )
    if choice in (BACK, CANCEL):
        return
    if choice == "browse":
        await _browse_and_register(repl)
    elif choice == "path":
        await _type_path_and_register(repl)
    elif choice == "locations":
        await _manage_locations(repl)
    elif isinstance(choice, str) and choice.startswith("model:"):
        model = found[int(choice.split(":")[1])]
        await activate_model(repl, model)


async def _browse_and_register(repl: VeluneREPL) -> bool:
    """Browse to a folder and register it. True when something was chosen."""
    from velune.cli.handlers import model_local
    from velune.cli.interactive import BACK, CANCEL, browse_directory
    from velune.providers.ollama_store import OllamaModelStore

    repl.console.print(
        f"[{design.MUTED}]Pick your drive (an external SSD shows with its name), then the "
        f"folder with your models — an Ollama store has manifests/ and blobs/.[/{design.MUTED}]"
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
        repl.console.print(f"[{design.MUTED}]No model locations yet.[/{design.MUTED}]")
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
            f"[{design.MUTED}]That folder comes from Ollama's defaults or OLLAMA_MODELS, "
            f"not from Velune, so it cannot be removed here.[/{design.MUTED}]"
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
            f"[{design.MUTED}]Start its server, load a model, then run /connect {provider_id} "
            f"again.[/{design.MUTED}]"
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
