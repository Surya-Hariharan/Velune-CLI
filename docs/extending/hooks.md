# Hooks

*Run your own command when something happens in Velune.*

Use hooks for rules and routine, for example: "never touch the `legal` folder", or "format every file after an edit".

## Example: protect a folder

`~/.velune/hooks.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "edit_file|write_file|delete_file",
        "hooks": [
          { "type": "command", "command": "python3 /home/me/protect.py", "timeout": 5 }
        ]
      }
    ]
  }
}
```

`protect.py`:

```python
import json
import sys

event = json.load(sys.stdin)
path = str(event.get("tool_input", {}).get("file_path", ""))
if "legal/" in path.replace("\\", "/"):
    print(json.dumps({"decision": "block", "reason": "The legal folder is off limits."}))
```

The model sees the reason and can try something else.

## Events

| Event | When it runs | What it can do |
| --- | --- | --- |
| `SessionStart` | A session starts | Set the title |
| `UserPromptSubmit` | You send a prompt | Change the prompt, block it |
| `PreToolUse` | Before a tool runs | Block it |
| `PostToolUse` | After a tool ran | Follow up, such as formatting a file |
| `MessageDisplay` | Before an answer is shown | Change the text |
| `Stop` | The session ends | Clean up |

`SubagentStop` is accepted in the file, but nothing triggers it yet.

## Fields

| Field | Meaning |
| --- | --- |
| `matcher` | Tool names, separated by `|`. `*` means all. Only for `PreToolUse` and `PostToolUse` |
| `command` | The command to run |
| `timeout` | Seconds before it is stopped (default 10, at most 60) |
| `if` | A tool name with a pattern, for example `execute_command(*git push*)` |
| `env` | Extra environment variables |

Use Velune's own tool names, such as `edit_file`, `write_file` and `execute_command`. [How files are changed](../safety-and-data/file-changes.md#what-the-model-can-do-with-files) lists the file tools. Three git tools have special names here: `GitPush`, `CreatePR` and `GetIssue`.

## What the command gets and returns

It receives the event as JSON on standard input. It may print JSON:

| Key | Effect |
| --- | --- |
| `"decision": "block"` and `"reason"` | Stops the tool or prompt |
| `systemMessage` | A message for you. With `UserPromptSubmit`, it goes to the model |
| `hookSpecificOutput` | An object with `transformedPrompt`, `transformedMessage` or `sessionTitle` |

If a hook fails, prints something else or takes too long, Velune ignores it and continues. So a hook that crashes does **not** protect anything.

## Where to put hooks

| Place | Works in |
| --- | --- |
| `~/.velune/hooks.json` | Every project |
| `.velune/hooks.json` | That project, once you trust it |
| `[hooks]` in the project's `velune.toml` | The same, for simple commands |

```toml
[hooks]
SessionStart = ["python3 start.py"]
```

Hooks run with your rights and without asking.

## Related

[/hooks](../slash-commands/hooks.md) · [Permissions and safety](../safety-and-data/permissions.md)
