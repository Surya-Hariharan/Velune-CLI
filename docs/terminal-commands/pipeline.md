# velune pipeline

*See how code search finds results.*

## What it does

Runs a search and shows every step: how many results each method found, how long it took and the final order. Useful when Velune looks at the wrong files.

## Commands

| Command | Result |
| --- | --- |
| [`velune pipeline trace <query>`](#velune-pipeline-trace) | Runs one search and explains it |

## Examples

```bash
velune pipeline trace "where are tokens refreshed"   # trace a search
velune pipeline trace "login" --no-vector            # leave out one method
```

## Options of each command

### velune pipeline trace

| Option | Meaning |
| --- | --- |
| `--top-k <value>`, `-k` | How many results to return (default: `10`) |
| `--namespace <value>`, `-n` | Search only one part of the index |
| `--vector`, `--no-vector` | Use or skip search by meaning, which finds nothing in code yet (default: use) |
| `--graph`, `--no-graph` | Use or skip search by code connections, which finds nothing yet (default: use) |

## Related

[/index](../slash-commands/index.md) · [Projects and indexing](../user-guide/projects-and-indexing.md)
