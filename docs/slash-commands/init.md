# /init

*Create VELUNE.md: project instructions Velune reads every turn.*

| | |
| --- | --- |
| **Usage** | `/init [--force]` |
| **Aliases** | None |
| **Category** | [Memory](overview.md#memory) |

## What it does

Writes a first draft of `VELUNE.md`, the file with your project's instructions: commands, conventions and things to avoid. Velune reads it on every turn.

## Options

| Type | Result |
| --- | --- |
| `/init --force` | Replace an existing VELUNE.md with a fresh draft |

## Examples

```text
/init           # create the file
/init --force   # replace the existing file with a new draft
```

## Good to know

- Type `# <note>` at the prompt to add a note to the file.
- Velune also reads `AGENTS.md`, `CLAUDE.md` and `~/.velune/VELUNE.md`.
- Read and edit the draft. It is only a starting point.

## Related

[/memory](memory.md) · [/context](context.md) · [velune init](../terminal-commands/init.md)
