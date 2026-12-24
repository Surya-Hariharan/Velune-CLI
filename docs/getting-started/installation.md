# Installation

*Install Velune and check that it works.*

## Install

**macOS, Linux and WSL**

```bash
curl -fsSL https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.sh | sh
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.ps1 | iex
```

The installer uses [uv](https://docs.astral.sh/uv/) to put Velune in its own environment, so it cannot disturb your other Python tools. You do not need Python: uv downloads a private copy if yours is missing or too old. The installer also adds `velune` to your `PATH`.

The scripts come from this project's `main` branch, and uv's own installer comes from `astral.sh`. Read them first if you prefer.

### Other ways to install

| Tool | Command |
| --- | --- |
| uv | `uv tool install velune-cli` |
| pipx | `pipx install velune-cli` |
| pip | `python -m pip install velune-cli` |

pip installs into your current Python environment and needs Python 3.10 or newer. The others keep Velune separate, which avoids conflicts.

### Installer settings

Set these environment variables before you run the installer.

| Variable | Effect |
| --- | --- |
| `VELUNE_PACKAGE` | What to install, such as `velune-cli==0.9.13` or the path of a wheel file |
| `VELUNE_PYTHON` | The Python version to use (default: 3.12) |
| `VELUNE_NO_MODIFY_PATH=1` | Leave your `PATH` alone |
| `VELUNE_STOP_RUNNING=1` | Stop running Velune windows instead of refusing. Unsaved work in them is lost |

## Check the installation

Open a new terminal, then run:

```bash
velune --version
velune doctor
```

`velune doctor` ends with "Core installation is healthy" or a list of problems. Missing optional parts, such as an API key, do not count as problems.

## Installation problems

| Problem | What to do |
| --- | --- |
| `velune` is not found | Open a new terminal first. If that does not help: run the installer again, or `uv tool update-shell` for uv, `pipx ensurepath` for pipx, or `python -m velune doctor --fix` for pip |
| `python -m velune` works but `velune` does not | The same fix. Both start the same program, so you can keep working meanwhile |
| "No matching distribution found" | Your Python is older than 3.10. Check with `python --version`, or use the installer |
| "externally-managed-environment" | Your system protects its Python. Use the installer, uv or pipx |
| Conflicts with another package | Install with the installer, uv or pipx, which keep Velune separate |
| `where velune` prints nothing in PowerShell | `where` means something else there. Use `where.exe velune` |

## Related

[Platform support](platform-support.md) · [Your first session](first-session.md) · [Updating and removing](updating-and-removing.md)
