# Configuration

*Connect models and change Velune's settings.*

| Page | What it covers |
| --- | --- |
| [Providers](providers.md) | Every provider, API keys, and where your prompts go |
| [Local models](local-models.md) | Which size suits your computer, external drives, context size |
| [Configuration file](configuration-file.md) | `velune.toml`, with every common setting |
| [Environment variables](environment-variables.md) | Settings outside the file |
| [`velune.example.toml`](velune.example.toml) | A commented file to copy from |

## The quickest way

| Task | Command |
| --- | --- |
| Set up a provider | `velune setup`, or `/connect` in a session |
| Choose a model | `/model` |
| See your settings | `velune config show` |
| Change one | `velune config set <key> <value>` |
