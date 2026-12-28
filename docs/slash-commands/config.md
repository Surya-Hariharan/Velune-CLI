# /config

*Show settings or configure Vim, web search and crash reports.*

| | |
| --- | --- |
| **Usage** | `/config [vim\|websearch\|crashreports] [value]` |
| **Aliases** | `/cfg` |
| **Category** | [Settings](overview.md#settings) |

## What it does

Shows the settings in use: project folder, provider, model, mode, theme and which configuration file was read. The bare command is read-only. With a name after it, the command changes one preference.

## Options

| Type | Result |
| --- | --- |
| `/config vim on\|off\|status` | Vi keys at the prompt. Esc goes to normal mode, `i` goes back to typing |
| `/config websearch on\|off\|status` | Web search for the model. Off by default |
| `/config websearch duckduckgo\|mdn\|brave\|searxng` | Turn web search on with this service. `on` uses DuckDuckGo unless you picked another |
| `/config crashreports on\|off` | Save a report on your computer when Velune crashes. Off by default |

## Examples

```text
/config                  # see the current settings
/config vim on           # vi keys at the prompt
/config websearch mdn    # search MDN Web Docs for HTML, CSS and JavaScript without a key
/config websearch brave  # search the web with Brave
```

## Good to know

- Your search words are sent to the search service. In Manual mode, Velune asks before each search.
- Brave needs a key in the `BRAVE_API_KEY` environment variable. SearXNG needs your server's address in `velune.toml`: `[web] searxng_url`.
- Crash reports are saved in `~/.velune/crash_reports/` with secrets masked. They are never sent.
- Change any other setting with its own command, such as `/theme` or `/effort`, or with `velune config set` in the terminal.

## Related

[/permissions](permissions.md) · [/effort](effort.md) · [/theme](theme.md) · [/model](model.md) · [Configuration file](../configuration/configuration-file.md)
