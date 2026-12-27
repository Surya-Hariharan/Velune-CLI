# Local models

*Choose a model that suits your computer, and get the most from it.*

## What size fits

`/doctor hardware` looks at your computer and suggests a size. As a rough guide:

| Memory (RAM) | Graphics | Models that suit it |
| --- | --- | --- |
| Under 8 GB | Any | None. Use a cloud provider |
| 8 GB | Built in | About 3B |
| 16 GB | Built in | 3B runs well, 7B slowly |
| 16 GB | 6 GB or more | 7B |
| 32 GB | 12 GB or more | 13B |
| 64 GB | 24 GB or more | About 70B |
| 16 GB or more, Apple Silicon | Shared | 13B |
| 36 GB or more, Apple Silicon | Shared | About 70B |

"B" is billions of parameters: larger models are usually better and slower.

## How models use tools

Velune needs a model that can call tools, otherwise the model cannot read or change your files. It understands these formats, whatever the model is called:

| Format | Examples |
| --- | --- |
| Read by Ollama itself | qwen3.5, qwen3-coder, gemma4, ministral-3, devstral-2, gpt-oss |
| `<tool_call>` | qwen2.5, qwen2.5-coder, qwen3, hermes3, smollm2, granite4 |
| `[TOOL_CALLS]` | mistral, mistral-nemo, mistral-small, devstral |
| JSON or `<function=…>` | llama3.1, llama3.2, llama3.3 |
| `<\|tool_call\|>` | granite3.3, phi4-mini |
| `Action:` | command-r, aya-expanse |
| DeepSeek markers | deepseek-v3.1 |
| None: chat only | phi3, phi4, gemma2, gemma3, llama3, codellama, small deepseek-r1 |

With a chat-only model, paste the code you want to discuss.

In our test with small models, `qwen2.5-coder:7b`, `qwen3:4b`, `llama3.2:3b`, `granite3.3:2b` and `phi4-mini` read a file when asked. `mistral:7b` and `hermes3:3b` did not manage it.

## Context size

The context is how much a model can read at once. For Ollama, Velune picks the largest size that fits on your graphics card, from 8,192 to 131,072 tokens and never more than the model supports. Without a graphics card, or with Ollama on another computer, it uses 8,192.

To choose yourself, set `OLLAMA_CONTEXT_LENGTH` before you start Velune. `/model` shows the size in use.

## Models on an external drive

1. Run `/connect ollama` and choose *Browse for a folder or drive*, or type `/connect ollama <path>`.
2. Pick the folder that contains `manifests` and `blobs`.
3. Ollama can serve only one folder at a time. Velune offers to start it on that folder and stops it when you quit. If Ollama is already running, quit it first.

If you unplug the drive, the model stays in the list as unavailable. Plug it in and choose it again.

A single `.gguf` file, or a folder of safetensors, can be added the same way. Ollama copies it, so Velune shows the size and asks first.

## The Velune engine

Velune includes an experimental engine for LFM2 mixture-of-experts models. It reads the model files Ollama already downloaded and spreads the model over graphics memory, RAM and the drive, so a model can run that does not fit on the graphics card. `/connect velune-engine` shows the models it can run. [Platform support](../getting-started/platform-support.md#bundled-rust-engine) lists the systems it works on.

With the bundled engine, Velune currently refuses to switch to other mixture-of-experts models from Ollama, such as `qwen3:30b`. To keep all of them on Ollama, turn the engine off in `velune.toml`:

```toml
[providers]
moe_engine = false
```

## Related

[/model](../slash-commands/model.md) · [/doctor](../slash-commands/doctor.md) · [velune models](../terminal-commands/models.md) · [Providers](providers.md)
