# Updating and removing

*Get new versions, repair a broken install or remove Velune.*

## Updating

Velune looks for a new version at most once a day. When there is one, it asks you once: install it when you quit, skip this version or ask later.

To update yourself, close every Velune window, then:

| Installed with | Command |
| --- | --- |
| The installer or uv | `velune update`, or run the installer again |
| pipx | `pipx upgrade velune-cli` |
| pip | `python -m pip install --upgrade velune-cli` |

`velune update --check` only looks, and shows the right command for your install.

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
