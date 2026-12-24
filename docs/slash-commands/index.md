# /index

*Index the workspace so Velune understands its code: quick, standard, or deep.*

| | |
| --- | --- |
| **Usage** | `/index [init\|quick\|standard\|deep\|status\|cancel\|rebuild]` |
| **Aliases** | `/cognition`, `/cog` |
| **Category** | [Projects](overview.md#projects) |

## What it does

Builds the map of your code that Velune uses to find relevant files: symbols, imports and how they connect. It runs on your computer and costs nothing.

Velune shows how many files it found and asks before it starts.

## Options

| Type | Result |
| --- | --- |
| `/index` | Same as `/index standard`, with a short introduction |
| `/index quick` | Reads only manifests such as `package.json`. Takes seconds |
| `/index standard` | Indexes all symbols. Right for daily work |
| `/index deep` | Symbols, imports and relationships. Slowest, best for refactors |
| `/index rebuild` | Same as `/index deep` |
| `/index status` | Shows progress and how fresh the index is |
| `/index cancel` | Stops a running index |

## Examples

```text
/index quick      # a fast first look
/index standard   # prepare for normal work
/index status     # is it up to date?
```

## Good to know

- After the first index, Velune keeps it current in the background. `[workspace] watch_files = false` turns that off.
- Files listed in `.veluneignore` are skipped.
- Unsafe locations such as your home folder or a drive root are refused.
- A model must be configured before you can index.

## Related

[/project](project.md) · [/context](context.md) · [The indexing guide](../user-guide/projects-and-indexing.md)
