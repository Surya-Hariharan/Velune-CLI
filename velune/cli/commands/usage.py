"""``velune usage``: tokens, cost and budget per provider and model."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from velune.cli import design

console = Console()


# ---------------------------------------------------------------------------
# velune usage
# ---------------------------------------------------------------------------


def usage_command(
    days: int = typer.Option(30, "--days", "-d", help="Number of days to include"),
    provider: str = typer.Option("", "--provider", "-p", help="Filter by provider"),
    budget: float = typer.Option(
        0.0, "--budget", "-b", help="Your budget in USD for this period; shows how much is used"
    ),
    json_output: bool = typer.Option(False, "--json", help="Output raw JSON"),
) -> None:
    """Show token usage and cost, optionally against a budget."""
    from velune.telemetry.usage_tracker import get_tracker

    tracker = get_tracker()
    provider_data = tracker.get_provider_usage(days=days)
    model_data = tracker.get_model_usage(days=days)

    if provider and provider_data:
        provider_data = [p for p in provider_data if p.provider_id == provider]
        model_data = [m for m in model_data if m.provider_id == provider]

    if json_output:
        import json

        output = {
            "days": days,
            "providers": [
                {
                    "provider_id": p.provider_id,
                    "requests": p.requests,
                    "successes": p.successes,
                    "failures": p.failures,
                    "total_tokens": p.total_tokens,
                    "cost_usd": round(p.cost_usd, 6),
                    "success_rate": round(p.success_rate, 1),
                    "avg_latency_ms": round(p.avg_latency_ms, 1),
                }
                for p in provider_data
            ],
            "models": [
                {
                    "model_id": m.model_id,
                    "provider_id": m.provider_id,
                    "requests": m.requests,
                    "total_tokens": m.total_tokens,
                    "cost_usd": round(m.cost_usd, 6),
                }
                for m in model_data
            ],
        }
        typer.echo(json.dumps(output, indent=2))
        return

    if not provider_data and not model_data:
        console.print(
            Panel(
                f"[{design.MUTED}]No usage data found for the past {days} days.\n"
                f"Start using Velune and data will appear here.[/{design.MUTED}]",
                title=f"[bold {design.ACCENT}]Usage Analytics[/bold {design.ACCENT}]",
                border_style=design.FAINT,
            )
        )
        return

    console.print()
    console.print(
        f"[bold {design.ACCENT}]Usage Analytics[/bold {design.ACCENT}]"
        f"  [{design.MUTED}]last {days} days[/{design.MUTED}]"
    )
    console.print()

    # Provider summary table
    _render_provider_table(provider_data)

    # Terminal bar chart — provider token distribution
    if len(provider_data) > 1:
        console.print()
        _render_provider_bar_chart(provider_data)

    # Model usage table
    if model_data:
        console.print()
        _render_model_table(model_data[:15])

    # Model token bar chart
    if len(model_data) > 1:
        console.print()
        _render_model_bar_chart(model_data[:10])

    # Cost distribution
    total_cost = sum(p.cost_usd for p in provider_data)
    if total_cost > 0:
        console.print()
        _render_cost_distribution(provider_data)

    if budget > 0:
        console.print()
        _render_budget(total_cost, budget)

    # Footer totals
    console.print()
    total_tokens = sum(p.total_tokens for p in provider_data)
    total_requests = sum(p.requests for p in provider_data)
    total_failures = sum(p.failures for p in provider_data)
    console.print(
        f"[{design.MUTED}]Totals · {total_requests} requests · "
        f"{_fmt_tokens(total_tokens)} tokens · "
        f"${total_cost:.4f} · "
        f"{total_failures} failures[/{design.MUTED}]"
    )


def _render_budget(total_cost: float, budget: float) -> None:
    used = min(total_cost / budget, 1.0)
    color = design.OK if used < 0.7 else (design.WARN if used < 0.9 else "red")
    filled = int(used * 30)
    console.print(f"[bold {design.ACCENT}]Budget: ${budget:.2f}[/bold {design.ACCENT}]")
    console.print(
        f"  Used: [bold]${total_cost:.4f}[/bold]  "
        f"Remaining: [bold]${max(0.0, budget - total_cost):.4f}[/bold]"
    )
    console.print(f"  [{color}]{'█' * filled}{'░' * (30 - filled)}[/{color}] {used:.1%}")


def _render_provider_table(provider_data: list) -> None:
    from velune.cli import ui

    console.print(ui.header("Provider Summary"))
    console.print(ui.rule())
    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Provider", "Requests", "Tokens", "Cost (USD)", "Avg Latency", "Models Used"):
        table.add_column(col, style=design.MUTED)
    table.add_column("Success %", justify="right")

    for p in provider_data:
        sr = p.success_rate
        sr_color = design.OK if sr >= 95 else (design.WARN if sr >= 80 else "red")
        cost_str = f"${p.cost_usd:.4f}" if p.cost_usd else "—"
        models_str = ", ".join(p.models_used[:2])
        if len(p.models_used) > 2:
            models_str += f" +{len(p.models_used) - 2}"
        table.add_row(
            p.provider_id,
            str(p.requests),
            _fmt_tokens(p.total_tokens),
            cost_str,
            f"[{sr_color}]{sr:.1f}%[/{sr_color}]",
            f"{p.avg_latency_ms:.0f}ms" if p.avg_latency_ms else "—",
            models_str or "—",
        )

    console.print(table)


def _render_model_table(model_data: list) -> None:
    from velune.cli import ui

    console.print(ui.header("Model Usage"))
    console.print(ui.rule())
    table = Table(
        box=None,
        pad_edge=False,
        padding=design.PADDING_DEFAULT,
    )
    for col in ("Model", "Provider", "Requests", "Tokens", "Cost (USD)", "Avg Latency"):
        table.add_column(col, style=design.MUTED)

    for m in model_data:
        cost_str = f"${m.cost_usd:.4f}" if m.cost_usd else "—"
        table.add_row(
            m.model_id,
            m.provider_id,
            str(m.requests),
            _fmt_tokens(m.total_tokens),
            cost_str,
            f"{m.avg_latency_ms:.0f}ms" if m.avg_latency_ms else "—",
        )

    console.print(table)


def _render_provider_bar_chart(provider_data: list) -> None:
    total = sum(p.total_tokens for p in provider_data) or 1
    console.print(f"[bold {design.ACCENT}]Provider Token Distribution[/bold {design.ACCENT}]")
    console.print()
    max_bar = 36

    for p in provider_data:
        pct = p.total_tokens / total
        bar_len = max(1, int(pct * max_bar)) if p.total_tokens else 0
        bar = "█" * bar_len
        pct_str = f"{pct * 100:.1f}%"
        line = (
            f"  [{design.INFO}]{p.provider_id:<14}[/{design.INFO}]"
            f"[{design.OK}]{bar}[/{design.OK}]"
            f"[{design.MUTED}] {pct_str}  ({_fmt_tokens(p.total_tokens)})[/{design.MUTED}]"
        )
        console.print(line)


def _render_model_bar_chart(model_data: list) -> None:
    total = sum(m.total_tokens for m in model_data) or 1
    console.print(f"[bold {design.ACCENT}]Model Token Distribution[/bold {design.ACCENT}]")
    console.print()
    max_bar = 28

    for m in model_data:
        pct = m.total_tokens / total
        bar_len = max(1, int(pct * max_bar)) if m.total_tokens else 0
        bar = "█" * bar_len
        # Trim model id for display
        mid = m.model_id
        if len(mid) > 26:
            mid = mid[:24] + "…"
        line = (
            f"  [{design.MUTED}]{mid:<26}[/{design.MUTED}]"
            f"[{design.INFO}]{bar}[/{design.INFO}]"
            f"[{design.MUTED}] {_fmt_tokens(m.total_tokens)}[/{design.MUTED}]"
        )
        console.print(line)


def _render_cost_distribution(provider_data: list) -> None:
    total_cost = sum(p.cost_usd for p in provider_data) or 0.0001
    console.print(f"[bold {design.ACCENT}]Cost Distribution[/bold {design.ACCENT}]")
    console.print()
    max_bar = 30

    for p in provider_data:
        if p.cost_usd <= 0:
            continue
        pct = p.cost_usd / total_cost
        bar_len = max(1, int(pct * max_bar))
        bar = "█" * bar_len
        line = (
            f"  [{design.INFO}]{p.provider_id:<14}[/{design.INFO}]"
            f"[{design.WARN}]{bar}[/{design.WARN}]"
            f"[{design.MUTED}] ${p.cost_usd:.4f}[/{design.MUTED}]"
        )
        console.print(line)


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)
