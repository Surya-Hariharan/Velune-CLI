# /connect

*Connect a provider or find local models — cloud keys, Ollama, LM Studio, external drives.*

| | |
| --- | --- |
| **Usage** | `/connect [ollama\|lmstudio\|llamacpp\|velune-engine\|openai-compat\|<provider-id>] [path]` |
| **Aliases** | `/login`, `/auth` |
| **Category** | [Providers](overview.md#providers) |

## What it does

Adds a place to get models from. Pick a local provider to find models on this computer or an external drive, or a cloud provider to paste an API key.

## Options

| Type | Result |
| --- | --- |
| `/connect` | Pick a provider from a list |
| `/connect ollama [path]` | Find Ollama models. The path can be an Ollama store folder or a `.gguf` file |
| `/connect lmstudio` | Use LM Studio's running server |
| `/connect llamacpp` | Use llama.cpp |
| `/connect openai-compat` | Use any server with an OpenAI-style API, such as vLLM or LocalAI |
| `/connect velune-engine` | Run LFM2 mixture-of-experts models from your Ollama folders on the bundled [Velune engine](../getting-started/platform-support.md#bundled-rust-engine) |
| `/connect <provider-id>` | Paste a key for a cloud provider, such as `anthropic`, `openai`, `google` or `groq` |

## Examples

```text
/connect                           # choose from the list
/connect anthropic                 # add a cloud key
/connect ollama E:\Ollama\models   # use models on an external drive
```

## Good to know

- Keys are stored encrypted on your computer and never written to `velune.toml`.
- A key that cannot be checked because you are offline is saved and checked later. Only a rejected key is refused.
- Importing a `.gguf` file or a safetensors folder into Ollama copies it, so Velune shows the size and asks first.

## Related

[/disconnect](disconnect.md) · [/model](model.md) · [Providers and models](../configuration/providers.md)
