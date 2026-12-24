# /pull

*Download an Ollama model interactively.*

| | |
| --- | --- |
| **Usage** | `/pull [model-id]` |
| **Aliases** | `/download`, `/get` |
| **Category** | [Models](overview.md#models) |

## What it does

Downloads a model with Ollama. With nothing after it, the command shows models to choose from.

## Examples

```text
/pull            # choose from a list
/pull llama3.2   # download one by name
```

## Good to know

- Ollama must be running.
- Models take from 1 GB to tens of GB of disk space. `/rig` shows what suits your computer.

## Related

[/delete](delete.md) · [/model](model.md) · [/rig](rig.md)
