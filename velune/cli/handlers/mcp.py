"""MCP (Model Context Protocol) slash command handlers: /mcp."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from rich.table import Table
from rich.text import Text

from velune.cli import design

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.mcp")


async def cmd_mcp(repl: VeluneREPL, args: str) -> None:
    """Inspect and manage MCP server connections."""
    parts = args.strip().split(maxsplit=1)
    sub = parts[0].lower() if parts else "servers"
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub in {
        "catalog",
        "search",
        "list",
        "add",
        "login",
        "test",
        "doctor",
        "enable",
        "disable",
        "restrict",
        "remove",
    }:
        from velune.cli.interactive import Option, ask, confirm, single_select
        from velune.mcp.catalog import CATALOG, SetupError
        from velune.mcp.manage import manage
        from velune.permissions import ExecutionMode

        if sub in ("catalog", "add") and not rest:
            selected = await single_select(
                "MCP catalogue",
                [
                    Option(id=name, label=f"{name}   {preset.description}")
                    for name, preset in CATALOG.items()
                ],
                filterable=True,
                palette=True,
            )
            if not isinstance(selected, str) or selected not in CATALOG:
                return
            rest = selected
            sub = "test" if selected in repl._mcp_registry._entries else "add"

        async def approve(question):
            return await confirm(question, default=False) is True

        async def password(label):
            return await ask(label, password=True)

        def show(message):
            repl.console.print(message, markup=False)

        if (
            sub in ("add", "login", "restrict")
            and getattr(repl, "_execution_mode", None) is ExecutionMode.PLAN
        ):
            show("Switch out of Plan mode to set up a server.")
            return
        try:
            for message in await manage(
                repl._mcp_registry, sub, rest, confirm=approve, prompt=password, notify=show
            ):
                show(message)
        except SetupError as exc:
            show(str(exc))
        except Exception as exc:
            show(
                f"MCP setup failed ({type(exc).__name__}). Check connectivity and credential storage."
            )
        return

    if sub in {"connect", "disconnect", "refresh"} and rest:
        if not any(row["name"] == rest for row in repl._mcp_registry.status()):
            repl.console.print(
                f"Unknown MCP server '{rest}'. Use /mcp servers to list names.", markup=False
            )
            return

    if sub in ("", "servers"):
        await _mcp_show_servers(repl)
    elif sub == "tools":
        _mcp_show_tools(repl, server_filter=rest or None)
    elif sub == "resources":
        _mcp_show_resources(repl, server_filter=rest or None)
    elif sub == "connect":
        if not rest:
            repl.console.print("[yellow]Usage: /mcp connect <server-name>[/yellow]")
            return
        repl.console.print(f"[dim]Connecting to MCP server '{rest}'...[/dim]")
        ok = await repl._mcp_registry.connect(rest)
        if ok:
            repl._mcp_registry.set_auto_connect(rest, True)
            tools = repl._mcp_registry.tools_for_server(rest)
            repl.console.print(
                f"[green]Connected to [bold]{rest}[/bold] ({len(tools)} tool(s)).[/green]"
            )
        else:
            status = next((s for s in repl._mcp_registry.status() if s["name"] == rest), {})
            repl.console.print(
                Text(
                    f"Failed to connect to {rest}: {status.get('error') or 'unknown error'}",
                    style="red",
                )
            )
    elif sub == "disconnect":
        if not rest:
            repl.console.print("[yellow]Usage: /mcp disconnect <server-name>[/yellow]")
            return
        if not repl._mcp_registry.set_auto_connect(rest, False):
            repl.console.print("Unknown MCP server.")
            return
        await repl._mcp_registry.disconnect(rest)
        repl.console.print(f"[dim]Disconnected from [bold]{rest}[/bold].[/dim]")
    elif sub == "refresh":
        if not rest:
            repl.console.print("[yellow]Usage: /mcp refresh <server-name>[/yellow]")
            return
        ok = await repl._mcp_registry.refresh_tools(rest)
        if ok:
            tools = repl._mcp_registry.tools_for_server(rest)
            repl.console.print(
                f"[green]Refreshed [bold]{rest}[/bold] ({len(tools)} tool(s)).[/green]"
            )
        else:
            repl.console.print(f"[yellow]Could not refresh '{rest}' — is it connected?[/yellow]")
    else:
        repl.console.print(
            "[yellow]Unknown sub-command. "
            "Try: /mcp catalog | add | login | doctor | disable | remove | servers | tools | resources | connect <name> | "
            "disconnect <name> | refresh <name>[/yellow]"
        )


async def _mcp_show_servers(repl: VeluneREPL) -> None:
    from velune.cli import ui

    rows = repl._mcp_registry.status()
    if not rows:
        repl.console.print(
            ui.notification(
                "No MCP servers configured. Browse /mcp catalog or add a custom server in .mcp.json.",
                kind="info",
            )
        )
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Name", "State", "Transport", "Endpoint", "Tools", "Resources"):
        table.add_column(col, style=design.MUTED)

    _state_style = {
        "connected": "green",
        "connecting": "yellow",
        "disconnected": "dim",
        "error": "red",
    }

    for row in rows:
        state = row["state"]
        style = _state_style.get(state, "dim")
        error = f" ({row['error'][:40]})" if row.get("error") else ""
        table.add_row(
            Text(row["name"]),
            Text(f"{state}{error}", style=style),
            Text(row["transport"]),
            Text(row["endpoint"][:38]),
            str(row["tools"]),
            str(row["resources"]),
        )

    repl.console.print(ui.header("MCP Servers"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print(
        "\n[dim]Sub-commands: /mcp catalog | /mcp doctor | /mcp tools | /mcp resources | /mcp connect <name> | "
        "/mcp disconnect <name> | /mcp refresh <name>[/dim]"
    )


def _mcp_show_tools(repl: VeluneREPL, server_filter: str | None = None) -> None:
    from velune.cli import ui

    all_tools = repl._mcp_registry.all_tools()
    if server_filter:
        all_tools = [t for t in all_tools if t.server_name == server_filter]

    if not all_tools:
        label = f" from '{server_filter}'" if server_filter else ""
        repl.console.print(ui.notification(f"No tools available{label}.", kind="info"))
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Server", "Tool", "Description"):
        table.add_column(col, style=design.MUTED)

    for tool in all_tools:
        desc = tool.description
        if len(desc) > 80:
            desc = desc[:77] + "..."
        table.add_row(Text(tool.server_name), Text(tool.name), Text(desc))

    repl.console.print(ui.header("MCP Tools"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print(f"\n[dim]{len(all_tools)} tool(s) available.[/dim]")


def _mcp_show_resources(repl: VeluneREPL, server_filter: str | None = None) -> None:
    from velune.cli import ui

    all_resources = repl._mcp_registry.all_resources()
    if server_filter:
        all_resources = [r for r in all_resources if r.server_name == server_filter]

    if not all_resources:
        label = f" from '{server_filter}'" if server_filter else ""
        repl.console.print(ui.notification(f"No resources available{label}.", kind="info"))
        return

    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Server", "URI", "Name", "MIME Type"):
        table.add_column(col, style=design.MUTED)

    for res in all_resources:
        table.add_row(
            Text(res.server_name),
            Text(res.uri[:36]),
            Text(res.name[:22]),
            Text(res.mime_type or "—"),
        )

    repl.console.print(ui.header("MCP Resources"))
    repl.console.print(ui.rule())
    repl.console.print(table)
    repl.console.print(f"\n[dim]{len(all_resources)} resource(s) available.[/dim]")
