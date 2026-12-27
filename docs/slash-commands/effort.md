# /effort

*Choose speed and context depth without changing permissions.*

| | |
| --- | --- |
| **Usage** | `/effort [fast\|normal\|max\|status]` |
| **Aliases** | None |
| **Category** | [AI](overview.md#ai) |

## What it does

Decides how hard Velune works on an answer: which model it prefers and how much context it uses.

## Options

| Type | Result |
| --- | --- |
| `/effort fast` | Model with the smallest context, a local one if there is one, and up to 4,096 tokens |
| `/effort normal` | The default. Up to 16,384 tokens with a cloud model, the model's whole context with a local one |
| `/effort max` | Most capable model, its whole context and more code searched |
| `/effort status` | Show the current setting |

## Examples

```text
/effort fast     # for quick questions
/effort max      # for a hard problem
/effort normal   # back to the default
```

## Good to know

- `fast` and `max` can switch your active model and save that choice.
- With a cloud model, `max` can cost noticeably more.
- With little memory, `normal` also drops the oldest messages once the conversation passes 4,096 tokens. This applies below 16 GB, or on a 16 GB computer with less than a quarter free when Velune starts.
- What Velune may do without asking is a separate setting. Change it with `/permissions`.

## Related

[/model](model.md) · [/context](context.md) · [/permissions](permissions.md)
