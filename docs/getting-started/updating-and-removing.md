# Updating and removing

*Get new versions, repair a broken install or remove Velune.*

## Updating

Velune looks for a new version at most once a day. When there is one, it asks you once: install it when you quit, skip this version or ask later.

Run this in your terminal. You can keep the existing installation and settings.

```sh
velune upgrade
```

`velune-cli upgrade` and `velune update` do the same thing. Use `velune upgrade --check` to preview a release.

On Windows, supported uv, pip user and pip virtual environment installs update after every Velune window closes. The next launch reports the result. On other platforms the command upgrades eligible uv tools directly.

If your version predates the alias, use `velune update`. For a manual upgrade, use the package manager that installed Velune.

| Installed with | Manual command |
| --- | --- |
| The installer or uv | `uv tool upgrade velune-cli` |
| pipx | `pipx upgrade velune-cli` |
| pip | `python -m pip install --upgrade velune-cli` |

### Turn off the check

In `velune.toml`:

```toml
[update]
auto = "off"   # or "notify" to be told without being asked
```

Setting `VELUNE_NO_UPDATE_CHECK=1` does the same. The check is one request to PyPI. It sends nothing about you or your projects.

## Repairing

If Velune stops working after an update, run `velune doctor`. It recognizes a damaged install and prints the command that fixes it. For a uv install that is usually `velune repair`.

Always close Velune before you update it by hand. On Windows, replacing a running program can delete some of its files.

## Removing

1. If you also want your data gone, run `velune purge-data` first. See [Data on your computer](../safety-and-data/data-inventory.md).
2. Remove the program:

| Installed with | Command |
| --- | --- |
| The installer or uv | `velune uninstall`. On Windows it shows the command to run after you close Velune |
| pipx | `pipx uninstall velune-cli` |
| pip | `python -m pip uninstall velune-cli` |

Removing the program keeps your settings, keys, memories and sessions.

## Related

[velune update](../terminal-commands/update.md) · [velune uninstall](../terminal-commands/uninstall.md) · [Lifecycle commands](../safety-and-data/lifecycle-commands.md)
