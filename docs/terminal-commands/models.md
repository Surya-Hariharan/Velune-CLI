# velune models

*Find, download and choose models.*

## What it does

Works with the models Velune can use, from local servers and cloud providers.

## Commands

| Command | Result |
| --- | --- |
| [`velune models resources`](#velune-models-resources) | Shows or saves memory limits for the Velune engine, without starting it |
| [`velune models scan`](#velune-models-scan) | Looks for models at your providers and saves the list |
| `velune models list` | Lists the saved models |
| `velune models use [model-id]` | Sets or shows the default model |
| `velune models pull [model-id]` | Downloads a model with Ollama. Without a name, lists suggestions |
| [`velune models delete <model-id>`](#velune-models-delete) | Deletes an Ollama model's files |
| `velune models benchmark [model-id]` | Tests what a model can do |
| `velune models show <model-id>` | Shows details of one model |

## Examples

```bash
velune models scan                      # find models
velune models use qwen2.5-coder:7b      # set the default
velune models pull qwen2.5-coder:7b     # download one
velune models resources --profile eco   # preview smaller memory limits
```

## Good to know

- `benchmark` calls the model, which costs money with a cloud provider.
- `resources` changes nothing unless you add `--save`.

## Options of each command

### velune models resources

| Option | Meaning |
| --- | --- |
| `--profile <value>` | Start from `eco`, `balanced` or `performance` |
| `--measure-energy`, `--no-measure-energy` | Record the graphics card's energy per token (NVIDIA) |
| `--expert-balance`, `--no-expert-balance` | Move model parts between processor and graphics card as load changes |
| `--gpu-target-percent <value>` | Aim for this much graphics card activity (NVIDIA) |
| `--gpu-busy-percent <value>` | Stop when the graphics card is busier than this three times in a row (NVIDIA) |
| `--ram-limit-mib <value>` | The most memory to use, in MiB |
| `--vram-limit-mib <value>` | The most graphics memory to use, in MiB |
| `--ram-reserve-mib <value>` | Memory to leave free, in MiB |
| `--vram-reserve-mib <value>` | Graphics memory to leave free, in MiB |
| `--idle-minutes <value>` | Unload the model after this many idle minutes |
| `--max-concurrent-requests <value>` | How many requests to serve at once |
| `--save` | Save these settings |

### velune models scan

| Option | Meaning |
| --- | --- |
| `--provider <value>`, `-p` | Look only at this provider |

### velune models delete

| Option | Meaning |
| --- | --- |
| `--yes`, `-y` | Do not ask |

## Related

[velune provider](provider.md) · [/model](../slash-commands/model.md) · [Providers and models](../configuration/providers.md)
