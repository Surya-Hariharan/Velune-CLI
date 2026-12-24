# velune usage

*See tokens and cost over time.*

```text
velune usage [options]
```

## What it does

Shows the tokens and estimated cost of all sessions, by provider and model.

## Options

| Option | Meaning |
| --- | --- |
| `--days <value>`, `-d` | How many days to include (default: `30`) |
| `--provider <value>`, `-p` | Show only this provider |
| `--budget <value>`, `-b` | Your budget in US dollars for this period |
| `--json` | Write output that programs can read |

## Examples

```bash
velune usage                              # the last 30 days
velune usage --days 7 --provider openai   # one provider, one week
velune usage --budget 20                  # compare with a $20 budget
```

## Good to know

- Costs are estimates. Your provider's bill is what counts.
- The budget is only for comparison. It does not stop spending.

## Related

[/stats](../slash-commands/stats.md)
