# /websearch

*Let the model search the web (off by default; asks before each query in MANUAL).*

| | |
| --- | --- |
| **Usage** | `/websearch [on\|off\|status\|duckduckgo\|brave\|searxng]` |
| **Aliases** | `/web` |
| **Category** | [Settings](overview.md#settings) |

## What it does

Lets the model search the web. It is off by default. In Manual mode, Velune asks before each search.

## Options

| Type | Result |
| --- | --- |
| `/websearch on` | Turn web search on (DuckDuckGo unless you picked another) |
| `/websearch off` | Turn web search off |
| `/websearch status` | Show whether web search is on |
| `/websearch duckduckgo` | Use DuckDuckGo (no key) |
| `/websearch brave` | Use Brave Search (needs BRAVE_API_KEY) |
| `/websearch searxng` | Use your own SearXNG server |

## Examples

```text
/websearch on      # turn it on with DuckDuckGo
/websearch brave   # use Brave Search
/websearch off     # turn it off
```

## Good to know

- Your search words are sent to the search service.
- Brave needs a key in the `BRAVE_API_KEY` environment variable.
- SearXNG needs your server's address in `velune.toml`: `[web] searxng_url`.

## Related

[/config](config.md) · [Configuration file](../configuration/configuration-file.md)
