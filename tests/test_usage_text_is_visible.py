"""Rich reads ``[on|off]`` as a style tag and drops it, so usage text must be escaped."""

from __future__ import annotations

import io
from types import SimpleNamespace

from rich.console import Console


def _repl() -> tuple[SimpleNamespace, io.StringIO]:
    out = io.StringIO()
    container = SimpleNamespace(get_optional=lambda _n: None, get=lambda _n: None)
    repl = SimpleNamespace(
        console=Console(file=out, width=200),
        container=container,
        runtime=SimpleNamespace(config=None),
    )
    return repl, out


async def test_websearch_usage():
    from velune.cli.handlers.web import cmd_websearch

    repl, out = _repl()
    await cmd_websearch(repl, "status")
    assert "/websearch [on|off|status|" in out.getvalue()


async def test_crashreports_usage():
    from velune.cli.handlers.settings import cmd_crashreports

    repl, out = _repl()
    await cmd_crashreports(repl, "")
    assert "/crashreports [on|off]" in out.getvalue()


def test_quick_index_shows_values_not_the_evidence_behind_them():
    from velune.cli.handlers.cognition import _render_quick_summary

    repl, out = _repl()
    _render_quick_summary(
        repl, {"tech_stack": {"language": "Python", "language_claims": {"confidence": 0.5}}}
    )
    assert "Python" in out.getvalue() and "confidence" not in out.getvalue()
