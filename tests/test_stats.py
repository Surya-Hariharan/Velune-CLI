"""``/stats``: what it counts, when it starts over, and how it reads."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console

from velune.cli.display.stats_view import build_stats, duration
from velune.cli.repl import VeluneREPL
from velune.cli.session_stats import SessionStats, price
from velune.core.types.inference import (
    InferenceRequest,
    InferenceResponse,
    StreamChunk,
    ToolCall,
    UsageTally,
)
from velune.orchestration.tool_loop import ToolLoopRunner


def model(model_id="qwen:7b", provider="ollama", local=True, rate=None, window=16_000):
    return SimpleNamespace(
        model_id=model_id,
        provider_id=provider,
        is_local=local,
        cost_per_1k_tokens=rate,
        context_length=window,
    )


LOCAL = model()
CLAUDE = model("claude-sonnet-4-6", "anthropic", False, 0.003, 200_000)
UNKNOWN = model("mystery-1", "openrouter", False)
REQUEST = InferenceRequest(model_id="m", messages=[{"role": "user", "content": "x" * 400}])


def response(**fields) -> InferenceResponse:
    base = {"content": "", "model_id": "m", "finish_reason": "stop", "tokens_used": 0}
    return InferenceResponse(**{**base, "latency_ms": 0, **fields})


# ── Counting tokens ─────────────────────────────────────────────────────────


def test_reported_counts_are_used_as_they_are():
    tally = UsageTally()
    tally.add(REQUEST, response(prompt_tokens=100, completion_tokens=20), 2.0)
    tally.add(
        REQUEST,
        response(
            prompt_tokens=10, completion_tokens=5, cache_creation_tokens=3, cache_read_tokens=900
        ),
        1.0,
    )
    assert (tally.calls, tally.input_tokens, tally.output_tokens) == (2, 113, 25)
    assert tally.total_tokens == 138 and tally.cached_tokens == 900
    assert tally.last_prompt_tokens == 913  # what fills the window includes the cache
    assert not tally.estimated and tally.seconds == 3.0


def test_unreported_counts_include_the_prompt_and_are_marked():
    tally = UsageTally()
    tally.add(REQUEST, response(content="y" * 40), 1.0)
    assert tally.estimated and tally.output_tokens == 10
    assert 100 <= tally.input_tokens < 130  # 400 characters, plus the message around them


def test_a_total_without_a_split_keeps_the_total():
    tally = UsageTally()
    tally.add(REQUEST, response(content="y" * 40, tokens_used=500), 1.0)
    assert (tally.input_tokens, tally.output_tokens, tally.total_tokens) == (490, 10, 500)


def test_a_tool_call_counts_as_output():
    tally = UsageTally()
    call = ToolCall(id="1", name="write_file", arguments={"content": "z" * 400})
    tally.add(REQUEST, response(tool_calls=[call]), 1.0)
    assert tally.output_tokens >= 100


class Streaming:
    provider_id = "fake"
    SUPPORTS_STREAMING_TOOL_CALLS = True

    def __init__(self, *chunks):
        self.chunks = chunks

    def get_capabilities(self):
        return SimpleNamespace(supports_streaming=True)

    async def stream(self, request):
        for chunk in self.chunks:
            yield chunk


async def test_a_streamed_reply_keeps_the_provider_counts():
    usage = {"usage": {"prompt_tokens": 3000, "completion_tokens": 12}}
    provider = Streaming(StreamChunk(content="hi"), StreamChunk(content="", metadata=usage))
    result = await ToolLoopRunner(provider).run(REQUEST)
    assert result.tokens_used == result.usage.total_tokens == 3012
    assert not result.usage.estimated


async def test_a_streamed_reply_without_counts_estimates_the_prompt_too():
    result = await ToolLoopRunner(Streaming(StreamChunk(content="hi there"))).run(REQUEST)
    assert result.usage.estimated and result.usage.input_tokens >= 100


# ── What each provider's stream reports ─────────────────────────────────────


def sse(*frames) -> bytes:
    return "".join(f"data: {json.dumps(f)}\n\n" for f in frames).encode() + b"data: [DONE]\n\n"


async def stream_usage(provider, body: bytes, seen: list | None = None) -> list[dict]:
    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, content=body)

    async def ready():
        return None

    provider.initialize = ready
    provider.client = httpx.AsyncClient(
        transport=httpx.MockTransport(answer), base_url="http://test"
    )
    chunks = [chunk async for chunk in provider.stream(REQUEST)]
    return [c.metadata["usage"] for c in chunks if c.metadata.get("usage")]


CONTENT = {"choices": [{"delta": {"content": "hi"}, "finish_reason": None}]}
COUNTS = {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
WANT = {"prompt_tokens": 7, "completion_tokens": 2}


async def test_openai_is_asked_for_counts_and_its_last_frame_is_read():
    from velune.providers.adapters.openai import OpenAIProvider

    seen: list = []
    provider = OpenAIProvider(api_key=SecretStr("k"))
    got = await stream_usage(provider, sse(CONTENT, {"choices": [], "usage": COUNTS}), seen)
    assert got == [WANT]
    assert seen[0]["stream_options"] == {"include_usage": True}


async def test_groq_is_not_sent_the_option_and_its_own_field_is_read():
    from velune.providers.adapters.groq import GroqProvider

    seen: list = []
    provider = GroqProvider(api_key=SecretStr("k"))
    got = await stream_usage(provider, sse({**CONTENT, "x_groq": {"usage": COUNTS}}), seen)
    assert got == [WANT] and "stream_options" not in seen[0]


async def test_anthropic_counts_come_from_the_start_and_the_end():
    from velune.providers.adapters.anthropic import AnthropicProvider

    start = {"input_tokens": 7, "output_tokens": 1, "cache_read_input_tokens": 50}
    got = await stream_usage(
        AnthropicProvider(api_key=SecretStr("k")),
        sse(
            {"type": "message_start", "message": {"usage": start}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}},
            {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 2}},
        ),
    )
    assert got == [{**WANT, "cache_creation_tokens": 0, "cache_read_tokens": 50}]


async def test_gemini_thinking_counts_as_output():
    from velune.providers.adapters.google import GoogleProvider

    counts = {"promptTokenCount": 7, "candidatesTokenCount": 1, "thoughtsTokenCount": 1}
    frame = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}], "usageMetadata": counts}
    assert await stream_usage(GoogleProvider(api_key=SecretStr("k")), sse(frame)) == [WANT]


# ── Price ───────────────────────────────────────────────────────────────────


def test_price():
    usage = UsageTally(calls=1, input_tokens=1_000_000, output_tokens=100_000)
    assert price(LOCAL, usage) == 0.0
    assert price(CLAUDE, usage) == pytest.approx(3.0 + 1.5)  # input and output rates differ
    assert price(UNKNOWN, usage) is None
    assert price(model("x", "openrouter", False, 0.002), usage) == pytest.approx(2.2)
    cached = UsageTally(calls=1, cached_tokens=1_000_000)
    assert price(CLAUDE, cached) == pytest.approx(0.3)


# ── The REPL's counters ─────────────────────────────────────────────────────


@pytest.fixture
def repl(monkeypatch):
    from velune.telemetry import usage_tracker

    saved: list[dict] = []
    monkeypatch.setattr(usage_tracker, "record_usage", lambda **row: saved.append(row))
    repl = VeluneREPL.__new__(VeluneREPL)
    repl.console = Console(file=io.StringIO(), width=100)
    repl._stats = SessionStats()
    repl.session_tokens, repl.session_cost = 0, 0.0
    repl._episodic_session_id, repl._session_id = None, "s"
    repl.saved = saved
    return repl


def test_a_turn_reaches_the_counters_and_the_usage_log(repl):
    repl._display_usage(CLAUDE, UsageTally(2, 1000, 100, 40, 3.0))
    assert repl.session_tokens == 1100 and repl._stats.replies == 1
    assert repl.session_cost == pytest.approx(0.004512)
    row = repl.saved[0]
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_tokens"]) == (1000, 100, 40)
    assert row["latency_ms"] == 1500
    assert "1,100 tokens · ~$0.0045" in repl.console.file.getvalue()


def test_an_estimate_is_marked_on_the_turn_line(repl):
    repl._display_usage(LOCAL, UsageTally(1, 10, 5, 0, 1.0, True))
    assert repl.console.file.getvalue().strip() == "≈15 tokens"


async def test_new_conversation_starts_over(tmp_path):
    from tests.test_integration_session_reset import fake_repl
    from velune.cli.handlers.session import cmd_new

    repl = fake_repl(tmp_path, None)
    repl._stats = SessionStats(started_at=0, replies=9, tools_ok=4)
    await cmd_new(repl, "")
    assert repl._stats.replies == repl._stats.tool_calls == 0 and repl._stats.started_at > 0


# ── The report ──────────────────────────────────────────────────────────────


def show(stats: SessionStats, active=LOCAL, width: int = 100, jobs=()) -> str:
    repl = SimpleNamespace(
        _stats=stats,
        active_model=active,
        _execution_mode=SimpleNamespace(label="AUTO"),
        _mode_manager=SimpleNamespace(current=SimpleNamespace(value="normal")),
        _job_registry=SimpleNamespace(all_jobs=lambda: list(jobs)),
        _session_start_time=0.0,
    )
    out = io.StringIO()
    Console(file=out, width=width).print(build_stats(repl, rss=200 * 1024**2, now=7500.0))
    return out.getvalue()


def busy() -> SessionStats:
    stats = SessionStats(
        started_at=7000, replies=3, interrupted=1, failed_requests=1,
        tools_ok=5, tools_failed=2, tools_denied=1,
    )  # fmt: skip
    stats.record(CLAUDE, UsageTally(2, 1000, 100, 500, 4.0, False, 1500))
    stats.record(LOCAL, UsageTally(1, 3000, 200, 0, 2.0, True, 4000))
    return stats


def test_the_report():
    job = SimpleNamespace(status=SimpleNamespace(value="running"))
    text = show(busy(), jobs=[job, job])
    for expected in (
        "8m 20s",
        "3 replies, 1 interrupted",
        "qwen:7b (ollama, local)",
        "25%  4,000 of 16,000 tokens in the last request",
        "≈4,300",
        "500, not in the total",
        "~$0.0046",
        "3 completed, 1 failed",
        "6s, 2.0s per request",
        "≈50.0 output tokens/s",
        "1,100 tokens in 2 requests",
        "free (local)",
        "5 succeeded, 2 failed, 1 denied",
        "2 running",
        "200.0 MB",
        "2h 5m",
    ):
        assert expected in text, expected


def test_an_untouched_session_shows_no_empty_sections():
    text = show(SessionStats(started_at=7499))
    assert "nothing sent yet" in text and "0 replies" in text
    for absent in ("Tokens", "Requests", "By model", "Tasks", "$", "≈"):
        assert absent not in text


def test_no_model_selected():
    assert "none selected" in show(SessionStats(started_at=0), active=None)


def test_after_switching_models_the_old_prompt_is_not_shown_as_context():
    assert "200,000 token window, nothing sent yet" in show(busy(), active=CLAUDE)


def test_an_unknown_price_is_never_shown_as_free():
    stats = SessionStats(started_at=0)
    stats.record(UNKNOWN, UsageTally(1, 10, 10))
    assert "price unknown" in show(stats, active=UNKNOWN)
    stats.record(CLAUDE, UsageTally(1, 1000, 100))
    text = " ".join(show(stats).split())
    assert "~$0.0045, not counting mystery-1 (price unknown)" in text


def test_a_resumed_session_says_what_came_before():
    assert "1,234 tokens" in show(SessionStats(started_at=0, resumed_tokens=1234))


def test_names_are_not_read_as_markup():
    odd = model("[/x][red]m")
    assert "[/x][red]m" in show(SessionStats(started_at=0), active=odd)


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_the_report_fits_the_terminal(width):
    assert max(len(line) for line in show(busy(), width=width).splitlines()) <= width


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (0.42, "0.4s"), (61, "1m 1s"), (7500, "2h 5m"), (90_000, "1d 1h")],
)
def test_duration(seconds, text):
    assert duration(seconds) == text


def test_tiny_amounts_are_not_rounded_to_nothing():
    stats = SessionStats(started_at=0)
    stats.record(CLAUDE, UsageTally(1, 3, 1, 0, 0.2, False, 3))
    text = show(stats, active=CLAUDE)
    assert "<$0.0001" in text and "<1%" in text and "0.2s, 0.2s per request" in text
