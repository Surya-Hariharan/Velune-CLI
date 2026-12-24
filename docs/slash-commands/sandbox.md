# /sandbox

*Show current sandbox type and status (subprocess or Docker).*

| | |
| --- | --- |
| **Usage** | `/sandbox` |
| **Aliases** | `/sb` |
| **Category** | [Git](overview.md#git) |

## What it does

Shows how commands are run: directly on your computer, or inside a Docker container. It also shows whether Docker is available. It only shows this.

## Examples

```text
/sandbox   # see the current setting
```

## Good to know

- To run commands in Docker, set `docker_sandbox = true` under `[execution]` in `velune.toml`.
- Without Docker, commands run as your user. Velune limits which programs may run, but this is not full isolation.

## Related

[/config](config.md) · [/manual](manual.md) · [Permissions and safety](../safety-and-data/permissions.md)
