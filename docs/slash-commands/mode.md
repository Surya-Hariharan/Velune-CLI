# /mode

*Show or switch modes: manual | plan | auto, or fast | max | normal.*

| | |
| --- | --- |
| **Usage** | `/mode [manual\|plan\|auto\|fast\|max\|normal\|status]` |
| **Aliases** | None |
| **Category** | [AI](overview.md#ai) |

## What it does

Shows or changes two separate settings: how much Velune may do without asking, and how hard it works on an answer.

## Options

| Type | Result |
| --- | --- |
| `/mode manual` | Ask before every change |
| `/mode plan` | Write a plan first and change nothing |
| `/mode auto` | Change the project without asking |
| `/mode fast` | Smallest model, up to 4,096 tokens of context. Quick answers |
| `/mode normal` | Balanced: up to 16,384 tokens, adapted to your computer |
| `/mode max` | Largest model, up to 128,000 tokens and more code searched |
| `/mode` | Show both settings. `/mode status` does the same |

## Examples

```text
/mode        # see both settings
/mode plan   # agree on a plan first
/mode fast   # quick answers
```

## Good to know

- `fast` and `max` can switch your active model and save that choice.
- With a cloud model, `max` can cost noticeably more.
- Shift+Tab switches between Manual, Plan and Auto.

## Related

[/manual](manual.md) · [/plan](plan.md) · [/auto](auto.md) · [Execution modes](../user-guide/execution-modes.md)
