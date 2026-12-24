# Skills

*Teach a team of agents how to do one kind of work.*

A skill is a text file. It can be as short as a few instructions, or describe a whole team.

## The short way

Write instructions in a file and add it:

```text
/skills create ~/notes/house-style.md
/skills use house-style tidy up the README
```

A skill without a team runs as one agent that only reads.

## With a team

```markdown
---
name: Documentation
description: Write or update documentation for existing code
triggers: [document, docs, readme, docstring]
team: [reader, writer]
flow: "reader > writer"
lead: writer
writers: [writer]
default_permission: propose-changes
output: diff
max_agents: 3
---
Guidance for the whole team.

## reader
Read the code and list what the documentation must cover.

## writer
Write the documentation as proposed edits.
```

| Field | Meaning |
| --- | --- |
| `name`, `description` | Shown in `/skills`. The description helps Velune pick the skill |
| `triggers` | Words that suggest this skill |
| `team` | The roles. Each can have its own `## <role>` section |
| `flow` | The order. `>` means "then", `,` means "at the same time" |
| `lead` | Who writes the result. Always works last |
| `writers` | Who may change files |
| `default_permission` | The [permission profile](../user-guide/agent-teams.md#the-permission-profiles) used unless you name one |
| `output` | What the team delivers, such as `diff` |
| `max_agents` | The most agents (5 at most) |

`/skills view coding` shows how a built-in skill is written.

## Your own permission profiles

A profile is a Markdown file in `~/.velune/permissions/`. Start from a built-in one: `/skills view read-only`.

A profile can limit a team but never give it more than your execution mode allows.

## Where they are saved

Yours are in `~/.velune/skills/<name>/SKILL.md`. A trusted project can have its own in `.velune/skills/`. Built-in names cannot be replaced.

## Related

[/skills](../slash-commands/skills.md) · [Working with agent teams](../user-guide/agent-teams.md)
