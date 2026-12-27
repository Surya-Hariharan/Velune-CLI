# How Velune works

*The main parts, and what happens when you send a prompt.*

Velune is a Python program that runs in your terminal. It has no server. An optional local engine, written in Rust, runs as a separate program.

## From prompt to answer

```mermaid
flowchart TD
    P(["Your prompt"]) --> C["Collect context<br/>instructions, code, memories"]
    C --> M["Model<br/>local or cloud"]
    M -->|"wants to use a tool"| G{"Permission check"}
    G -->|"allowed"| T["Tool<br/>files, commands, git, integrations"]
    G -->|"ask"| Y["You decide"]
    Y -->|"yes"| T
    Y -->|"no"| M
    G -->|"refused"| M
    T -->|"result"| M
    M -->|"finished"| A(["Answer"])
```

1. **Context.** Velune adds your project's instructions, the most relevant code and memories, as much as fits the model.
2. **Model.** The prompt goes to the model you chose.
3. **Tools.** The model can ask to read, change or run something. Every request is checked first.
4. **Answer.** The result goes back to the model until it is done.

## The main parts

| Part | What it does | Code |
| --- | --- | --- |
| Terminal interface | The screen, slash commands and terminal commands | `velune/cli` |
| Providers | Talk to each model service, store keys | `velune/providers`, `velune/models` |
| Context and memory | Choose what the model sees and remembers | `velune/context`, `velune/memory` |
| Code index | Understands your project's files and how they connect | `velune/repository`, `velune/retrieval`, `velune/intelligence`, `velune/knowledge` |
| Agent teams | Split a task between agents | `velune/swarm` |
| Tools and permissions | Do the work, and decide whether it may be done | `velune/tools`, `velune/permissions`, `velune/execution` |
| Integrations | Docker, databases, HTTP, MCP | `velune/resources`, `velune/mcp` |
| Extensions | Hooks and plugins | `velune/hooks`, `velune/plugins` |
| Safety net | Backup, recovery, update, repair | `velune/recovery`, `velune/lifecycle` |
| Local engine | Experimental program, written in Rust, that runs LFM2 mixture-of-experts models with less memory. Platform wheels include it | `engine` |

## Three ideas behind it

- **The model never decides what it may do.** Permissions are checked in Velune's code, so a stronger model gets no extra rights.
- **It starts fast.** You can type at once, while the index and memory load in the background.
- **Missing parts do not stop it.** Without an index, an extra or a network, Velune works with what it has.

## Related

[Developing Velune](development.md) · [Permissions and safety](../safety-and-data/permissions.md)
