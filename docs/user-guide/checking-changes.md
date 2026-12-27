# Checking and undoing changes

*See what Velune changed, have it reviewed and take it back.*

## See the changes

| Command | Shows |
| --- | --- |
| `/diff` | Changes that are not staged or committed |
| `!git status` | All changed and new files |
| `/usage` | How many tools and tokens the conversation used |

In Manual mode you approved each change, but when Velune asks about several related changes at once it lists the files and not the changed lines. Look at `/diff` after those. In Auto mode, always look.

## Have them reviewed

`/review` asks a team of agents to look for bugs and security problems. It changes nothing.

```text
/review                          # uncommitted changes
/review main                     # everything on this branch
/review src/ -- error handling   # one folder, one topic
```

## Undo them

`/rewind` undoes the file changes of the last turn.

- A file you changed yourself after that turn is left alone, and Velune tells you.
- Only the last turn can be undone, and only in the same session.
- Files and folders larger than 20 MB are not kept, so deleting them cannot be undone.
- The effects of commands are not undone.

For anything older, use git. Commit before large tasks.

## Run something yourself

`!pytest -q` runs a command in the project. The model sees the output with your next message, so you can continue with "fix the failing test".

## Share the work

```text
/skills git push
/skills git pr "Add input validation"
```

Commit first, for example with `!git commit -am "Add input validation"`.

## Related

[/diff](../slash-commands/diff.md) · [/review](../slash-commands/review.md) · [/rewind](../slash-commands/rewind.md) · [How files are changed](../safety-and-data/file-changes.md)
