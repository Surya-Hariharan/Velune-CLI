# /vim

*Toggle vi key bindings in the prompt.*

| | |
| --- | --- |
| **Usage** | `/vim [on\|off\|status]` |
| **Aliases** | None |
| **Category** | [Settings](overview.md#settings) |

## What it does

Turns vi-style editing on or off at the prompt. The choice is saved.

## Options

| Type | Result |
| --- | --- |
| `/vim` | Switch to the other setting |
| `/vim on` | Use vi keys |
| `/vim off` | Use the normal keys |
| `/vim status` | Show the setting |

## Examples

```text
/vim on   # use vi keys
```

## Good to know

- Esc goes to normal mode, `i` goes back to typing.

## Related

[/theme](theme.md) · [/config](config.md)
