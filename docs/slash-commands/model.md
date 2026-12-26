# /model

*Select, download or remove models.*

| | |
| --- | --- |
| **Usage** | `/model [model-id\|use <id>\|list\|status\|remove <id>\|pull <id>\|delete <id>]` |
| **Aliases** | `/m` |
| **Category** | [Models](overview.md#models) |

## What it does

Use `/model pull <id>` to download a model. `/model remove <id>` removes its registry entry. `/model delete <id>` deletes installed Ollama files after confirmation.

Switches the model that answers you, and shows or removes models. With nothing after it, the command opens a list you can search.

## Options

| Type | Result |
| --- | --- |
| `/model use <model-id>` | Switch to a model by id |
| `/model list` | List every model you can use |
| `/model status` | Show the active model and whether it is ready |
| `/model remove <model-id>` | Remove a model from the list |

## Examples

```text
/model              # open the list
/model use gpt-4o   # switch by id
/model status       # is the active model ready?
```

## Good to know

- If two providers have the same model id, Velune shows the full names to choose from, such as `ollama/<id>`.
- Alt+Up and Alt+Down switch models from the prompt.
- `/model remove` only takes the model off the list. `/model delete` removes an Ollama model's files.
- Finding and connecting models is done with `/connect`.

## Related

[/connect](connect.md) · [/model pull](pull.md) · [/model delete](delete.md) · [/effort](effort.md)
