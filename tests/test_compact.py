"""/compact and auto-compaction: summary, fallbacks, and never breaking a turn."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from velune.cli.handlers import compact as c


def _conv(n: int, size: int = 50) -> list[dict]:
    out: list[dict] = []
    for i in range(n):
        out.append({"role": "user", "content": f"request {i} " + "u" * size})
        out.append({"role": "assistant", "content": f"answer {i} " + "a" * size})
    return out


class _Provider:
    def __init__(self, content=None, exc=None, delay=0.0):
        self.content, self.exc, self.delay, self.calls = content, exc, delay, 0

    async def infer(self, request):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc:
            raise self.exc
        return SimpleNamespace(content=self.content)


GOOD = "- User is refactoring auth.py\n- Decided to keep the session cookie\n- Tests pass"


def test_model_summary_replaces_head_and_keeps_tail():
    conv = _conv(10)
    tail = conv[-c.KEEP_TAIL :]
    same_list = conv
    result = asyncio.run(c.compact_conversation(conv, _Provider(GOOD), "m"))
    assert result.method == "model"
    assert conv is same_list  # mutated in place
    assert conv[0]["role"] == "system" and conv[0]["content"].startswith(c.SUMMARY_TAG)
    assert "refactoring auth.py" in conv[0]["content"]
    assert conv[1:] == tail
    assert result.after_tokens < result.before_tokens
    assert result.compacted == 20 - c.KEEP_TAIL


@pytest.mark.parametrize(
    "provider",
    [
        _Provider(exc=ConnectionError("down")),
        _Provider(content=""),
        _Provider(content="I cannot help with that request, sorry about it at all."),
        _Provider(content=None),
    ],
)
def test_bad_model_output_falls_back_to_digest(provider):
    conv = _conv(8)
    result = asyncio.run(c.compact_conversation(conv, provider, "m"))
    assert result.method == "extractive"
    assert "User asked: request 0" in conv[0]["content"]


def test_timeout_falls_back():
    conv = _conv(8)
    result = asyncio.run(c.compact_conversation(conv, _Provider(GOOD, delay=5), "m", timeout=0.05))
    assert result.method == "extractive"


def test_no_provider_uses_digest():
    conv = _conv(8)
    result = asyncio.run(c.compact_conversation(conv))
    assert result.method == "extractive"
    assert len(conv) == c.KEEP_TAIL + 1


def test_short_conversation_is_left_alone():
    conv = _conv(3)  # 6 messages == KEEP_TAIL
    before = list(conv)
    result = asyncio.run(c.compact_conversation(conv, _Provider(GOOD), "m"))
    assert not result.changed
    assert conv == before


def test_cancel_during_summary_leaves_conversation_intact():
    conv = _conv(8)
    before = list(conv)

    async def go():
        task = asyncio.create_task(c.compact_conversation(conv, _Provider(GOOD, delay=5), "m"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert conv == before


def test_repeated_compaction_folds_previous_summary():
    conv = _conv(8)
    asyncio.run(c.compact_conversation(conv))
    conv.extend(_conv(6))
    asyncio.run(c.compact_conversation(conv))
    assert conv[0]["content"].count(c.SUMMARY_TAG) == 1
    assert "request 0" in conv[0]["content"]


def test_digest_is_capped():
    huge = [{"role": "user", "content": "x" * 5000} for _ in range(200)]
    assert len(c.extractive_summary(huge)) < c._MAX_EXTRACT_CHARS + 100


# ── REPL glue ────────────────────────────────────────────────────────────────


class _Console:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *args, **_kw):
        self.lines.append(" ".join(str(a) for a in args))


def _repl(conv, provider=None):
    model = SimpleNamespace(model_id="m", context_length=1000)

    async def resolve():
        return (model, provider) if provider else (None, None)

    saves = []
    return SimpleNamespace(
        _conversation=conv,
        console=_Console(),
        _resolve_active_model_and_provider=resolve,
        _autosave=lambda force=False: saves.append(force),
        saves=saves,
    ), model


def test_cmd_compact_with_model():
    conv = _conv(8)
    repl, _ = _repl(conv, _Provider(GOOD))
    asyncio.run(c.cmd_compact(repl, "focus on auth"))
    assert conv[0]["content"].startswith(c.SUMMARY_TAG)
    assert repl.saves == [True]
    assert any("model summary" in line for line in repl.console.lines)


def test_cmd_compact_without_model_and_empty():
    repl, _ = _repl([])
    asyncio.run(c.cmd_compact(repl, ""))
    assert any("No conversation" in line for line in repl.console.lines)
    conv = _conv(8)
    repl, _ = _repl(conv)
    asyncio.run(c.cmd_compact(repl, ""))
    assert any("local digest" in line for line in repl.console.lines)


def test_auto_compact_triggers_over_threshold_only_once():
    conv = _conv(20, size=200)  # well over 80% of 1000 tokens
    provider = _Provider(GOOD)
    repl, model = _repl(conv, provider)
    asyncio.run(c.maybe_auto_compact(repl, model, provider))
    assert provider.calls == 1
    assert conv[0]["content"].startswith(c.SUMMARY_TAG)
    # The kept tail alone is still big, but it has not grown: no second model call.
    asyncio.run(c.maybe_auto_compact(repl, model, provider))
    assert provider.calls == 1


def test_auto_compact_below_threshold_does_nothing():
    conv = _conv(4, size=10)
    provider = _Provider(GOOD)
    repl, model = _repl(conv, provider)
    asyncio.run(c.maybe_auto_compact(repl, model, provider))
    assert provider.calls == 0


def test_auto_compact_never_raises():
    repl, model = _repl(_conv(20, size=200))
    repl._conversation = None  # garbage state
    asyncio.run(c.maybe_auto_compact(repl, model, None))  # must not raise


def test_auto_compact_uses_what_the_mode_can_send():
    """A 32K model in normal mode sends 16K at most: compact before history is dropped."""
    from velune.cli.modes import SessionMode

    conv = _conv(40, size=800)
    assert 10_000 < c.conversation_tokens(conv) < 32_768 * c.AUTO_THRESHOLD
    provider = _Provider(GOOD)
    repl, model = _repl(conv, provider)
    model.context_length = 32_768
    repl._mode_manager = SimpleNamespace(current=SessionMode.NORMAL)
    asyncio.run(c.maybe_auto_compact(repl, model, provider))
    assert provider.calls == 1


def test_summary_request_fits_a_small_window():
    requests = []

    class Recorder(_Provider):
        async def infer(self, request):
            requests.append(request)
            return await super().infer(request)

    conv = [{"role": "user", "content": f"{i} " + "word " * 390} for i in range(60)]
    asyncio.run(c.compact_conversation(conv, Recorder(GOOD), "m", window=8_192))
    prompt = requests[0].messages[0]["content"]
    assert len(prompt) / 3 + requests[0].max_tokens < 8_192
    assert "53 word" in prompt  # the newest of the summarised messages is kept
