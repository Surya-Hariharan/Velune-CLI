"""Opt-in search and fetch through the public MDN service."""

import os
from types import SimpleNamespace

import pytest

from velune.tools.web.fetch import WebFetch
from velune.tools.web.search import build_web_search


@pytest.mark.live
@pytest.mark.skipif(os.getenv("VELUNE_WEB_SEARCH_LIVE") != "1", reason="requires live MDN")
async def test_search_then_fetch_mdn():
    search = build_web_search(SimpleNamespace(web=SimpleNamespace(search="mdn")))
    assert search is not None
    results = await search.execute("fetch", max_results=5)
    url = "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API"
    assert url in results.split()
    page = await WebFetch().execute(url)
    assert "Fetch API" in page
