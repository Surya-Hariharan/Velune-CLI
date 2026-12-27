"""MCP command - velune mcp-serve and velune mcp connect."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.text import Text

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
    console.print(f"[cyan]Connecting to external MCP server '{name}'...[/cyan]")

    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    allowed_hosts: list[str] = []
    try:
        loader = ConfigLoader(cli_context.config_path if cli_context else None, chosen=True)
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
                desc = tool.get("description") or "No description"
                if len(desc) > 80:
                    desc = desc[:77] + "..."
                console.print(
                    Text.assemble("  - ", (f"{name}_{tool['name']}", "cyan"), f": {desc}")
                )
        except Exception as e:
            console.print(
                f"[red]Error connecting to MCP server ({type(e).__name__}). Check the URL and permissions.[/red]"
            )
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


def _management_command(action: str, help_text: str):
    @mcp_cmd.command(action, help=help_text)
    def command(
        ctx: typer.Context,
        name: str = typer.Argument("", help="Server name or search term"),
        tools: str = typer.Argument("", help="For restrict, comma-separated names or all"),
        yes: bool = typer.Option(False, "--yes", "-y", help="Confirm setup or removal."),
    ):
        from velune.core.trust import is_trusted
        from velune.mcp.catalog import SetupError
        from velune.mcp.manage import manage
        from velune.mcp.registry import MCPServerRegistry

        if tools and action != "restrict":
            raise typer.BadParameter("Only restrict accepts a tool list.")
        if tools:
            name += " " + tools
        cli = ctx.obj if isinstance(ctx.obj, CLIContext) else None
        workspace = cli.workspace if cli else Path.cwd()
        hosts = cli.config.mcp.allowed_hosts if cli else []
        registry = MCPServerRegistry(workspace, allowed_hosts=hosts or None)
        registry.load_config(trusted=is_trusted(workspace))
        registry.load_env()

        async def confirm(question):
            return yes or typer.confirm(question, default=False)

        async def prompt(label):
            return typer.prompt(label, hide_input=True)

        def show(message):
            console.print(message, markup=False, highlight=False)

        async def run():
            try:
                for line in await manage(
                    registry, action, name, confirm=confirm, prompt=prompt, notify=show
                ):
                    show(line)
            except SetupError as exc:
                show(str(exc))
                raise typer.Exit(1) from None
            except Exception as exc:
                show(
                    f"MCP setup failed ({type(exc).__name__}). Check connectivity and credential storage."
                )
                raise typer.Exit(1) from None
            finally:
                await registry.disconnect_all()

        submit(run())


for _action, _help in {
    "search": "Search available MCP presets.",
    "list": "List servers configured for this workspace.",
    "add": "Verify and enable a catalogue server.",
    "login": "Sign in and verify a new credential.",
    "test": "Connect and list discovered tools.",
    "tools": "Show a server's tools.",
    "doctor": "Check one or all enabled servers.",
    "restrict": "Limit a preset to a comma-separated list of tools, or all.",
    "disable": "Stop automatic connection in this workspace.",
    "enable": "Verify and resume automatic connection.",
    "remove": "Forget a catalogue server and its local login.",
}.items():
    _management_command(_action, _help)
