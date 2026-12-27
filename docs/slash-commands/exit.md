# /exit

*Exit the Velune session.*

| | |
| --- | --- |
| **Usage** | `/exit` |
| **Aliases** | `/quit`, `/q` |
| **Category** | [System](overview.md#system) |

## What it does

Ends the session and returns you to the terminal. A local server that Velune started for you is stopped. If you accepted an update earlier, it is installed after you quit.

## Examples

```text
/exit   # leave Velune
```

## Good to know

- In a trusted project, the next start resumes your last completed conversation when the same model is available. Use `/new` for a fresh one.

## Related

[/resume](resume.md) · [velune recover](../terminal-commands/recover.md) · [/new](new.md)
