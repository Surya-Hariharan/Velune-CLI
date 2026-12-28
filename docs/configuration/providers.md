# Providers

*Connect the services that run your models.*

A provider is a program or service that runs models. You need at least one.

## Where to get local models

| Model catalog | How to use it with Velune |
| --- | --- |
| [Ollama Library](https://ollama.com/library) | Choose a downloadable model, run `ollama pull <model>`, then use `/connect ollama`. |
| [LM Studio](https://lmstudio.ai/models) | Download a compatible model in LM Studio, load it and start the local server. Use `/connect lmstudio`. |
| [Hugging Face](https://huggingface.co/models?library=gguf) | Choose a GGUF chat model supported by your local runtime. Load it there and connect Velune to that runtime. |

For local inference, choose a model that fits [your hardware](local-models.md). The `/connect huggingface` command uses hosted inference.

## On your own computer

| Provider | Connect with | Notes |
| --- | --- | --- |
| Ollama | `/connect ollama` | Any model you downloaded |
| LM Studio | `/connect lmstudio` | Its server must be running |
| OpenAI-compatible server | `/connect openai-compat` | vLLM, LocalAI and similar. List other addresses in `VELUNE_EXTRA_ENDPOINTS` |
| llama.cpp | `/connect llamacpp` | You install `llama-cpp-python` yourself. Chat only, without tools |
| Velune engine | `/connect velune-engine` | Experimental LFM2 MoE chat using guarded CPU or GPU execution. See [platform support](../getting-started/platform-support.md) |

## In the cloud

| Provider | Connect with | Notes |
| --- | --- | --- |
| Anthropic | `/connect anthropic` | Claude models |
| Cohere | `/connect cohere` | Command models |
| DeepSeek | `/connect deepseek` | DeepSeek models |
| Fireworks AI | `/connect fireworks` | Open models |
| Google | `/connect google` | Gemini models |
| Groq | `/connect groq` | Has a free tier |
| Hugging Face | `/connect huggingface` | The token needs permission to call Inference Providers |
| Meta | `/connect meta` | Llama models |
| Mistral | `/connect mistral` | Mistral and Codestral models |
| NVIDIA NIM | `/connect nvidia` | [NVIDIA Build hosted chat](#nvidia-build-hosted-chat) |
| OpenAI | `/connect openai` | The chat models your key can use |
| OpenRouter | `/connect openrouter` | Many models with one key |
| Together AI | `/connect together` | Open models |
| xAI | `/connect xai` | Grok models |

Prices and free tiers are set by each provider.

### Working on a web project

Open Velune in the project folder. Run `/connect` with the provider name and paste your API key only into the hidden prompt. Open `/model` and select a model that supports tool calling. The cloud provider receives your prompt and any tool results included in the conversation, such as source code and API responses.

Try asking for a specific change and a way to verify it.

> Inspect the project folders, package scripts and existing styles. Update the homepage heading using the current framework. Preview the site on a free local port, check the homepage endpoint and tell me the URL and job ID.

Velune can search the workspace, read and edit files, run approved commands and check HTTP responses. In Manual mode, review the proposed changes and commands before approving them. Plan mode keeps the project read-only.

For a local preview, the model can ask the operating system for a free loopback port, start a background server and check its readiness. The port is released before startup, so another program could claim it. A successful HTTP response confirms the page was served. Inspect the layout in a browser. Ask Velune to stop the preview when finished.

For a quick overview of a data file, ask the model to use `read_file` with `structure_only=true`. It lists field names and counts for UTF-8 JSON, YAML, XML and CSV files up to 256 KiB. CSV inspection treats the first row as a header. YAML aliases and XML document types are unsupported.

### NVIDIA Build hosted chat

1. Sign in to [NVIDIA Build](https://build.nvidia.com/explore/discover). Choose a hosted chat model. Look for **Free Endpoint** if you want to try a free option. Check your account’s rate limit and the model’s terms.
2. Select **Get API Key** or open [API Keys](https://build.nvidia.com/settings/api-keys). Copy the key into Velune’s hidden prompt after running `/connect nvidia`. For automated use, supply `NVIDIA_API_KEY` through your environment. Keep the key out of chat, project files and shell history.
3. Velune lists models and requests a one-token completion to check the key. This can use quota. Open `/model`, search for the model name and select the NVIDIA result. For example, search for `nemotron-3-nano-omni` if listed.
4. Send a short text request. NVIDIA receives the prompt and any context included in the request. Hosted inference requires internet access and runs without a local NVIDIA GPU.

Velune uses NVIDIA’s hosted chat completions API. Availability and tool support vary by model. Download-only models and specialized image, speech and embedding APIs use different interfaces. If a model is missing, check **View Code** for its API identifier and endpoint. A rate-limit response (HTTP 429) means you should wait before retrying. For a self-hosted NIM server, use `/connect openai-compat`.

## Add, check and remove

| Task | Command |
| --- | --- |
| Add or replace a key | `velune provider add <id>` |
| Check one | `velune provider test <id>` |
| Check all | `velune provider status` |
| Remove a key | `velune provider remove <id>` |
| Switch one off, keep its key | `/disconnect <id>` |

If the provider cannot be reached while you add a key, the key is saved and checked again later. Only a key the provider rejects is refused.

## How keys are stored

Keys are encrypted in your user settings folder, never in `velune.toml` and never in your project. The key that unlocks them is in your system's password store. Without one, set `VELUNE_MASTER_PASSPHRASE`. If you do neither, it is in a private file next to the keys, which protects them less.

A key you saved in Velune is used before one in an environment variable. Set `VELUNE_PREFER_ENV_KEYS=1` to reverse that.

## Verify a web change

With a tool-capable model selected, connect [Playwright](../integrations/mcp.md) through `/mcp catalog` for browser checks. Try this prompt in a trusted project.

> Update the page title, heading and responsive styles. Run the project checks and fix any failures. Start a local preview, test the navigation at 390 and 1280 pixels wide, check console errors and stop the preview when done. Tell me which checks passed.

Velune can apply up to 16 ordered replacements per `edit_file` call. Review the combined diff in Manual mode. If a match fails, the call leaves that file untouched. Separate files are written independently. Failed foreground commands can include workspace-relative source locations for the model to inspect before retrying.

## Where your prompts go

- **Local providers** get your prompts at the address you set. That is this computer unless you point it elsewhere, for example with `OLLAMA_HOST`.
- **Cloud providers** receive your prompt, and the code and memories Velune adds to it. What they do with it is up to them.
- **When a provider fails,** a turn may continue on another one. A turn that began on a local model never moves to the cloud.

More in [Privacy](../safety-and-data/privacy.md).

## Change an address

```toml
[providers.openai]
base_url = "https://my-proxy.example/v1"
```

An address in a project's own `velune.toml` is used only when you trust the folder.

![Velune connects to local and cloud providers, MCP servers, databases, Docker and HTTP APIs.](../assets/velune-connect.svg)

## Related

[/connect](../slash-commands/connect.md) · [velune provider](../terminal-commands/provider.md) · [Local models](local-models.md)
