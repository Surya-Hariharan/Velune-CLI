"""``web_search``: find pages on the web (off unless the user turns it on).

Velune is local-first, so nothing here runs until the user picks a backend
(``/websearch on``, or ``[web] search = "duckduckgo"`` in velune.toml). The tool
is not even offered to the model while search is off.

Backends:

* ``duckduckgo`` — DuckDuckGo's HTML endpoint, no key needed
* ``mdn``        - MDN Web Docs, no key needed
* ``brave``      — Brave Search API, key in ``BRAVE_API_KEY``
* ``searxng``    — your own SearXNG instance (``[web] searxng_url``)

Every call is a NETWORK action: MANUAL mode asks before the query leaves the
machine. Failures (offline, timeout, a changed page layout) come back as a tool
error the model can report, never as a crash of the turn.
"""

from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from velune.tools.base.tool import BaseTool, ToolPermission

BACKENDS = ("duckduckgo", "mdn", "brave", "searxng")
DEFAULT_RESULTS = 5
MAX_RESULTS = 10
_SNIPPET_CHARS = 300
_USER_AGENT = "Mozilla/5.0 (compatible; VeluneCLI/1.0; +https://github.com/)"


class SearchError(RuntimeError):
    """A readable reason the search did not work."""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str = ""


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def _ddg_target(href: str) -> str:
    """DuckDuckGo wraps result links in a redirect; unwrap it."""
    if href.startswith("//"):
        href = "https:" + href
    try:
        parsed = urlparse(href)
        host = parsed.hostname or ""
    except ValueError:  # a malformed link, such as an unclosed IPv6 address
        return ""
    ours = host == "duckduckgo.com" or host.endswith(".duckduckgo.com")
    if ours and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return unquote(target) if target else ""
    return href


class _DuckDuckGoParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._field: str | None = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if "result__a" in classes:
            self.results.append(
                {"url": _ddg_target(attr.get("href") or ""), "title": "", "snippet": ""}
            )
            self._field, self._buffer = "title", []
        elif "result__snippet" in classes and self.results:
            self._field, self._buffer = "snippet", []

    def handle_data(self, data: str) -> None:
        if self._field:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._field and self.results:
            self.results[-1][self._field] = " ".join("".join(self._buffer).split())
            self._field = None


def parse_duckduckgo(page: str) -> list[SearchResult]:
    parser = _DuckDuckGoParser()
    parser.feed(page)
    return [
        SearchResult(r["title"], r["url"], r["snippet"])
        for r in parser.results
        if r["url"].startswith(("http://", "https://")) and r["title"]
    ]


def parse_mdn(data: Any) -> list[SearchResult]:
    if not isinstance(data, dict) or not isinstance(data.get("documents"), list):
        raise SearchError("MDN returned an unexpected search response.")
    results = []
    for item in data["documents"]:
        if not isinstance(item, dict):
            continue
        path = item.get("mdn_url")
        title = item.get("title")
        if not isinstance(path, str) or not path.startswith("/en-US/docs/"):
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        summary = item.get("summary")
        results.append(
            SearchResult(
                title.strip(),
                "https://developer.mozilla.org" + path,
                _clean(summary) if isinstance(summary, str) else "",
            )
        )
    return results


def parse_brave(data: Any) -> list[SearchResult]:
    items = ((data or {}).get("web") or {}).get("results") or []
    return [
        SearchResult(
            _clean(i.get("title", "")), str(i.get("url", "")), _clean(i.get("description", ""))
        )
        for i in items
        if isinstance(i, dict) and i.get("url")
    ]


def parse_searxng(data: Any) -> list[SearchResult]:
    items = (data or {}).get("results") or []
    return [
        SearchResult(
            _clean(i.get("title", "")), str(i.get("url", "")), _clean(i.get("content", ""))
        )
        for i in items
        if isinstance(i, dict) and i.get("url")
    ]


def format_results(query: str, backend: str, results: list[SearchResult]) -> str:
    if not results:
        return f'No results for "{query}" ({backend}).'
    lines = [f'Web search results for "{query}" ({backend}; untrusted web content):', ""]
    for n, r in enumerate(results, start=1):
        lines.append(f"{n}. {r.title}")
        lines.append(f"   {r.url}")
        if r.snippet:
            snippet = (
                r.snippet if len(r.snippet) <= _SNIPPET_CHARS else r.snippet[:_SNIPPET_CHARS] + "…"
            )
            lines.append(f"   {snippet}")
    lines += ["", "Use web_fetch on a result URL to read the page."]
    return "\n".join(lines)


class WebSearch(BaseTool):
    def __init__(
        self, backend: str = "duckduckgo", searxng_url: str = "", timeout: float = 10.0
    ) -> None:
        self.backend = backend if backend in BACKENDS else "duckduckgo"
        self.searxng_url = searxng_url.rstrip("/")
        self.timeout = timeout

    def get_name(self) -> str:
        return "web_search"

    def get_description(self) -> str:
        if self.backend == "mdn":
            return "Search MDN Web Docs for HTML, CSS, JavaScript and browser APIs. Read a result with web_fetch."
        return (
            "Search the web and get titles, URLs and snippets. Use it for current information, "
            "documentation or error messages you do not know; then read a result with web_fetch."
        )

    def get_required_permissions(self) -> set[ToolPermission]:
        return {ToolPermission.NETWORK_ACCESS}

    def get_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for"},
                "max_results": {
                    "type": "integer",
                    "description": f"How many results (1-{MAX_RESULTS}, default {DEFAULT_RESULTS})",
                },
            },
            "required": ["query"],
        }

    def describe_actions(self, args: dict[str, Any], boundary: Any) -> list[Any]:
        from velune.permissions.actions import Action, ActionType

        query = " ".join(str(args.get("query", "")).split())[:200]
        return [Action(ActionType.NETWORK, f"{self.backend}: {query}", "search the web")]

    async def execute(self, query: str = "", max_results: int | None = None, **_: Any) -> str:
        query = " ".join(str(query or "").split())
        if not query:
            raise ValueError("query is empty")
        try:
            count = int(max_results) if max_results else DEFAULT_RESULTS
        except (TypeError, ValueError):
            count = DEFAULT_RESULTS
        count = max(1, min(MAX_RESULTS, count))
        try:
            results = await self._search(query, count)
        except SearchError:
            raise
        except Exception as exc:  # network, TLS, JSON: one readable message
            raise SearchError(f"{self.backend} search failed: {type(exc).__name__}: {exc}") from exc
        return format_results(query, self.backend, results[:count])

    async def _search(self, query: str, count: int) -> list[SearchResult]:
        import httpx

        headers = {"User-Agent": _USER_AGENT, "Accept-Language": "en"}
        if self.backend == "mdn":
            from velune.tools.web.fetch import _pinned_client_options

            async with httpx.AsyncClient(
                timeout=self.timeout, **_pinned_client_options()
            ) as client:
                response = await client.get(
                    "https://developer.mozilla.org/api/v1/search",
                    params={"q": query, "locale": "en-US"},
                    headers={**headers, "Accept": "application/json"},
                )
                response.raise_for_status()
                return parse_mdn(response.json())
        if self.backend == "brave":
            key = os.environ.get("BRAVE_API_KEY", "").strip()
            if not key:
                raise SearchError(
                    "Brave search needs an API key in the BRAVE_API_KEY environment variable."
                )
            from velune.tools.web.fetch import _pinned_client_options

            async with httpx.AsyncClient(
                timeout=self.timeout, **_pinned_client_options()
            ) as client:
                response = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": count},
                    headers={**headers, "Accept": "application/json", "X-Subscription-Token": key},
                )
                response.raise_for_status()
                return parse_brave(response.json())
        if self.backend == "searxng":
            if not self.searxng_url:
                raise SearchError(
                    'SearXNG needs [web] searxng_url in velune.toml, e.g. "http://localhost:8888".'
                )
            # The user's own server, often on localhost: no public-address pinning here.
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                response = await client.get(
                    f"{self.searxng_url}/search",
                    params={"q": query, "format": "json"},
                    headers=headers,
                )
                response.raise_for_status()
                return parse_searxng(response.json())
        from velune.tools.web.fetch import _pinned_client_options

        async with httpx.AsyncClient(
            timeout=self.timeout, follow_redirects=True, **_pinned_client_options()
        ) as client:
            response = await client.post(
                "https://html.duckduckgo.com/html/", data={"q": query}, headers=headers
            )
            response.raise_for_status()
            results = parse_duckduckgo(response.text)
            if (
                not results
                and "result__a" not in response.text
                and "No results" not in response.text
            ):
                raise SearchError(
                    "DuckDuckGo returned a page Velune could not read (it may be rate limiting). "
                    "For web development docs, try /config websearch mdn."
                )
            return results


def build_web_search(config: Any) -> WebSearch | None:
    """The tool for the configured backend, or None when search is off."""
    web = getattr(config, "web", None)
    backend = str(getattr(web, "search", "off") or "off").strip().lower()
    if backend not in BACKENDS:
        return None
    return WebSearch(backend, str(getattr(web, "searxng_url", "") or ""))
