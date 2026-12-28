# Permissions and safety

*What Velune checks before it acts, and what it cannot protect you from.*

## Every action is checked

When a model wants to read, change or run something, Velune looks at the action and decides: allow, ask you or refuse. The decision is made by Velune's code, not by the model, and depends on your [execution mode](../user-guide/execution-modes.md).

`velune logs --type permission` lists the decisions.

## Answering a question

When Velune asks, you see what will happen: the changed lines, the command or the request.

There is one exception. When the model proposes several ordinary changes in one step, Velune lists the files and asks "Approve all?". The changed lines are not shown, so check them with `/diff` afterwards, or answer no and ask for one change at a time.

You can allow one action, or allow the same tool for the rest of the session. "Always allow" never covers risky actions, secrets or anything outside the project. Those ask every time.

## Checking environment configuration

Ask Velune to list the variable names in a `.env` file without their values. The `read_file` tool supports `env_keys_only=true` for single-line UTF-8 assignments. This still requires approval for secret files. Check that the request says "list environment names only" before approving it. An ordinary file read can expose values to the model.

## What always needs you

These ask even in Auto mode:

| Action | Examples |
| --- | --- |
| Losing work | `git reset --hard`, `git clean`, force-push, deleting whole folders |
| Reading or changing secrets | `.env`, key files, `~/.ssh` |
| Reaching other people | Deploying, publishing a package, changing cloud resources |
| Changing files that run code | Anything in `.git/`, `.velune/hooks.json`, `velune.toml` |

`sudo`, formatting a disk and similar commands are refused in every mode.

## Trusted folders

A project can contain its own hooks, MCP servers, provider addresses and settings. They could start programs, redirect your data or skip questions, so Velune ignores the risky ones until you trust the folder. It asks the first time you open one.

```bash
velune trust list
velune trust add
velune trust forget <path>
```

Look at `velune.toml`, `.env`, `.mcp.json` and the `.velune` folder before you trust a project you did not write.

## Running commands

- Only programs on a list may start. Change the list with `execution.allowed_executables`.
- Commands do not go through a shell, except the ones you type yourself or set up as hooks and custom commands.
- Time and output are limited.

This is not a closed box. A command runs with your rights, and a program such as `python` can run any code in the project.

### Use a container

For real separation, run commands inside Docker:

```toml
[execution]
docker_sandbox = true
```

> **Important:** if Docker is not running, Velune runs commands the normal way and only notes it in the log. Check that Docker is running before you rely on this.

## What Velune cannot do for you

- A model can be wrong, or be misled by text in a file or web page. Velune looks for such tricks but cannot catch them all.
- Velune cannot undo what a command did outside your files.
- In Auto mode, changes are made before you see them. Use version control.

![Manual, Plan and Auto permission rules for reads, edits and higher-risk actions.](../assets/velune-permissions.svg)

## Related

[Execution modes](../user-guide/execution-modes.md) · [How files are changed](file-changes.md) · [SECURITY.md](../../SECURITY.md)
