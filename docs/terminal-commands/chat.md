# velune chat

*Open the interactive session.*

```text
velune chat [options]
```

## What it does

Opens the same session as plain `velune`. Use it when you want to resume a certain session or prefer plain output.

## Options

| Option | Meaning |
| --- | --- |
| `--session <value>`, `-s` | Resume the session with this id |
| `--plain` | Ordinary scrolling output instead of the full-screen view |

## Examples

```bash
velune chat                  # open a session
velune chat --session 3f2a   # resume a saved one
velune chat --plain          # ordinary scrolling output
```

## Good to know

- Find session ids with `velune session list`.

## Related

[velune session](session.md) · [Your first session](../getting-started/first-session.md)
