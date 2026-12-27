"""Resource connector slash command handlers: ``/resource``.

Surfaces the :class:`velune.resources.manager.ResourceManager` in the REPL:
discovery, connection lifecycle, status, and capability inspection for Docker,
local PostgreSQL/MySQL, Supabase and Postman. Non-read actions triggered through the
manager are gated by the same interactive approver the tool loop uses.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from rich.markup import escape
from rich.table import Table

from velune.cli import design
from velune.resources.base import ResourcePermission, ResourceState, canonical_resource_id

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL
    from velune.resources.manager import LocalTool

_log = logging.getLogger("velune.cli.handlers.resources")

_STATE_STYLE = {
    ResourceState.CONNECTED: "green",
    ResourceState.CONNECTING: "yellow",
    ResourceState.DISCONNECTED: "dim",
    ResourceState.UNAVAILABLE: "dim",
    ResourceState.ERROR: "red",
}


async def cmd_resource(repl: VeluneREPL, args: str) -> None:
    """Inspect and manage external resource connectors."""
    parts = args.strip().split(maxsplit=1)
    sub = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("disconnect", "info"):
        rest = canonical_resource_id(rest.lower())

    if sub in ("", "list", "status"):
        _show_status(repl)
    elif sub == "discover":
        await _discover(repl)
    elif sub in ("configure", "set", "config"):
        await _configure(repl, rest)
    elif sub == "connect":
        await _connect(repl, rest)
    elif sub == "disconnect":
        await _disconnect(repl, rest)
    elif sub == "info":
        _info(repl, rest)
    else:
        repl.console.print(
            "[yellow]Unknown sub-command. Try: /resource list | discover | "
            "configure <id> | connect <id> | disconnect <id> | status | info <id>[/yellow]"
        )
        return
    if sub in ("configure", "set", "config", "connect", "disconnect"):
        _update_local_tools(repl)


def _update_local_tools(repl: VeluneREPL) -> None:
    """Keep the tools listed on the welcome screen true after one is opened or closed."""
    tools = []
    for tool in repl._local_tools:
        status = repl._resource_manager.status(tool.resource_id)
        if status is not None and status.connected:
            tool = replace(tool, state="connected")
        elif tool.state == "connected":
            tool = replace(tool, state="not_connected")
        tools.append(tool)
    repl._local_tools = tools


def _show_status(repl: VeluneREPL) -> None:
    from velune.cli import ui

    rows = repl._resource_manager.all_status()
    if not rows:
        repl.console.print(ui.notification("No resource connectors registered.", kind="info"))
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Resource", "State", "Detail", "Info"):
        table.add_column(col, style=design.MUTED)
    for st in rows:
        style = _STATE_STYLE.get(st.state, "dim")
        err = f" ({st.error[:40]})" if st.error else ""
        info_bits = ", ".join(f"{k}={v}" for k, v in st.info.items() if k != "url")
        table.add_row(
            st.display_name,
            f"[{style}]{st.state.value}{err}[/{style}]",
            st.detail or "—",
            info_bits or "—",
        )

    repl.console.print(ui.header("Resources"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print(
        "\n[dim]Sub-commands: /resource discover | configure <id> | connect <id> | "
        "disconnect <id> | info <id>[/dim]"
    )


async def _discover(repl: VeluneREPL) -> None:
    from velune.cli import ui

    repl.console.print("[dim]Scanning environment for resources…[/dim]")
    hints = await repl._resource_manager.discover()
    if not hints:
        repl.console.print(
            ui.notification(
                "No resources detected. Install Docker or configure a database to get started.",
                kind="info",
            )
        )
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Resource", "Detected", "Source"):
        table.add_column(col, style=design.MUTED)
    for hint in hints:
        table.add_row(hint.display_name, hint.detail or "—", hint.source or "—")

    repl.console.print(ui.header("Discovered Resources"))
    repl.console.print(ui.rule())
    repl.console.print(table)

    ids = sorted({h.resource_id for h in hints})
    commands = [f"[cyan]/resource connect {rid}[/cyan]" for rid in ids if rid != "http"]
    if not commands:
        return
    repl.console.print("\n[dim]Get started:[/dim] " + " ".join(commands))


async def connect_local_tools(repl: VeluneREPL, *, trusted: bool) -> None:
    """Connect what can be connected at startup, then say once what was found."""
    from velune.cli.onboarding.logic import local_tools_changed

    manager = repl._resource_manager
    repl._local_tools = []
    await manager.auto_connect(trusted=trusted)
    tools = await manager.local_tools()
    if manager is not repl._resource_manager:  # the project was switched meanwhile
        return
    repl._local_tools = tools
    ui = repl._fullscreen_ui
    changed = local_tools_changed([f"{t.resource_id}:{t.state}" for t in tools])
    if ui is not None and ui.showing_home:
        ui.invalidate()  # the welcome screen lists them; writing a line would replace it
    elif changed:
        repl._local_tools_notice = local_tools_notice(tools)
        # Never draw over a running answer or a plain input line: the prompt loop shows it then.
        if ui is not None and not repl._interrupts.has_foreground:
            show_local_tools_notice(repl)


def show_local_tools_notice(repl: VeluneREPL) -> None:
    lines, repl._local_tools_notice = repl._local_tools_notice, []
    for line in lines:
        repl.console.print(line)


def local_tools_notice(tools: list[LocalTool]) -> list[str]:
    """Rich markup lines for the tools found on this computer."""

    lines = []
    connected = [
        t.name + (f" ({t.detail})" if t.detail and t.resource_id in _SQL_DEFAULT_PORT else "")
        for t in tools
        if t.state == "connected"
    ]
    if connected:
        lines.append(f"[green]Connected:[/green] {escape(', '.join(connected))}")
    for tool in tools:
        command = f"[bold]/resource connect {tool.resource_id}[/bold]"
        if tool.state == "needs_setup":
            secret = "an API key" if tool.resource_id == "postman" else "its password"
            details = f" ({escape(tool.detail)})" if tool.detail else ""
            lines.append(
                f"[yellow]Found {tool.name}{details}.[/yellow] Enter {secret} once: {command}"
            )
        elif tool.state == "not_connected":
            reason = escape(tool.detail.rstrip("."))
            lines.append(f"[yellow]{tool.name}: {reason}.[/yellow] Try again: {command}")
    return lines


_SQL_DEFAULT_PORT = {"postgres": 5432, "mysql": 3306}
_CONFIGURABLE = ("postgres", "mysql", "supabase", "postman")


async def _configure(repl: VeluneREPL, resource_id: str) -> None:
    """Interactively collect and store credentials for a connector.

    Docker needs nothing — ``/resource connect docker`` works with no prior
    setup. The others have no other way to become reachable: they refuse to connect
    until a config exists in the encrypted keystore. Connects once it is saved.
    """
    resource_id, _, argument = resource_id.strip().partition(" ")
    resource_id = canonical_resource_id(resource_id.lower())
    if not resource_id:
        repl.console.print(
            "[yellow]Usage: /resource configure "
            "<postgres|mysql|mariadb|supabase|postman|http <reference>>[/yellow]"
        )
        return
    if resource_id == "http":
        await _configure_http(repl, argument.strip())
        return
    if resource_id == "docker":
        repl.console.print(
            "[dim]Docker needs no configuration — run "
            "[cyan]/resource connect docker[/cyan] directly.[/dim]"
        )
        return
    if resource_id not in _CONFIGURABLE:
        repl.console.print(
            f"[yellow]'{resource_id}' is not configurable. Try: {', '.join(_CONFIGURABLE)}.[/yellow]"
        )
        return
    if resource_id == "postman":
        await _configure_postman(repl)
        return

    from velune.resources.connections import CONNECTION_NAME

    # An optional word names the connection: /resource configure postgres staging
    # Options (never prompts, so the interactive questions stay exactly the same):
    #   --env <label>   --read-only   --allow-remote [--tls require|verify-ca|verify-full]
    parsed = _parse_configure_options(argument)
    if isinstance(parsed, str):
        repl.console.print(f"[yellow]{parsed}[/yellow]")
        return
    name, options = parsed
    connection = name or resource_id
    if not CONNECTION_NAME.match(connection):
        repl.console.print(
            "[yellow]A connection name is lowercase letters, digits, '.', '_' or '-' "
            "(for example: staging).[/yellow]"
        )
        return

    suggested: dict[str, object] = {}
    try:
        for hint in await repl._resource_manager.discover():
            if hint.resource_id == resource_id and hint.suggested:
                suggested = hint.suggested
                break
    except Exception as exc:
        _log.debug("Pre-fill discovery for '%s' failed: %s", resource_id, exc)

    label = "MySQL / MariaDB" if resource_id == "mysql" else resource_id
    repl.console.print(f"[dim]Configuring {label} — values are encrypted at rest.[/dim]")
    if resource_id == "mysql":
        repl.console.print(
            "[dim]MySQL and MariaDB share saved profiles. Use a distinct name for each server. "
            "For a hosted database, use --allow-remote and enter its DNS hostname.[/dim]"
        )
    from velune.cli.interactive import ask

    # (key, label, secret, optional, default)
    if resource_id == "supabase":
        repl.console.print(
            "[dim]Use your Supabase project URL and publishable key from Project Settings "
            "→ API Keys. Leave the privileged key blank for normal reads.[/dim]"
        )
        fields = [
            ("url", "Project URL", False, False, str(suggested.get("url", ""))),
            ("anon_key", "Publishable key or legacy anon key", True, False, ""),
            (
                "service_role_key",
                "Secret or legacy service-role key (optional, bypasses RLS)",
                True,
                True,
                "",
            ),
        ]
    else:
        default_port = _SQL_DEFAULT_PORT[resource_id]
        fields = [
            ("host", "Host", False, False, str(suggested.get("host", "localhost"))),
            ("port", "Port", False, False, str(suggested.get("port", default_port))),
            ("database", "Database", False, True, str(suggested.get("database", ""))),
            ("username", "Username", False, True, str(suggested.get("username", ""))),
            ("password", "Password", True, True, ""),
        ]

    config: dict[str, object] = {}
    for key, label, secret, optional, default in fields:
        value = await ask(label, password=secret, default=default, optional=optional)
        if value is None:
            repl.console.print("[yellow]Cancelled.[/yellow]")
            return
        if value or key != "service_role_key":
            config[key] = value.strip() if resource_id == "supabase" else value
    if resource_id != "supabase":
        port = str(config["port"]).strip()
        if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1 <= int(port) <= 65535):
            repl.console.print("[red]Enter a port from 1 to 65535. Nothing was saved.[/red]")
            return
        config["port"] = int(port)

    _apply_connection_options(repl, resource_id, config, options)

    from velune.resources.secrets import save_resource_secret

    check = await repl._resource_manager.validate_credentials(resource_id, connection, config)
    if not check.ok:
        repl.console.print(
            f"[red]Not saved. {escape(check.error or 'Connection failed')}[/red] "
            f"{escape(getattr(check, 'hint', '') or '')} "
            f"Check the address and credentials, then retry /resource configure {resource_id}{' ' + name if name else ''}."
        )
        return
    save_resource_secret(resource_id, connection, config)
    named = "" if connection == resource_id else f" {connection}"
    repl.console.print(
        f"[green]Saved {label}{named} configuration.[/green] "
        f"[dim]Operations name it with connection={connection}[/dim]"
    )
    # A session opened with the earlier settings must not stay in use.
    await repl._resource_manager.disconnect(resource_id)
    await _open(repl, resource_id, connection)


async def _configure_postman(repl: VeluneREPL) -> None:
    """Save the user's Postman API key and check it."""
    from velune.cli.interactive import ask
    from velune.resources.secrets import save_resource_secret

    repl.console.print(
        "[dim]Velune reads your collections with a Postman API key. Create one at "
        "https://go.postman.co/settings/me/api-keys — it is encrypted at rest.[/dim]"
    )
    key = await ask("Postman API key", password=True)
    if not key or not key.strip():
        repl.console.print("[yellow]Cancelled.[/yellow]")
        return
    config = {"api_key": key.strip()}
    check = await repl._resource_manager.validate_credentials("postman", "postman", config)
    if not check.ok:
        repl.console.print(
            f"[red]Not saved. {escape(check.error or 'Verification failed')}[/red] "
            "Retry /resource configure postman."
        )
        return
    save_resource_secret("postman", "postman", config)
    repl.console.print("[green]Postman key verified and saved.[/green]")


_TLS_MODES = ("require", "verify-ca", "verify-full")


def _parse_configure_options(argument: str) -> tuple[str, dict[str, object]] | str:
    """Split ``[name] [--env x] [--read-only] [--allow-remote] [--tls mode]``.

    Returns ``(connection_name_or_empty, options)`` or an error message.
    """
    words = argument.split()
    name = ""
    options: dict[str, object] = {}
    i = 0
    while i < len(words):
        word = words[i]
        if word == "--read-only":
            options["read_only"] = True
        elif word == "--allow-remote":
            options["allow_remote"] = True
        elif word in ("--env", "--tls"):
            if i + 1 >= len(words) or words[i + 1].startswith("--"):
                return f"{word} needs a value."
            options[word[2:]] = words[i + 1]
            i += 1
        elif word.startswith("--"):
            return (
                f"Unknown option {word}. Options: --env <label>, --read-only, "
                "--allow-remote [--tls require|verify-ca|verify-full]."
            )
        elif not name:
            name = word
        else:
            return "Only one connection name is allowed."
        i += 1
    if "tls" in options and options["tls"] not in _TLS_MODES:
        return "--tls must be one of: " + ", ".join(_TLS_MODES) + "."
    return name, options


def _apply_connection_options(
    repl: VeluneREPL, resource_id: str, config: dict, options: dict[str, object]
) -> None:
    """Record the environment label, read-only flag and remote opt-in in the *encrypted*
    record, next to the endpoint they govern, so a repository can never loosen them."""
    if options.get("env"):
        config["environment"] = str(options["env"]).strip().lower()[:30]
    if resource_id == "supabase":
        return
    if options.get("read_only"):
        config["read_only"] = True
    from velune.resources.sql_base import SQLConnector

    host = str(config.get("host") or "localhost")
    if SQLConnector.is_local_host(host):
        return
    if options.get("allow_remote"):
        config["allow_remote"] = True
        config["sslmode"] = str(options.get("tls") or "verify-full")
    else:
        repl.console.print(
            f"[yellow]'{host}' is not a local host, so connecting to it will be refused. Velune "
            "sends a stored password to a remote server only when you allow it and require TLS: "
            f"re-run with [bold]/resource configure {resource_id} <name> --allow-remote "
            "--tls verify-full[/bold].[/yellow]"
        )


_HTTP_FIELDS: dict[str, tuple[tuple[str, str, bool], ...]] = {
    "bearer": (("token", "Token", True),),
    "basic": (("username", "Username", False), ("password", "Password", True)),
    "api_key_header": (("name", "Header name", False), ("value", "API key", True)),
    "api_key_query": (("name", "Query parameter name", False), ("value", "API key", True)),
    "oauth2_client_credentials": (
        ("token_url", "Token URL", False),
        ("client_id", "Client id", False),
        ("client_secret", "Client secret", True),
        ("scope", "Scope (optional)", False),
    ),
    "secret": (("value", "Secret value", True),),
}


async def _configure_http(repl: VeluneREPL, reference: str) -> None:
    """Store an HTTP credential (encrypted) under a reference name.

    The reference is what configuration, collections and requests name; the secret
    itself goes only into the encrypted keystore. A credential is bound to one
    origin and is never sent anywhere else.
    """
    from velune.cli.interactive import BACK, CANCEL, Option, ask, single_select
    from velune.resources.http.auth import CredentialError, save_credential, valid_reference

    if not valid_reference(reference):
        repl.console.print(
            "[yellow]Usage: /resource configure http <reference>  "
            "(lowercase letters, digits, '.', '_' or '-', e.g. aidly-dev-token)[/yellow]"
        )
        return

    repl.console.print(
        f"[dim]Credential '{reference}' — values are encrypted at rest and bound to one origin.[/dim]"
    )
    chosen = await single_select(
        "Credential type", [Option(id=k, label=k) for k in _HTTP_FIELDS], palette=True
    )
    if chosen in (BACK, CANCEL) or not isinstance(chosen, str):
        repl.console.print("[yellow]Cancelled.[/yellow]")
        return
    kind = chosen
    document: dict[str, object] = {"type": kind}
    questions = list(_HTTP_FIELDS[kind])
    if kind != "secret":
        questions.insert(
            0, ("origin", "Origin it is valid for (e.g. https://api.example.com)", False)
        )
    for key, label, secret in questions:
        default = "X-API-Key" if key == "name" and kind == "api_key_header" else ""
        value = await ask(label, password=secret, default=default, optional=key != "origin")
        if value is None:
            repl.console.print("[yellow]Cancelled.[/yellow]")
            return
        if value:
            document[key] = value
    try:
        save_credential(reference, document)  # type: ignore[arg-type]
    except CredentialError as exc:
        repl.console.print(f"[red]Not saved: {exc}[/red]")
        return
    repl.console.print(
        f"[green]Saved credential '{reference}'.[/green] "
        f'[dim]Use it as auth = "{reference}" in an environment or request.[/dim]'
    )


async def _connect(repl: VeluneREPL, resource_id: str) -> None:
    from velune.resources.connections import CONNECTION_NAME

    resource_id, _, name = resource_id.strip().partition(" ")
    resource_id = canonical_resource_id(resource_id.lower())
    name = name.strip()
    if name and (
        resource_id not in (*_SQL_DEFAULT_PORT, "supabase") or not CONNECTION_NAME.fullmatch(name)
    ):
        repl.console.print("[yellow]Usage: /resource connect <database> [name][/yellow]")
        return
    if not resource_id:
        repl.console.print("[yellow]Usage: /resource connect <id>[/yellow]")
        return
    connector = repl._resource_manager.get(resource_id)
    if resource_id in _CONFIGURABLE and connector and connector.configuration_problem():
        await _configure(repl, f"{resource_id} {name}".strip())
        return
    await _open(repl, resource_id, name)


async def _open(repl: VeluneREPL, resource_id: str, connection: str = "") -> None:
    label = "MySQL / MariaDB" if resource_id == "mysql" else escape(resource_id)
    if connection and connection != resource_id:
        label += f" ({escape(connection)})"
    repl.console.print(f"[dim]Connecting to '{label}'…[/dim]")
    result = await repl._resource_manager.connect(resource_id, connection)
    if result.ok:
        repl.console.print(f"[green]Connected to [bold]{label}[/bold].[/green]")
    else:
        hint = getattr(result, "hint", "")
        repl.console.print(
            f"[red]Could not connect to {escape(resource_id)}: {escape(result.error or '')}[/red] {escape(hint or '')}"
        )


async def _disconnect(repl: VeluneREPL, resource_id: str) -> None:
    if not resource_id:
        repl.console.print("[yellow]Usage: /resource disconnect <id>[/yellow]")
        return
    result = await repl._resource_manager.disconnect(resource_id)
    if result.ok:
        repl.console.print(f"[dim]Disconnected from [bold]{resource_id}[/bold].[/dim]")
    else:
        repl.console.print(f"[red]{result.error}[/red]")


def _info(repl: VeluneREPL, resource_id: str) -> None:
    from velune.cli import ui

    if not resource_id:
        repl.console.print("[yellow]Usage: /resource info <id>[/yellow]")
        return
    caps = repl._resource_manager.capabilities(resource_id)
    if not caps:
        repl.console.print(
            ui.notification(f"No connector '{resource_id}' (unknown or disabled).", kind="warning")
        )
        return

    _perm_style = {
        ResourcePermission.READ: "green",
        ResourcePermission.WRITE: "yellow",
        ResourcePermission.EXECUTE: "yellow",
        ResourcePermission.ADMIN: "red",
    }
    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Action", "Permission", "Scope", "Description"):
        table.add_column(col, style=design.MUTED)
    for cap in caps:
        style = _perm_style.get(cap.permission, "white")
        label = cap.permission.value.upper() + (" ⚠" if cap.destructive else "")
        table.add_row(
            cap.action,
            f"[{style}]{label}[/{style}]",
            cap.scope or f"{resource_id}.{cap.action}",
            cap.description,
        )

    repl.console.print(ui.header(f"{resource_id} capabilities"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print(
        "\n[dim]Actions follow your execution mode: reads always run; MANUAL asks before any "
        "change; PLAN refuses changes; AUTO runs ordinary changes but still asks for "
        "destructive ones and for anything this task did not create.[/dim]"
    )


def make_resource_context_factory(repl: VeluneREPL):
    """Execution context for resource actions: the session's permission gate.

    Every resource action is authorized by the same
    :class:`~velune.permissions.gate.PermissionGate` as the agent's own tools —
    the session's execution mode (PLAN / MANUAL / AUTO), its "always allow"
    grants, its approval prompts and its audit trail. PLAN mode refuses every
    change, with no special case here.
    """
    from pathlib import Path

    from velune.tools.base.tool import ToolCallContext

    def factory() -> ToolCallContext:
        from velune.cli.handlers.tool_chat import _ToolActivityUI, session_gate

        ui = _ToolActivityUI(repl)
        gate = session_gate(repl, ui)
        return ToolCallContext(
            run_id=getattr(repl, "_session_id", "repl"),
            actor="resource",
            workspace=Path(gate.boundary.workspace_root),
            hook_dispatcher=getattr(repl, "_hook_dispatcher", None),
            session_id=getattr(repl, "_episodic_session_id", None)
            or getattr(repl, "_session_id", ""),
            gate=gate,
        )

    return factory
