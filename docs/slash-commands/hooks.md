# /hooks

*List active lifecycle hooks and their config.*

| | |
| --- | --- |
| **Usage** | `/hooks` |
| **Aliases** | None |
| **Category** | [Tools](overview.md#tools) |

## What it does

Lists the hooks that are active. A hook is a command of yours that runs when something happens, such as before a tool is used.

## Examples

```text
/hooks   # see active hooks
```

## Good to know

- Hooks live in `.velune/hooks.json` in a project, or `~/.velune/hooks.json` for every project.
- Project hooks load only in folders you trust.

## Related

[/plugin](plugin.md) · [Writing hooks](../extending/hooks.md)
