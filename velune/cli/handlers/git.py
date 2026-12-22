"""Git-related slash command handlers: /diff /rewind /push /pr /issue."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.handlers.git")


async def cmd_diff(repl: VeluneREPL, args: str) -> None:
    import subprocess

    from rich.panel import Panel
    from rich.syntax import Syntax

    workspace = repl.container.get("runtime.workspace")
    stat = await asyncio.to_thread(
        subprocess.run,
        ["git", "diff", "--stat"],
        stdin=subprocess.DEVNULL,
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if not stat.stdout.strip():
        repl.console.print("[dim]No uncommitted changes.[/dim]")
        return

    full = await asyncio.to_thread(
        subprocess.run,
        ["git", "diff"],
        stdin=subprocess.DEVNULL,
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stat_text = str(stat.stdout).strip()
    full_stdout = str(full.stdout) if full.stdout else ""
    diff_content = full_stdout[:8000]
    if len(full_stdout) > 8000:
        diff_content += "\n... [diff truncated]"

    body = (
        Syntax(diff_content, "diff", theme="monokai", line_numbers=False)
        if diff_content
        else stat_text
    )
    repl.console.print(
        Panel(
            body,
            title=f"[yellow]Working Tree Diff[/yellow]  [dim]{stat_text.splitlines()[-1]}[/dim]",
            border_style="yellow",
            padding=(0, 1),
        )
    )


async def cmd_rewind(repl: VeluneREPL, args: str) -> None:
    """Undo the file changes the agent made during its most recent turn (and only that turn).

    Uses the turn's journal (velune/tools/filesystem/mutation.py), not git, so it
    also covers files git does not track. A file that changed again after the turn
    is left alone and reported, so nothing the user did since is overwritten.
    """
    journal = getattr(repl, "_last_turn_journal", None)
    if not journal:
        repl.console.print(
            "[dim]Nothing to rewind: the most recent agent turn changed no files "
            "(or it was already rewound). /rewind only undoes that one turn.[/dim]"
        )
        return
    changes = journal.describe()
    report = await asyncio.to_thread(journal.rewind)
    repl._last_turn_journal = None
    for line in report.restored:
        repl.console.print(f"  [green]↺[/green] restored {line}")
    for line in report.skipped:
        repl.console.print(f"  [yellow]![/yellow] skipped {line}")
    total = len(changes)
    repl.console.print(
        f"[bold]Rewound {len(report.restored)} of {total} change(s)[/bold]"
        + (f" — {len(report.skipped)} skipped" if report.skipped else "")
    )


async def cmd_push(repl: VeluneREPL, args: str) -> None:
    """Push the current branch to origin."""
    from velune.cli.handlers.tool_chat import run_user_command_tool
    from velune.tools.git.providers import GitPushTool

    force = "--force" in args or "-f" in args
    workspace_raw = repl.container.get("runtime.workspace")
    workspace = Path(workspace_raw) if workspace_raw else Path.cwd()

    try:
        tool = GitPushTool(workspace=workspace)
        with repl.console.status("[cyan]Pushing branch to remote…[/cyan]"):
            result = await run_user_command_tool(repl, tool, force=force)
        repl.console.print(f"[green]{result}[/green]")
    except Exception as exc:
        repl.console.print(f"[red]Push failed:[/red] {exc}")


async def cmd_pr(repl: VeluneREPL, args: str) -> None:
    """Create a pull request / merge request on GitHub or GitLab.

    Usage: /pr <title> [--base <branch>] [--draft]
    """
    import shlex

    from velune.cli.handlers.tool_chat import run_user_command_tool
    from velune.tools.git.providers import CreatePRTool, GitPushTool

    workspace_raw = repl.container.get("runtime.workspace")
    workspace = Path(workspace_raw) if workspace_raw else Path.cwd()

    tokens = shlex.split(args) if args.strip() else []
    draft = "--draft" in tokens
    base = "main"
    title_parts: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t == "--draft":
            i += 1
            continue
        if t == "--base" and i + 1 < len(tokens):
            base = tokens[i + 1]
            i += 2
            continue
        title_parts.append(t)
        i += 1
    title = " ".join(title_parts).strip()

    if not title:
        repl.console.print(
            "[dim]Usage:[/dim] [bold]/pr[/bold] <title> [--base <branch>] [--draft]\n"
            "[dim]Example:[/dim] /pr 'Add retry logic' --base main"
        )
        return

    try:
        push_tool = GitPushTool(workspace=workspace)
        with repl.console.status("[cyan]Pushing branch…[/cyan]"):
            push_result = await run_user_command_tool(repl, push_tool, set_upstream=True)
        repl.console.print(f"[dim]{push_result}[/dim]")
    except Exception as exc:
        repl.console.print(
            f"[yellow]Warning: push step failed ({exc}) — continuing with PR creation.[/yellow]"
        )

    try:
        pr_tool = CreatePRTool(workspace=workspace)
        with repl.console.status("[cyan]Creating pull request…[/cyan]"):
            pr = await run_user_command_tool(repl, pr_tool, title=title, base=base, draft=draft)

        badge = "[dim][DRAFT][/dim] " if pr.get("draft") else ""
        repl.console.print(
            f"\n[green]PR #{pr['pr_number']} created[/green] {badge}on {pr.get('provider', 'remote')}\n"
            f"  [bold]{pr['title']}[/bold]\n"
            f"  [link={pr['url']}]{pr['url']}[/link]"
        )
    except Exception as exc:
        repl.console.print(f"[red]PR creation failed:[/red] {exc}")


async def cmd_issue(repl: VeluneREPL, args: str) -> None:
    """Fetch a GitHub/GitLab issue and inject its body as context.

    Usage: /issue <number>
    """
    from velune.cli.handlers.tool_chat import run_user_command_tool
    from velune.tools.git.providers import GetIssueTool

    workspace_raw = repl.container.get("runtime.workspace")
    workspace = Path(workspace_raw) if workspace_raw else Path.cwd()

    issue_num_str = args.strip().lstrip("#")
    if not issue_num_str.isdigit():
        repl.console.print(
            "[dim]Usage:[/dim] [bold]/issue[/bold] <number>   [dim]e.g. /issue 42[/dim]"
        )
        return

    issue_number = int(issue_num_str)
    try:
        tool = GetIssueTool(workspace=workspace)
        with repl.console.status(f"[cyan]Fetching issue #{issue_number}…[/cyan]"):
            issue = await run_user_command_tool(repl, tool, issue_number=issue_number)

        state_color = "green" if issue["state"] == "open" else "red"
        labels = "  ".join(f"[dim][{lbl}][/dim]" for lbl in issue.get("labels", []))
        repl.console.print(
            f"\n[{state_color}][bold]#{issue['number']} {issue['title']}[/bold][/{state_color}]  {labels}\n"
            f"[link={issue['url']}]{issue['url']}[/link]\n"
        )
        if issue.get("body"):
            from rich.markdown import Markdown

            repl.console.print(Markdown(issue["body"][:2000]))

        context_block = (
            f"[Issue #{issue['number']} from {issue['provider']}]\n"
            f"Title: {issue['title']}\n"
            f"State: {issue['state']}\n"
            f"Labels: {', '.join(issue.get('labels', []))}\n\n"
            f"{issue.get('body', '')}"
        )
        repl._conversation.append(
            {
                "role": "assistant",
                "content": f"I've loaded issue #{issue['number']} into context:\n\n{context_block}",
            }
        )
        repl.console.print(
            f"\n[dim]Issue #{issue['number']} injected into conversation context. "
            "Your next message can reference it directly.[/dim]"
        )
    except Exception as exc:
        repl.console.print(f"[red]Failed to fetch issue #{issue_number}:[/red] {exc}")
