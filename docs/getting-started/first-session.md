# Your first session

*Connect a model, ask a question and make a change.*

## 1. Get a model

You need one model. Choose where it runs.

**On your own computer.** Install [Ollama](https://ollama.com), then download a model:

```bash
ollama pull qwen2.5-coder:7b
```

Your code stays on your computer. [Local models](../configuration/local-models.md) explains which size suits your hardware.

**In the cloud.** Get an API key from a provider. Some, such as Groq, have a free tier. Your prompts and the code Velune adds to them are sent to that provider.

## 2. Open your project

```bash
cd your-project
velune init     # optional: writes settings and builds the code index
velune
```

On a fresh profile, the guide opens on your first interactive launch. The full-screen home page appears on each launch. If you skip or cancel the guide, run `velune setup` in your shell to continue or `velune setup --restart` to start from the beginning. For a cloud provider, enter your key at the masked prompt.

Velune keeps prompt history and project memory separate for each folder. Use `/resume` to pick a conversation saved in the current folder. To see sessions from other projects, run `velune session list --all` in your shell.

The first time you open a folder, Velune asks whether you trust it. Say no to projects you do not know: Velune still works, but ignores that project's own hooks and servers.

## 3. Ask something

Type in plain words:

```text
what does this project do?
where is the login handled?
```

Add a file to your question with `@`, for example `explain @src/auth.py`.

## 4. Make a change

```text
add input validation to the signup form
```

Velune reads the code and asks before it changes a file. For a single change you see the changed lines. When it wants to make several related changes, it lists the files and asks once for all of them. Nothing is written until you say yes.

## 5. Check or undo

| Type | Result |
| --- | --- |
| `/diff` | Shows what changed |
| `/rewind` | Undoes the last turn's changes |
| `/review` | Has a team of agents check your changes |

## Worth knowing on day one

| Type | Result |
| --- | --- |
| `/model` | Switch models |
| `/plan` | Agree on a plan before anything changes |
| `/help` | Find any command |
| Ctrl+C | Stop the answer |
| `/exit` | Leave. The next start continues where you stopped |

## Related

[Execution modes](../user-guide/execution-modes.md) · [Projects and indexing](../user-guide/projects-and-indexing.md) · [Slash commands](../slash-commands/overview.md)
