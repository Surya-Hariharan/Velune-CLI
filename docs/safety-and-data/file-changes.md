# How files are changed

*What Velune does to keep your files safe.*

## What the model can do with files

| Tool | What it does |
| --- | --- |
| `read_file` | Reads a file, or some of its lines |
| `read_directory` | Lists a folder |
| `find_files` | Finds files by name |
| `grep_files` | Searches inside files |
| `edit_file` | Replaces one exact piece of text |
| `write_file` | Writes a whole file |
| `create_file` | Creates an empty file |
| `delete_file` | Deletes a file |
| `create_directory` | Creates a folder |
| `delete_directory` | Deletes a folder |
| `move_path` | Moves or renames |

Models with a small context get fewer of these. Under 4,096 tokens they get none.

### Execution modes

| Mode | Reads | Ordinary changes | High-risk changes | Outside the project |
| --- | --- | --- | --- | --- |
| Manual | allowed | asked | asked | asked |
| Plan | allowed | refused (plan files only) | refused | refused |
| Auto | allowed | allowed | asked | changes refused |

Reading something outside the project, or a secret file, asks in every mode.

## How your files are protected

| Protection | What it means |
| --- | --- |
| Exact edits | An edit must match the text exactly, in one place. Otherwise it is refused, never guessed |
| Conflicts | If you save a file while Velune works on it, its next change is refused and it reads the file again |
| All or nothing | A file is replaced in one step, so it is never left half written |
| Same format | Line endings, encoding and the last empty line stay as they were |
| Checked | Velune reads the result back to confirm it was written |
| Links | A link that leads out of the project counts as outside it |

## Undo

`/rewind` puts back the last turn's changes, including deleted and moved files. A file you changed afterwards is left alone. See [Checking and undoing changes](../user-guide/checking-changes.md#undo-them) for the limits.

## Related

[Permissions and safety](permissions.md) · [/rewind](../slash-commands/rewind.md)
