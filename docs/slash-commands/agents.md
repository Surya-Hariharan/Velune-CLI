# /agents

*Inspect agent teams and their execution order.*

| | |
| --- | --- |
| **Usage** | `/agents [skill]` |
| **Aliases** | None |
| **Category** | [AI](overview.md#ai) |

## What it does

Shows the agents of each skill: which work at the same time and which wait for others. Name a skill to see its team in detail. This only shows teams. It does not start one.

## Examples

```text
/agents          # every team
/agents coding   # one team
```

## Good to know

- Start a team with `/skills use coding <task>`.

## Related

[/skills](skills.md) · [/tasks](tasks.md) · [Agent teams](../user-guide/agent-teams.md)
