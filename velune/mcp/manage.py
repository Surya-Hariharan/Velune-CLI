"""Shared command implementation for the terminal and interactive chat."""

from __future__ import annotations

import asyncio

from velune.mcp.catalog import (
    CATALOG,
    PLAYWRIGHT,
    SetupError,
    config_for,
    directory,
    forget,
    install_browser,
    persist,
)
from velune.mcp.registry import MCPServerRegistry, ServerEntry


def catalog_rows(registry, query=""):
    for name, preset in CATALOG.items():
        if query.casefold() not in f"{name} {preset.description}".casefold():
            continue
        entry = registry._entries.get(name)
        status = "available"
        if entry:
            status = (
                "custom"
                if not entry.managed
                else ("disabled" if registry._opt_out_path(name).is_file() else entry.state.value)
            )
        yield f"{name:18} {status:13} {preset.auth:8} {preset.description}"


async def setup(registry, name, confirm, prompt, notify):
    preset = CATALOG[name]
    target = preset.url or f"install and run {PLAYWRIGHT} using npm and Node.js"
    if not await confirm(f"Enable {name} in this workspace and reconnect on startup? {target}"):
        raise SetupError("Cancelled.")
    token = ""
    login = None
    if preset.auth == "local":
        notify("Installing the local browser server…")
        await install_browser()
    elif preset.auth == "token":
        token = (
            await prompt("GitHub personal access token (read-only access recommended)") or ""
        ).strip()
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise SetupError("A valid token is required.")
    elif preset.auth == "oauth":
        from velune.mcp.login import Storage

        login = Storage(registry.workspace, name, True)
        notify("Complete sign-in in your browser. Velune will wait up to three minutes.")

    # Discover tools in a separate session before overwriting a working login.
    notify(f"Connecting to {name} and checking available tools…")
    trial = MCPServerRegistry(registry.workspace, registry._allowed_hosts)
    entry = trial._entries[name] = ServerEntry(config_for(name), managed=True)
    try:
        if not await trial.connect(name, login=login, token=token) or not entry.tools:
            raise SetupError(entry.error or "No tools returned. Check service access.")
        notify(f"Found {len(entry.tools)} tools. Saving {name} for this workspace…")
        folder = directory(registry.workspace)
        folder.mkdir(parents=True, exist_ok=True)
        if token:
            persist(registry.workspace, name, {"token": token})
        if login:
            if not login.values.get("tokens"):
                raise SetupError("OAuth did not return credentials. Check provider access.")
            persist(registry.workspace, name, login.values)
            login.interactive = False
        (folder / name).touch()
        await registry.disconnect(name)
        registry._entries[name] = trial._entries.pop(name)
        registry.set_auto_connect(name, True)
        registry._rebuild_tool_index()
    finally:
        await trial.disconnect_all()


async def manage(registry, action, name, *, confirm, prompt, notify):
    if action in ("search", "catalog"):
        return list(catalog_rows(registry, name)) or ["No matching MCP servers."]
    if action == "list":
        return [f"{r['name']}  {r['state']}  {r['tools']} tools" for r in registry.status()] or [
            "No configured servers. Try mcp search."
        ]
    if action == "doctor" and not name:
        rows = []
        for server in list(registry._entries):
            if registry._opt_out_path(server).is_file():
                rows.append(f"{server}: disabled")
                continue
            try:
                rows.extend(
                    await manage(
                        registry, "test", server, confirm=confirm, prompt=prompt, notify=notify
                    )
                )
            except SetupError as exc:
                rows.append(f"{server}: {exc}")
        return rows or ["No servers configured. Try mcp search."]
    if action == "restrict":
        import os
        import tempfile

        name, _, names = name.partition(" ")
        entry = registry._entries.get(name)
        if not entry or not entry.managed or not names:
            raise SetupError("Use mcp restrict <preset> <tool1,tool2> or all.")
        if registry._opt_out_path(name).is_file():
            raise SetupError(f"Enable {name} before changing tool access.")
        if not entry.is_connected and not await registry.connect(name):
            raise SetupError(entry.error or "Connection failed.")
        available = registry._filter_tools(
            entry, await asyncio.wait_for(entry.connection.list_tools(), 15), apply_limits=False
        )
        requested = set(names.split(",")) if names != "all" else set()
        if requested - {t.name for t in available}:
            raise SetupError("Unknown tool. Use exact names separated by commas.")
        if not await confirm(f"Allow {names} on {name} in this workspace?"):
            raise SetupError("Cancelled.")
        path = directory(registry.workspace) / name
        with tempfile.NamedTemporaryFile(
            dir=path.parent, mode="w", encoding="utf8", delete=False
        ) as f:
            f.write("\n".join(sorted(requested)))
        os.replace(f.name, path)
        entry.tools = registry._filter_tools(entry, available)
        registry._rebuild_tool_index()
        return [f"{name} now exposes {len(entry.tools)} tools."]
    entry = registry._entries.get(name)
    if action in ("add", "login"):
        if name not in CATALOG:
            raise SetupError("Choose a preset with mcp search. Use .mcp.json for custom servers.")
        if entry and not entry.managed:
            raise SetupError(
                "This name is already used by a custom server. Choose a different name in its configuration."
            )
        if action == "add" and entry:
            raise SetupError("Already configured. Use mcp enable, login or test.")
        if action == "login" and CATALOG[name].auth not in ("token", "oauth"):
            raise SetupError("This preset does not require login.")
        await setup(registry, name, confirm, prompt, notify)
        entry = registry._entries[name]
    elif not entry:
        raise SetupError("Unknown server. Use mcp list or mcp search.")
    elif action == "remove":
        if not entry.managed:
            raise SetupError("Remove this custom server from its configuration file.")
        if not await confirm(f"Remove {name} and its saved Velune login for this workspace?"):
            raise SetupError("Cancelled.")
        await registry.disconnect(name)
        forget(registry.workspace, name)
        registry.set_auto_connect(name, True)
        registry._entries.pop(name)
        return [f"Removed {name}."]
    elif action == "disable":
        registry.set_auto_connect(name, False)
        await registry.disconnect(name)
        return [f"Disabled {name}."]
    elif action in ("test", "doctor", "tools", "enable"):
        if registry._opt_out_path(name).is_file() and action != "enable":
            raise SetupError(f"Disabled. Use mcp enable {name} first.")
        if entry.is_connected and action in ("test", "doctor"):
            if not await registry.refresh_tools(name):
                await registry.disconnect(name)
        if not entry.is_connected and not await registry.connect(name):
            raise SetupError(entry.error or "Connection failed.")
        if action == "enable":
            registry.set_auto_connect(name, True)
    else:
        raise SetupError("Unknown action.")
    return [f"{name} connected ({len(entry.tools)} tools)", *(f"  {t.name}" for t in entry.tools)]
