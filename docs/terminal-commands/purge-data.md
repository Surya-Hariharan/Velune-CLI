# velune purge-data

*Delete Velune's data.*

```text
velune purge-data [options]
```

## What it does

Shows and deletes the data Velune keeps outside your projects. Without `--execute` it only shows what is there.

Nothing is chosen for you. Name each category you want to delete.

## Options

| Option | Meaning |
| --- | --- |
| `--category <value>`, `-c` | What to delete: `cache`, `logs`, `state`, `config`, `sessions`, `skills`, `credentials` or `memory`. Use it several times for several categories |
| `--execute` | Really delete. Without it, you only see a preview |
| `--confirm-phrase <value>` | The confirmation phrase, for use without a terminal |
| `--json` | Write output that programs can read |

## Examples

```bash
velune purge-data                      # see what is stored
velune purge-data -c cache -c logs     # preview two categories
velune purge-data -c cache --execute   # delete one, after you type a confirmation
```

## Good to know

- Deleted data cannot be brought back. Run `velune backup` first.
- Your projects and the program itself are never touched.
- `--confirm-phrase` lets any script delete data. Do not use it in unattended jobs.

## Related

[Data on your computer](../safety-and-data/data-inventory.md) · [velune backup](backup.md)
