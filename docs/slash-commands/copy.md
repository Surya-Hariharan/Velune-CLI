# /copy

*Copy the last response or its last code block.*

| | |
| --- | --- |
| **Usage** | `/copy [code]` |
| **Aliases** | None |
| **Category** | [System](overview.md#system) |

## What it does

Copies the last answer to the clipboard, or only the last code block in it.

## Examples

```text
/copy        # the whole answer
/copy code   # only its last code block
```

## Good to know

- The terminal must allow programs to write to the clipboard (OSC 52). Some terminals block this.

## Related

[/export](export.md) · [Interface and shortcuts](../user-guide/interface-and-shortcuts.md)
