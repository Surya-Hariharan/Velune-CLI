# Projects and indexing

*Help Velune find the right code.*

## Projects

A project is a folder you open Velune in. Each has its own index, memories, sessions and MCP servers. Two folders with the same name are kept apart.

| Task | Command |
| --- | --- |
| Open another project | `/project open <path>` |
| See the projects Velune knows | `/project list` |
| Remember one for later | `/project add <path>` |

## The index

The index is a map of your code: files, functions, classes, imports and how they connect. With it, Velune finds relevant code faster and can tell what a change affects. Building it is free and happens on your computer.

| Command | Reads | Use it for |
| --- | --- | --- |
| `/project index quick` | Only files such as `package.json` | A first look, in seconds |
| `/project index standard` | All symbols | Daily work |
| `/project index deep` | Symbols, imports and relationships | Refactors, and questions like "what breaks if I change this?" |

When Velune starts in a folder it recognizes as a project, it builds an index in the background. After that it notices changes and updates the index by itself. To turn these off:

```toml
[workspace]
index_on_init = false   # do not index when Velune starts
watch_files = false     # do not watch for changes
```

`/project index status`, or `velune project status --freshness` in the terminal, shows how fresh the index is.

### Leave files out

`.veluneignore` works like `.gitignore`. `velune init` creates one that leaves out `.env`, key files and similar.

## Project instructions

`VELUNE.md` holds what Velune should always know about the project: how to run the tests, conventions, things to avoid. It is sent with every prompt, so keep it short.

- `/init` writes a first draft.
- `# <note>` at the prompt adds a line.
- `~/.velune/VELUNE.md` holds instructions for every project.
- `AGENTS.md` and `CLAUDE.md` are read too.

## How Velune searches

Velune looks for files with words that match your question, so use names that appear in your code. `velune pipeline trace "<question>"` shows what it found.

## Related

[/project](../slash-commands/project.md) · [/init](../slash-commands/init.md) · [Memory](memory.md)
