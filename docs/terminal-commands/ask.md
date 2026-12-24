# velune ask

*Ask a question without changing anything.*

```text
velune ask [prompt] [options]
```

## What it does

Answers a question or reviews code. Nothing is written and no command is run, so it is safe in scripts.

## Options

| Option | Meaning |
| --- | --- |
| `--skill <value>` | Use this skill |
| `--permission <value>` | Use this permission profile |
| `--explain-trace` | Show the team that ran and how each agent finished |

## Examples

```bash
velune ask "how does login work?"     # ask about the project
git diff | velune ask "review this"   # send text along with the question
velune ask --explain-trace "..."      # show how each agent finished
```

## Good to know

- The piped text is added after your question. A `-` as the question makes the piped text the whole prompt.

## Related

[velune run](run.md) · [/review](../slash-commands/review.md)
