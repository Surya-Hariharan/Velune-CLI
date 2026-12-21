"""MCP command - velune mcp-serve and velune mcp connect."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console

from velune.cli.context import CLIContext
from velune.core.event_loop import submit
from velune.core.runtime import build_runtime
from velune.kernel.config import ConfigLoader

_log = logging.getLogger("velune.cli.commands.mcp")
console = Console()
mcp_cmd = typer.Typer(help="Connect to or expose an MCP server.")


@mcp_cmd.command("connect")
def mcp_connect(
    ctx: typer.Context,
    server_url: str = typer.Argument(..., help="SSE URL of the external MCP server"),
    name: str = typer.Argument(..., help="Name of the MCP server"),
) -> None:
    """Connect to an external MCP server and list its tools."""
    console.print(f"[cyan]Connecting to external MCP server '{name}' at {server_url}...[/cyan]")

    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    allowed_hosts: list[str] = []
    try:
        loader = ConfigLoader(cli_context.config_path if cli_context else None)
        allowed_hosts = list(loader.load().mcp.allowed_hosts)
    except Exception:
        allowed_hosts = []

    from velune.mcp.client import VeluneMCPClient

    client = VeluneMCPClient(server_url, name, allowed_hosts=allowed_hosts or None)

    async def _connect_and_list():
        try:
            tools = await client.connect()
            console.print(f"[green]Connected to {name} successfully.[/green]")
            console.print(f"[bold]Exposed Tools ({len(tools)}):[/bold]")
            for tool in tools:
                desc = tool.get("description", "No description")
                if len(desc) > 80:
                    desc = desc[:77] + "..."
                console.print(f"  - [cyan]{name}_{tool['name']}[/cyan]: {desc}")
        except Exception as e:
            console.print(f"[red]Error connecting to MCP server: {e}[/red]")
            raise typer.Exit(1)
        finally:
            await client.disconnect()

    submit(_connect_and_list())


#: An MCP client waits on the call, so a council run over MCP is kept short.
MCP_COUNCIL_SECONDS = 120.0


def council_runner(container):
    """``task -> SwarmOutcome`` for the MCP council tool: read-only, nothing is changed."""
    from velune.permissions import ExecutionMode
    from velune.swarm.setup import run_headless

    async def run(task: str):
        return await run_headless(
            container, task, mode=ExecutionMode.PLAN, max_seconds=MCP_COUNCIL_SECONDS
        )

    return run


@mcp_cmd.command("serve")
def mcp_serve_subcmd(ctx: typer.Context) -> None:
    """Start Velune as an MCP server for Claude Desktop / VS Code."""
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    workspace = cli_context.workspace if cli_context else Path.cwd()
    config_path = cli_context.config_path if cli_context else None

    container = build_runtime(workspace, config_path=config_path).container
    tool_registry = container.get("runtime.tool_registry")
    from velune.mcp.server import VeluneMCPServer

    server = VeluneMCPServer(tool_registry, council=council_runner(container), container=container)

    import logging

    logging.getLogger("velune").setLevel(logging.WARNING)

    submit(_serve(server, container))


async def _serve(server, container) -> None:
    """Run the server with the memory stores open, so ``velune_search_memory`` can read them."""
    opened = []
    try:
        for key in (
            "runtime.sqlite_pool",
            "runtime.lancedb_store",
            "runtime.episodic_session_memory",
            "runtime.memory_store",
        ):
            try:
                part = container.get(key)
                opened.append(part)
                await part.initialize()
            except Exception as exc:
                _log.warning("MCP server: %s is unavailable: %s", key, exc)
        await server.run_stdio()
    finally:
        for part in reversed(opened):
            if hasattr(part, "shutdown"):
                await part.shutdown()


def mcp_serve(ctx: typer.Context) -> None:
    """Start Velune as an MCP server for Claude Desktop / VS Code."""
    mcp_serve_subcmd(ctx)
