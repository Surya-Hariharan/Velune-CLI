# velune session

*Find and manage saved conversations.*

## What it does

Works with the conversations Velune saved. Commands act on the current project unless you say otherwise.

## Commands

| Command | Result |
| --- | --- |
| [`velune session list`](#velune-session-list) | Lists saved sessions |
| [`velune session delete <session-id>`](#velune-session-delete) | Deletes a session |
| `velune session resume [session-id]` | Continues a session, or the newest one |
| [`velune session show <session-id>`](#velune-session-show) | Shows details and the last turns |
| `velune session import <path>` | Adds a conversation from a JSON file |
| [`velune session rename <session-id> <title>`](#velune-session-rename) | Gives a session a new title |
| [`velune session search <query>`](#velune-session-search) | Finds sessions by what was said in them |
| [`velune session archive <session-id>`](#velune-session-archive) | Hides a session without deleting it |
| [`velune session unarchive <session-id>`](#velune-session-unarchive) | Brings an archived session back |
| [`velune session export <session-id>`](#velune-session-export) | Writes a session as Markdown |

## Examples

```bash
velune session list --all                # sessions of every project
velune session resume                    # continue the newest
velune session export 3f2a -o notes.md   # save as Markdown
```

## Good to know

- Deleting cannot be undone. Archive a session if you only want it out of the list.

## Options of each command

### velune session list

| Option | Meaning |
| --- | --- |
| `--all`, `-a` | Show sessions of every project |
| `--limit <value>`, `-n` | Show at most this many (default: `20`) |
| `--archived` | Show only archived sessions |

### velune session delete

| Option | Meaning |
| --- | --- |
| `--yes`, `-y` | Do not ask |
| `--any-workspace` | Also accept a session from another project |

### velune session show

| Option | Meaning |
| --- | --- |
| `--turns <value>`, `-n` | How many of the last turns to show (default: `6`) |
| `--any-workspace` | Also accept a session from another project |

### velune session rename

| Option | Meaning |
| --- | --- |
| `--any-workspace` | Also accept a session from another project |

### velune session search

| Option | Meaning |
| --- | --- |
| `--all`, `-a` | Search every project |
| `--limit <value>`, `-n` | Show at most this many (default: `20`) |

### velune session archive

| Option | Meaning |
| --- | --- |
| `--any-workspace` | Also accept a session from another project |

### velune session unarchive

| Option | Meaning |
| --- | --- |
| `--any-workspace` | Also accept a session from another project |

### velune session export

| Option | Meaning |
| --- | --- |
| `--output <value>`, `-o` | The file to write. Without it, the text is printed |
| `--any-workspace` | Also accept a session from another project |

## Related

[velune recover](recover.md) · [/resume](../slash-commands/resume.md)
