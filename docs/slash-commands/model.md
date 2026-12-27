# /model

*Select, download or remove models.*

| | |
| --- | --- |
| **Usage** | `/model [model-id\|use <id>\|list\|status\|remove <id>\|pull <id>\|delete <id>]` |
| **Aliases** | `/m` |
| **Category** | [Models](overview.md#models) |

## What it does

Switches the model that answers you, and shows or removes models. With nothing after it, the command opens a list you can search.

## Options

| Type | Result |
| --- | --- |
| `/model use <model-id>` | Switch to a model by id |
| `/model list` | List every model you can use |
| `/model status` | Show the active model and whether it is ready |
| `/model remove <model-id>` | Take a model off the list and keep its files |
| `/model pull [model-id]` | Download a model with Ollama. Without an id, choose from a list |
| `/model delete <model-id>` | Delete an Ollama model's files to free disk space (asks first) |

## Examples

```text
/model                 # open the list
/model use gpt-4o      # switch by id
/model status          # is the active model ready?
/model pull llama3.2   # download a model
```

## Good to know

- If two providers have the same model id, Velune shows the full names to choose from, such as `ollama/<id>`.
- Alt+Up and Alt+Down switch models from the prompt.
- To download a model, Ollama must be running. Models take from 1 GB to tens of GB. `/doctor hardware` shows what suits your computer.
- A deleted model cannot be restored, but you can download it again.
- Finding and connecting models is done with `/connect`.

## Related

[/connect](connect.md) · [/effort](effort.md) · [Local models](../configuration/local-models.md)
