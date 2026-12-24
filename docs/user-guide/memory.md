# Memory

*What Velune remembers between sessions, and how to control it.*

Everything here is stored on your computer.

## What is remembered

| Kind | Where it comes from | When it is used |
| --- | --- | --- |
| Project memories | You save them, or the model does | When a prompt is about them |
| Personal memories | You save them with `--user` | In every project |
| Pinned memories | You add `--pin` | With every message |
| Past sessions | Your turns are recorded per project | When a prompt is about them |

Passwords and keys that Velune recognizes are masked before anything is recorded.

## Save something

```text
/memory add Run the tests with make test
/memory add --user --pin Answer in British English
```

Rules that your whole team should follow belong in [`VELUNE.md`](projects-and-indexing.md#project-instructions), which you can commit.

## What the model saves

The model may note short facts about the project, up to 3 per turn and 200 per project. You see each one, with the command that removes it. `/memory auto off` stops this.

## Find, change and delete

| Task | Command |
| --- | --- |
| See everything | `/memory` |
| Search | `/memory search <words>` |
| Delete one | `/memory forget <id>` |
| Delete what the model saved | `/memory forget auto` |
| Delete old recorded turns | `/memory forget history --older-than 90` |

Saved conversations are separate files. Delete those with `velune session delete <id>`.

## Memory and cloud models

While a cloud model is active, Velune does not recall turns you had with a local model. Memories you saved are sent to whichever model you use, so do not save anything you would not send to your provider.

## Long conversations

A model can only read a limited amount at once. This is its context window.

- `/context` shows how full it is.
- `/compact` replaces older messages with a summary and keeps the last 6.
- At 80% Velune does this by itself.
- `/new` starts over.

If an answer ignores something you said earlier, check `/context` first, then `/memory search`.

## Search by meaning

Memories are found by their words. With the [`rag` extra](../getting-started/optional-extras.md) and Ollama running `nomic-embed-text`, they are also found by meaning.

## Related

[/memory](../slash-commands/memory.md) · [/compact](../slash-commands/compact.md) · [/context](../slash-commands/context.md)
