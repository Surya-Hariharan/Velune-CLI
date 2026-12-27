# User guide

*How to get good results from Velune day to day.*

| Page | What it covers |
| --- | --- |
| [The screen and keyboard](interface-and-shortcuts.md) | What you see and which keys to use |
| [Execution modes](execution-modes.md) | How much Velune may do without asking |
| [Projects and indexing](projects-and-indexing.md) | Help Velune understand your code |
| [Working with agent teams](agent-teams.md) | Bigger tasks and reviews |
| [Checking and undoing changes](checking-changes.md) | See, review and undo what Velune did |
| [Memory](memory.md) | What Velune remembers, and how to control it |
| [Troubleshooting](troubleshooting.md) | What to check when something is wrong |

## How a session usually goes

```mermaid
flowchart LR
    A["Open a project"] --> B["Index it<br/>/project index"]
    B --> C["Choose a mode<br/>/permissions or Shift+Tab"]
    C --> D["Type a task"]
    D --> E["Check it<br/>/diff, /review, /rewind"]
    E --> D
```

You can skip steps. A quick question needs no index and no review.

## Tips for good answers

- **Name files and functions** when you know them, or add a file with `@path`.
- **Say what done looks like,** for example "the tests in `tests/test_login.py` pass".
- **Use a stronger model for harder work.** Small local models are fine for explaining code and small edits. Use your best model for security reviews and changes across many files.
- **Plan large changes first** with `/plan`.
- **Start fresh** with `/new` when you change topic. Old messages cost tokens and distract the model.
