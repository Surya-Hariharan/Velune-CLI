# velune provider

*Manage providers and their keys.*

## What it does

Adds and checks the services your models come from. Keys are encrypted on your computer.

## Commands

| Command | Result |
| --- | --- |
| `velune provider list` | Lists every provider and whether it is set up |
| [`velune provider add <provider-id>`](#velune-provider-add) | Saves or replaces an API key |
| [`velune provider remove <provider-id>`](#velune-provider-remove) | Deletes a saved key |
| `velune provider test <provider-id>` | Checks a key with a real request |
| `velune provider models <provider-id>` | Lists a provider's models |
| `velune provider status [provider-id]` | Checks one or all providers |
| [`velune provider inspect <provider-id>`](#velune-provider-inspect) | Shows everything about one provider |
| `velune provider default [provider-id]` | Sets or shows the default provider |
| `velune provider repair` | Repairs a damaged key file from its automatic backup |

## Examples

```bash
velune provider add anthropic    # save a key
velune provider status           # check all providers
velune provider default ollama   # set the default
```

## Good to know

- Let Velune ask for the key instead of using `--key`, which leaves it in your shell history.
- `repair` does not help when the system keyring is locked. Unlock the keyring instead.

## Options of each command

### velune provider add

| Option | Meaning |
| --- | --- |
| `--key <value>`, `-k` | The API key. Leave it out and Velune asks for it |
| `--no-validate` | Save without checking the key |

### velune provider remove

| Option | Meaning |
| --- | --- |
| `--yes`, `-y` | Do not ask |

### velune provider inspect

| Option | Meaning |
| --- | --- |
| `--no-live` | Do not contact the provider |

## Related

[velune models](models.md) · [/connect](../slash-commands/connect.md) · [Providers and models](../configuration/providers.md)
