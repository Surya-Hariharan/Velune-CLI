# Optional extras

*Extra features that need more packages.*

The normal install is small. Features that need large packages are separate. When one is missing, the feature turns itself off and everything else works.

## The extras

| Extra | What it adds |
| --- | --- |
| `rag` | Search by meaning, for memories |
| `parsing` | More exact code parsing for the index |
| `gguf` | Details of GGUF model files |
| `telemetry` | Sends measurements to your own OpenTelemetry collector |
| `nvml` | Reads the memory and temperature of NVIDIA cards, for local models |
| `all` | Everything above except `nvml` |

Docker, PostgreSQL, MySQL and Postman need no extra.

`rag` is not available on musl Linux, Intel Macs or Windows on ARM64.

## Add an extra

| Installed with | Command |
| --- | --- |
| The installer or uv | `uv tool install --force 'velune-cli[rag]'` |
| pipx | `pipx install --force 'velune-cli[rag]'` |
| pip | `python -m pip install 'velune-cli[rag]'` |

Name several at once like this: `velune-cli[rag,parsing]`. `/doctor hardware` shows which ones you have.

Close Velune before you run these commands.

## Related

[Installation](installation.md) · [Memory](../user-guide/memory.md)
