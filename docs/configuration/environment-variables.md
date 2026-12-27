# Environment variables

*Settings that live outside `velune.toml`.*

## Any setting

Every setting in `velune.toml` also has a variable: `VELUNE_`, then the section, two underscores and the name.

```bash
VELUNE_EXECUTION__MODE=plan velune
```

A value in `velune.toml` wins over the variable. Velune also reads these variables from a `.env` file in the current folder, if you trust that folder.

## Provider keys

| Provider | Variable |
| --- | --- |
| Anthropic | `ANTHROPIC_API_KEY` |
| Cohere | `COHERE_API_KEY` |
| DeepSeek | `DEEPSEEK_API_KEY` |
| Fireworks AI | `FIREWORKS_API_KEY` |
| Google | `GOOGLE_API_KEY` |
| Groq | `GROQ_API_KEY` |
| Hugging Face | `HF_TOKEN` |
| Meta | `LLAMA_API_KEY` |
| Mistral | `MISTRAL_API_KEY` |
| NVIDIA NIM | `NVIDIA_API_KEY` or `NGC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| Together AI | `TOGETHER_API_KEY` |
| xAI | `XAI_API_KEY` |

A key saved in Velune is used first, unless you set `VELUNE_PREFER_ENV_KEYS=1`.

## Other services

| Variable | Used for |
| --- | --- |
| `OLLAMA_HOST` | Ollama on another address |
| `OLLAMA_MODELS` | The folder Ollama keeps its models in |
| `OLLAMA_CONTEXT_LENGTH` | A fixed context size for Ollama models |
| `BRAVE_API_KEY` | Web search with Brave |
| `VELUNE_GITHUB_TOKEN` | `/skills git pr` and `/skills git issue` on GitHub |
| `VELUNE_GITLAB_TOKEN`, `VELUNE_GITLAB_URL` | The same on GitLab |
| `MCP_SERVERS_JSON` | MCP servers, as JSON |

## Velune itself

| Variable | Effect |
| --- | --- |
| `VELUNE_MASTER_PASSPHRASE` | Protects saved keys where the system has no password store |
| `VELUNE_PREFER_ENV_KEYS=1` | Use keys from variables before saved ones |
| `VELUNE_NO_UPDATE_CHECK=1` | Never look for updates |
| `VELUNE_EXTRA_ENDPOINTS` | More addresses to search for OpenAI-compatible servers |
| `VELUNE_DATA_HOME` | Another folder for Velune's data |
| `VELUNE_REDUCED_MOTION=1` | No animations |
| `NO_COLOR` | No colors |
| `VELUNE_SKIP_LANCEDB=1`, `VELUNE_SKIP_QDRANT=1` | Turn off search by meaning |
| `VELUNE_PROFILE_STARTUP=1` | Show how long each part of the start takes |
| `VELUNE_NATIVE_ENGINE` | The full path of a `velune-engine` program to use instead of the bundled one |
| `VELUNE_NATIVE_MODEL` | The full path of one more LFM2 MoE `.gguf` file for the Velune engine |
| `VELUNE_ENGINE_DIR` | The folder of a separately installed Velune engine server. With this set, the bundled engine is not used |

## Two to be careful with

| Variable | Effect |
| --- | --- |
| `VELUNE_TRUST_ALL=1` | Trusts every folder, so any project can load its own hooks and servers. Only for throwaway machines |
| `VELUNE_MCP_ALLOW_MUTATIONS=1` | Lets programs connected to `velune mcp serve` change files and run commands |

The installer has its own variables. See [Installation](../getting-started/installation.md#installer-settings).

## Related

[Configuration file](configuration-file.md) · [Providers](providers.md)
