# Extending Velune

*Add your own commands, skills and automatic checks.*

| You want to | Use |
| --- | --- |
| Add a shortcut for a command or prompt | [Custom commands](custom-commands.md) |
| Teach a team of agents how to do a kind of work | [Skills](skills.md) |
| Run something automatically, or block certain actions | [Hooks](hooks.md) |
| Share several of these as one package | [Plugins](plugins.md) |
| Add tools from another program | [MCP servers](../integrations/mcp.md) |

## Where files go

| Place | Applies to |
| --- | --- |
| `~/.velune/` | You, in every project |
| `.velune/` in a project | Everyone who uses that project and trusts it |

Files in a project are loaded only when the folder is trusted.
