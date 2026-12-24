# Privacy

*What leaves your computer, and what never does.*

Velune has no server of its own. It collects no usage data and sends nothing to its maintainers.

## What can leave your computer

| When | What is sent | To |
| --- | --- | --- |
| You use a cloud model | Your prompt, parts of your code, memories that fit the prompt, and tool results | That provider |
| You use a local server on another computer | The same | That computer |
| You use an MCP server, database or HTTP API | What the action needs | That service |
| You use `/push`, `/pr` or `/issue` | Your commits or text | Your git host |
| The model opens a web page or searches the web | The address or search words | That site or search service |
| Once a day at most | A question about the newest version | PyPI |
| You list or download models | The request | The provider or model library |

## Staying on your computer

1. Use a model from Ollama, LM Studio or another local server.
2. Leave web search off. That is the default.
3. Turn off the update check: `[update] auto = "off"`.

A turn that starts on a local model is never moved to a cloud provider, even when it fails. A local model can still use a tool that goes online, such as opening a web page. In Manual mode you are asked first.

## Memory

Turns you had with a local model are not recalled while a cloud model is active. Memories you saved yourself are sent to whichever model you use.

## Secrets

Recognized passwords and keys are masked before Velune records a conversation, writes a log or shows a tool result. This finds common formats, not every secret. Do not paste secrets into a prompt.

## Usage numbers

Tokens, cost and speed are counted on your computer for `/stats` and `velune usage`. Turn this off with `[telemetry] enabled = false`. Crash reports are off, and when on they are saved only on your computer.

## Related

[Providers](../configuration/providers.md) · [Data on your computer](data-inventory.md) · [SECURITY.md](../../SECURITY.md)
