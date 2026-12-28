# Lifecycle commands

*How update, repair, uninstall and purge-data behave, for careful users and scripts.*

For everyday use, read [Updating and removing](../getting-started/updating-and-removing.md) instead.

## Which installations can be changed

| Installed with | `update --check` | `update`, `repair`, `uninstall` |
| --- | --- | --- |
| The installer or uv | Works | Work |
| pip, pipx | Works | Refused, with the command to use instead |
| A development copy | Works | Refused |
| Cannot be determined | Works | Refused |

The automatic update after you quit covers two more cases: pip in a virtual environment, and pip with `--user`.

## What each command does

| Command | What it does | Your data |
| --- | --- | --- |
| `velune update --check` | Asks PyPI for the newest version | Not touched |
| `velune update` or `velune upgrade` | Upgrades eligible uv tools and supported Windows pip installs | Not touched |
| `velune repair` | Installs the same version again and checks every file | Not touched |
| `velune uninstall` | Removes the program | Not touched |
| `velune purge-data` | Deletes the categories you name | Deleted |

## On Windows

Windows locks the files of a running program. So:

- `velune update` starts the update after every Velune window has closed.
- `velune repair` and `velune uninstall` show the command to run yourself once Velune is closed.

## If uv is refused

Velune does not use a `uv` that lies in or below the folder you are in, because a project could contain a fake one. Run the command from another folder.

## If something is interrupted

Velune writes down what it is about to do. If the result is unclear, it keeps that note, refuses further changes and prints what to check. Look at the installation first: `velune --version` should work, and `uv tool list` should show `velune-cli`. Then delete `lifecycle/journal.json` in Velune's [data folder](data-inventory.md#the-three-places).

## Exit codes

| Code | Status | Meaning | Anything changed? |
| --- | --- | --- | --- |
| 0 | ok | Success, and checked. Also: already up to date, or only a preview | As reported |
| 1 | error | It failed, and nothing was changed | No |
| 2 | usage | The command was typed wrongly | No |
| 3 | refused | Refused before any change | No |
| 4 | network | PyPI could not be reached | No |
| 8 | busy | Another of these commands is running, or left its note behind | No |
| 9 | uncertain | A change was started and the result is unclear or incomplete | Possibly |
| 10 | update_available | `update --check` found a new version | No |
| 130 | cancelled | You cancelled, and nothing is left half done | No |

Codes 5, 6 and 7 are reserved and never returned.

## In scripts

- After 3, 4 or 8, fix the cause and run the command again.
- After 9, stop. Do not retry by itself. Read the message first.
- Add `--json` for output that programs can read. Paths and secrets are shortened or masked.

`uninstall --yes`, and `purge-data --execute --confirm-phrase "delete my velune data"`, run without asking anyone. The phrase is public, so this is not equivalent to interactive confirmation by a person. Any script or AI agent that can run commands could use them. Do not put them in unattended jobs.

## Not fully tested

The automated tests use a stand-in for uv. `repair` and `uninstall` were tried with the real uv only on Windows.

## Related

[velune update](../terminal-commands/update.md) · [velune repair](../terminal-commands/repair.md) · [velune uninstall](../terminal-commands/uninstall.md) · [velune purge-data](../terminal-commands/purge-data.md)
