# Plugins

*Share commands, skills, hooks and MCP servers as one folder.*

## What a plugin looks like

```text
my-plugin/
├── .velune-plugin/
│   └── plugin.json        required
├── commands/
│   └── changelog.md       /changelog
├── skills/
│   └── house-style/
│       └── SKILL.md
├── hooks/
│   └── hooks.json
└── .mcp.json
```

Only `plugin.json` is required:

```json
{
  "name": "my-plugin",
  "version": "1.0.0",
  "description": "Our team's commands and checks"
}
```

The name may contain letters, digits, dots, hyphens and underscores.

## Install one

Copy the folder to `~/.velune/plugins/` for yourself, or to `.velune/plugins/` in a project for everyone who trusts it. Then type `/plugin reload` and `/plugin list`.

If both places have a plugin with the same name, yours is used.

## Commands

Each file in `commands/` becomes a slash command that sends its text to the model:

```markdown
---
description: Draft a changelog entry
args: [version]
aliases: [cl]
---
Write a changelog entry for version $1. Look at the commits since the last tag.
```

| In the text | Becomes |
| --- | --- |
| `$1` to `$9` | The first to ninth word you type after the command |
| `$*` | Everything you type after it |
| `${VELUNE_PLUGIN_ROOT}` | The plugin's folder |

## Skills

Each folder in `skills/` has a `SKILL.md` with `name`, `description` and `triggers`, followed by instructions. It appears in `/skills` and runs as one agent that only reads. For a skill with a team, see [Skills](skills.md).

## Hooks and MCP servers

`hooks/hooks.json` works like [your own hooks](hooks.md), but the commands get only a few environment variables. `.mcp.json` works like [a project's file](../integrations/mcp.md), and the server's name gets the plugin's name in front.

## Good to know

- A plugin can run commands on your computer. Read it before you install it.
- Links that lead out of the plugin's folder are ignored.
- `/plugin disable <name>` turns one off, with everything it added.

## Related

[/plugin](../slash-commands/plugin.md) · [Hooks](hooks.md) · [Skills](skills.md)
