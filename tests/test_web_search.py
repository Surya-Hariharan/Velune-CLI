"""web_search: parsers, off-by-default registration, failures, /websearch. No real network."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from velune.tools.web import search as ws

DDG_PAGE = """
<div class="result">
  <a rel="nofollow" class="result__a"
     href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fasyncio.html&amp;rut=x">
     asyncio &mdash; Asynchronous I/O</a>
  <a class="result__snippet" href="#">asyncio is a library to write <b>concurrent</b> code.</a>
</div>
<div class="result">
  <a class="result__a" href="https://example.org/page">Example</a>
</div>
<div class="result"><a class="result__a" href="javascript:alert(1)">bad</a></div>
"""


def test_parse_duckduckgo_unwraps_redirects_and_drops_junk():
    results = ws.parse_duckduckgo(DDG_PAGE)
    assert [r.url for r in results] == [
        "https://docs.python.org/3/library/asyncio.html",
        "https://example.org/page",
    ]
    assert results[0].title == "asyncio — Asynchronous I/O"
    assert "concurrent code" in results[0].snippet


def test_parse_brave_and_searxng():
    brave = {
        "web": {"results": [{"title": "<b>T</b>", "url": "https://a", "description": "d"}, {}]}
    }
    assert ws.parse_brave(brave) == [ws.SearchResult("T", "https://a", "d")]
    assert ws.parse_brave({}) == []
    sx = {"results": [{"title": "S", "url": "https://s", "content": "c"}, "junk"]}
    assert ws.parse_searxng(sx) == [ws.SearchResult("S", "https://s", "c")]


def test_format_results():
    text = ws.format_results("q", "duckduckgo", [ws.SearchResult("T", "https://a", "s" * 500)])
    assert text.startswith('Web search results for "q"')
    assert "1. T" in text and "…" in text and "web_fetch" in text
    assert ws.format_results("q", "brave", []) == 'No results for "q" (brave).'


@pytest.mark.parametrize("value", ["off", "", "nonsense", None])
def test_off_by_default(value):
    config = SimpleNamespace(web=SimpleNamespace(search=value, searxng_url=""))
    assert ws.build_web_search(config) is None
    assert ws.build_web_search(SimpleNamespace()) is None


def test_default_config_is_off():
    from velune.kernel.config import VeluneConfig

    assert VeluneConfig().web.search == "off"


def test_build_for_backend():
    config = SimpleNamespace(web=SimpleNamespace(search="Brave", searxng_url=""))
    assert ws.build_web_search(config).backend == "brave"


def test_network_action_asks_in_manual():
    from velune.permissions.policy import ExecutionMode, PolicyState, Verdict, authorize

    state = PolicyState()
    state.mode = ExecutionMode.MANUAL
    actions = ws.WebSearch().describe_actions({"query": "x"}, None)
    assert authorize(actions, state).verdict is Verdict.ASK


def _mock_client(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_only_duckduckgo_links_are_unwrapped():
    path = "/l/?uddg=https%3A%2F%2Fa.example%2F"
    assert ws._ddg_target("//duckduckgo.com" + path) == "https://a.example/"
    assert ws._ddg_target("https://html.duckduckgo.com" + path) == "https://a.example/"
    for host in (
        "evilduckduckgo.com",
        "duckduckgo.com.evil.example",
        "duckduckgo.com@evil.example",
    ):
        assert ws._ddg_target(f"https://{host}{path}") == f"https://{host}{path}"
    assert ws._ddg_target("https://[broken") == ""


def test_duckduckgo_end_to_end_with_mock(monkeypatch):
    _mock_client(monkeypatch, lambda request: httpx.Response(200, text=DDG_PAGE))
    out = asyncio.run(ws.WebSearch().execute(query="python asyncio", max_results=1))
    assert "1. asyncio" in out and "2." not in out


def test_network_error_is_a_readable_error(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("offline")

    _mock_client(monkeypatch, boom)
    with pytest.raises(ws.SearchError, match="duckduckgo search failed"):
        asyncio.run(ws.WebSearch().execute(query="x"))


def test_unreadable_page(monkeypatch):
    _mock_client(monkeypatch, lambda request: httpx.Response(200, text="<html>captcha</html>"))
    with pytest.raises(ws.SearchError, match="could not read"):
        asyncio.run(ws.WebSearch().execute(query="x"))


def test_mdn_search(monkeypatch):
    def handler(request):
        assert request.url.host == "developer.mozilla.org"
        assert request.url.params["q"] == "fetch & cache"
        assert request.url.params["locale"] == "en-US"
        return httpx.Response(
            200,
            json={
                "documents": [
                    {"title": "external", "mdn_url": "//example.com"},
                    {
                        "title": "Fetch API",
                        "mdn_url": "/en-US/docs/Web/API/Fetch_API",
                        "summary": "<b>Intro</b>",
                    },
                    {"title": "extra", "mdn_url": "/en-US/docs/Web"},
                ]
            },
        )

    _mock_client(monkeypatch, handler)
    tool = ws.WebSearch("mdn")
    assert "MDN" in tool.get_description()
    output = asyncio.run(tool.execute("fetch & cache", 1))
    assert "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API" in output
    assert "Intro" in output and "<b>" not in output and "extra" not in output
    assert ws.parse_mdn({"documents": []}) == []
    with pytest.raises(ws.SearchError):
        ws.parse_mdn({"error": "unavailable"})


def test_http_error(monkeypatch):
    _mock_client(monkeypatch, lambda request: httpx.Response(503, text="busy"))
    with pytest.raises(ws.SearchError):
        asyncio.run(ws.WebSearch().execute(query="x"))


def test_brave_without_key(monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    with pytest.raises(ws.SearchError, match="BRAVE_API_KEY"):
        asyncio.run(ws.WebSearch("brave").execute(query="x"))


def test_searxng_without_url():
    with pytest.raises(ws.SearchError, match="searxng_url"):
        asyncio.run(ws.WebSearch("searxng").execute(query="x"))


def test_empty_query_and_bad_count(monkeypatch):
    with pytest.raises(ValueError):
        asyncio.run(ws.WebSearch().execute(query="   "))
    _mock_client(monkeypatch, lambda request: httpx.Response(200, text=DDG_PAGE))
    out = asyncio.run(ws.WebSearch().execute(query="x", max_results="lots"))
    assert "2. Example" in out


# ── /websearch ───────────────────────────────────────────────────────────────


def test_websearch_command_toggles_registry(monkeypatch):
    from velune.cli.handlers import web
    from velune.tools.base.registry import ToolRegistry

    monkeypatch.setattr("velune.cli.handlers.settings.save_setting_to_toml", lambda *a, **k: True)
    registry = ToolRegistry()
    config = SimpleNamespace(web=SimpleNamespace(search="off", searxng_url=""))
    values = {"runtime.tool_registry": registry, "runtime.config": config}
    lines: list[str] = []
    repl = SimpleNamespace(
        container=SimpleNamespace(get=values.get),
        console=SimpleNamespace(print=lambda *a, **k: lines.append(" ".join(map(str, a)))),
    )
    asyncio.run(web.cmd_websearch(repl, "on"))
    assert config.web.search == "duckduckgo" and registry.has("web_search")
    asyncio.run(web.cmd_websearch(repl, "mdn"))
    assert registry.get("web_search").backend == "mdn"
    asyncio.run(web.cmd_websearch(repl, "brave"))
    assert registry.get("web_search").backend == "brave"
    asyncio.run(web.cmd_websearch(repl, "off"))
    assert not registry.has("web_search")
    asyncio.run(web.cmd_websearch(repl, "status"))
    assert any("off" in line for line in lines)
    asyncio.run(web.cmd_websearch(repl, "bing"))
    assert any("Unknown option" in line for line in lines)
