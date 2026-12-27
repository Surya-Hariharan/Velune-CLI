# Troubleshooting

*What to check when something is wrong.*

Start with `/doctor`, or `velune doctor` in the terminal. It checks the installation, providers and settings, and says what to fix.

## Common problems

| Problem | What to do |
| --- | --- |
| `velune` is not found | See [Installation problems](../getting-started/installation.md#installation-problems) |
| A model is not listed | Check that its server runs, then open `/connect` and pick the provider |
| A model is marked unavailable | `/model status` gives the reason, such as a stopped server or an unplugged drive |
| "The key was rejected" | Save a new key with `velune provider add <id>` |
| Answers are slow | Use a smaller model, or `/effort fast`. `/doctor hardware` shows what suits your computer |
| The model only talks about changing files | It may not support tools. See [Local models](../configuration/local-models.md#how-models-use-tools) |
| The model forgets what you said | `/context` shows whether the conversation is too long |
| Velune looks at the wrong files | Run `/project index standard`, or name the file with `@path` |
| A project's settings, MCP servers or hooks are ignored | The folder is not trusted. Run `velune trust add` in it, then restart Velune |
| The screen looks wrong | Press Ctrl+L, or start with `velune --plain` |
| The session ended suddenly | Run `velune recover` in the terminal |

## When a provider fails

If a provider cannot be reached, refuses the key or is over its limit, Velune can continue the turn on another provider you set up. It prints "Falling back to" and the name.

- A turn that started on a local model only moves to another local model. It never moves to the cloud.
- A turn that already changed something is not moved.

## See what happened

| Command | Shows |
| --- | --- |
| `/doctor trace` | Recent events in this project |
| `velune logs --follow` | Events as they happen |
| `velune logs --type permission` | What was allowed or refused |
| `velune project status --freshness` | How fresh the index is |

## Report a problem

1. Run `velune doctor --json`. It shortens your home folder to `~`, but read it before you share it.
2. [Open an issue](https://github.com/Surya-Hariharan/Velune-CLI/issues/new/choose) and add the output.

Report security problems [privately](https://github.com/Surya-Hariharan/Velune-CLI/security/advisories/new), never in a public issue.

## Related

[velune doctor](../terminal-commands/doctor.md) · [Backup and recovery](../safety-and-data/backup-and-recovery.md)
