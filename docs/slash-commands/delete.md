# /delete

*Delete an Ollama model's files from this computer.*

| | |
| --- | --- |
| **Usage** | `/delete <model-id>` |
| **Aliases** | None |
| **Category** | [Models](overview.md#models) |

## What it does

Deletes an Ollama model's files from this computer to free disk space. Velune asks first.

## Examples

```text
/delete llama3.2   # delete one model
```

## Good to know

- This cannot be undone, but you can download the model again with `/pull`.
- To hide a model and keep its files, use `/model remove <id>`.

## Related

[/pull](pull.md) · [/model](model.md)
