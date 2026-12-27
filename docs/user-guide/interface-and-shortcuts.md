# The screen and keyboard

*What you see in a session and which keys to use.*

## The screen

The conversation is at the top, and you type at the bottom. The status bar shows the execution mode first, such as `● MANUAL`, `⏸ PLAN` or `⏵⏵ AUTO`. It can also show:

| Sign | Meaning |
| --- | --- |
| `bg:N` | N background jobs are running. See [/tasks](../slash-commands/tasks.md) |
| `alerts:N` | N alerts you have not read. See [/status](../slash-commands/status.md) |

If the full screen view does not suit your terminal, start with `velune --plain` for ordinary scrolling output.

## Keys

| Key | Result |
| --- | --- |
| Enter | Send |
| Esc then Enter, or Ctrl+J | New line. Shift+Enter also works in some terminals |
| Up, Down | Earlier and later prompts |
| Tab | Complete a command, model or file name |
| Shift+Tab | Switch between Manual, Plan and Auto |
| Alt+Up, Alt+Down | Switch model |
| Ctrl+C | Stop the answer. When nothing runs, clear what you typed |
| PageUp, PageDown | Scroll the conversation |
| Ctrl+Home, Ctrl+End | Go to the start or the end |
| Ctrl+Y | Copy the last answer |
| Ctrl+G | Copy the last code block |
| Ctrl+L | Redraw the screen |

In lists: the arrow keys move, Enter chooses and Esc closes. `/config vim on` turns on vi keys for typing.

## What you can type

| Type | Result |
| --- | --- |
| Plain words | Sent to the model |
| `/` | Opens the command palette |
| `@path` | Adds a file to your prompt |
| `!command` | Runs a command yourself |
| `# note` | Adds a note to the project's instructions |

## Appearance

[/theme](../slash-commands/theme.md) changes the colors, offers colors that are easier to tell apart and turns off animations.

If other programs draw over the screen, press Ctrl+L. Messages that would have done so are kept in `~/.velune/logs/terminal.log`, with secrets masked.

## Related

[Slash commands](../slash-commands/overview.md) · [Execution modes](execution-modes.md)
