# /context

*Show context window usage for the current conversation.*

| | |
| --- | --- |
| **Usage** | `/context` |
| **Aliases** | `/ctx` |
| **Category** | [Memory](overview.md#memory) |

## What it does

Shows how much of the model's context window this conversation uses, and which instruction files are being sent.

## Examples

```text
/context   # see how full it is
```

## Good to know

- Above 85% Velune warns you. At 80% it already shortens older messages by itself.
- If the model seems to forget what you said earlier, check here first.

## Related

[/compact](compact.md) · [/memory](memory.md) · [/stats](stats.md)
