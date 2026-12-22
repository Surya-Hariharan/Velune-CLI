"""How ``/stats`` looks. Everything shown is counted by :mod:`velune.cli.session_stats`."""

from __future__ import annotations

import time
from collections import Counter
from typing import Any

from rich.console import Console, Group
from rich.text import Text

from velune.cli import ui
from velune.cli.display.spec import Row, bar, note, section
from velune.cli.session_stats import ModelTotals, SessionStats, money
from velune.models.identity import shown_name
from velune.observability.format import human_bytes


def duration(seconds: float) -> str:
    """``0.4s``, ``8s``, ``4m 12s``, ``2h 5m`` or ``3d 4h``."""
    if 0 < seconds < 1:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {secs}s" if minutes else f"{secs}s"


def count(n: int, one: str, many: str = "") -> str:
    """``1 reply`` or ``3 replies``."""
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _money(cost: float | None, *, local: bool) -> str:
    if local:
        return "free (local)"
    if cost is None:
        return "price unknown"
    return money(cost) if cost else "free"


def _total_cost(models: list[ModelTotals]) -> str:
    """The session's price; models without a known price are named, not counted as free."""
    known = [m.cost for m in models if m.cost is not None]
    text = _money(sum(known) if known else None, local=all(m.is_local for m in models))
    unknown = [m.name for m in models if m.cost is None]
    if known and unknown:
        text += f", not counting {', '.join(unknown)} (price unknown)"
    return text


def _context(repl: Any, stats: SessionStats) -> str | Text:
    """How full the window is, from the last prompt really sent when there is one."""
    window = repl.active_model.context_length or 0
    sent, model_id = stats.last_prompt
    if sent and model_id == repl.active_model.model_id and window:
        text = bar(sent / window * 100)
        return text.append(f"  {sent:,} of {window:,} tokens in the last request")
    if not window:
        return "window size unknown"
    return f"{window:,} token window, nothing sent yet"


def build_stats(repl: Any, *, rss: int | None, now: float) -> Group:
    """The whole report. *rss* is Velune's own memory use in bytes."""
    stats: SessionStats = repl._stats
    models = sorted(stats.models.values(), key=lambda m: m.usage.total_tokens, reverse=True)
    usage = stats.usage
    about = "≈" if usage.estimated else ""

    session: list[Row] = [("Duration", duration(now - stats.started_at))]
    replies = count(stats.replies, "reply", "replies")
    if stats.interrupted:
        replies += f", {stats.interrupted} interrupted"
    session.append(("Turns", replies))
    model = repl.active_model
    if model is None:
        session.append(("Model", "none selected; choose one with /model"))
    else:
        where = f"{model.provider_id}, local" if model.is_local else f"{model.provider_id}, cloud"
        session += [("Model", f"{shown_name(model)} ({where})"), ("Context", _context(repl, stats))]
    mode = getattr(repl, "_execution_mode", None)
    session.append(
        (
            "Mode",
            " · ".join(filter(None, [mode and mode.label, repl._mode_manager.current.value])),
        )
    )

    tokens: list[Row] = []
    if usage.calls:
        tokens = [
            ("Total", f"{about}{usage.total_tokens:,}"),
            ("Input", f"{about}{usage.input_tokens:,}"),
            ("Output", f"{about}{usage.output_tokens:,}"),
        ]
        if usage.cached_tokens:
            tokens.append(("Cached input", f"{usage.cached_tokens:,}, not in the total"))
        tokens.append(("Estimated cost", _total_cost(models)))
    if stats.resumed_tokens:
        tokens.append(("Before resuming", f"{stats.resumed_tokens:,} tokens"))

    requests: list[Row] = []
    if usage.calls or stats.failed_requests:
        sent = count(usage.calls, "completed", "completed")
        if stats.failed_requests:
            sent += f", {stats.failed_requests} failed"
        requests.append(("Sent", sent))
    if usage.calls and usage.seconds > 0:
        requests += [
            (
                "Model time",
                f"{duration(usage.seconds)}, {usage.seconds / usage.calls:.1f}s per request",
            ),
            (
                "Speed",
                f"{about}{usage.output_tokens / usage.seconds:.1f} output tokens/s, waiting included",
            ),
        ]

    per_model: list[Row] = []
    if len(models) > 1:
        per_model = [
            (
                m.name.rsplit("/", 1)[-1],
                f"{'≈' if m.usage.estimated else ''}{m.usage.total_tokens:,} tokens in "
                f"{count(m.usage.calls, 'request')}, {_money(m.cost, local=m.is_local)}",
            )
            for m in models
        ]

    work: list[Row] = []
    if stats.tool_calls:
        calls = [f"{stats.tools_ok:,} succeeded"]
        calls += [f"{stats.tools_failed:,} failed"] if stats.tools_failed else []
        calls += [f"{stats.tools_denied:,} denied"] if stats.tools_denied else []
        work.append(("Tool calls", ", ".join(calls)))
    registry = getattr(repl, "_job_registry", None)
    jobs = Counter(job.status.value for job in registry.all_jobs()) if registry else Counter()
    if jobs:
        work.append(("Jobs", ", ".join(f"{n} {status}" for status, n in jobs.most_common())))

    app: list[Row] = [("Open for", duration(now - repl._session_start_time))]
    if rss is not None:
        app.append(("Memory", human_bytes(rss)))

    parts: list[Any] = [ui.header("Session statistics", "this conversation"), Text()]
    for title, rows in (
        ("Session", session),
        ("Tokens", tokens),
        ("Requests", requests),
        ("By model", per_model),
        ("Tasks", work),
        ("Velune process", app),
    ):
        parts += section(title, rows)
    if usage.estimated:
        parts.append(note("≈ partly estimated: a provider did not report its token counts."))
    parts.append(note("Chat only, without council runs. All-time totals: velune usage"))
    return Group(*parts)


def print_stats(console: Console, repl: Any) -> None:
    """Measure what changes by the second and print the report."""
    import psutil

    try:
        rss = psutil.Process().memory_info().rss
    except (psutil.Error, OSError):
        rss = None
    console.print(build_stats(repl, rss=rss, now=time.monotonic()))
    console.print()
