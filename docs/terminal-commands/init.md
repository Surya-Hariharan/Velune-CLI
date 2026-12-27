# velune init

*Prepare a project for Velune.*

```text
velune init [path] [options]
```

## What it does

Creates the project's configuration, a `.veluneignore` file and a draft `VELUNE.md`, checks your hardware and builds the code index.

## Options

| Option | Meaning |
| --- | --- |
| `--provider <value>`, `-p` | Set the default provider, such as `ollama`, `groq`, `openai` or `anthropic` |
| `--skip-hardware-check` | Skip hardware detection |
| `--no-index` | Do not build the code index |

## Examples

```bash
velune init                   # prepare the current folder
velune init --provider groq   # set the provider too
velune init --no-index        # skip the index
```

## Good to know

- This is optional. Without it, Velune still works and indexes a recognized project in the background.

## Related

[velune setup](setup.md) · [/init](../slash-commands/init.md) · [/project](../slash-commands/project.md)
