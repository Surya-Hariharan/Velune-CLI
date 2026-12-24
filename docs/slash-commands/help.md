# /help

*Show all available commands, or search them by keyword.*

| | |
| --- | --- |
| **Usage** | `/help [--all] [query]` |
| **Aliases** | `/h`, `/?` |
| **Category** | [System](overview.md#system) |

## What it does

Lists every slash command, grouped by category. Add a word to search instead: the search looks at names, aliases, descriptions and related terms, so you do not need the exact name.

## Options

| Type | Result |
| --- | --- |
| `/help` | The commands grouped by category |
| `/help --all` | The full list with every detail |
| `/help <query>` | Only the commands that match the words you type |

## Examples

```text
/help        # browse the commands
/help git    # find everything about git
/help undo   # find a command by what it does
```

## Good to know

- Commands from your own files and plugins appear here too.
- Typing `/` opens the command palette, which searches as you type. A `▸N` mark shows how many subcommands a command has.

## Related

[/doctor](doctor.md) · [/config](config.md)
