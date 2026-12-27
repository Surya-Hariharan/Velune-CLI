# Working with agent teams

*Let several agents share a bigger task.*

## When to use a team

Normal chat uses one model. A team splits a task between agents with different roles, and one of them, the lead, writes the result. That helps with larger tasks and reviews. It also makes several model calls, so it takes longer and costs more. A team improves the odds of a good answer but does not guarantee one.

| Start a team with | For |
| --- | --- |
| `velune run "<task>"` | Any task, from the terminal |
| `/review` | Checking your changes |
| `/skills use <name> <task>` | Any task, with the skill you choose |

## How it works

1. Velune picks a **skill**, which says how the work is done and who does it.
2. It picks a **permission profile**, which says what the team may do.
3. You see the team and its steps.
4. Agents in the same step work at the same time. Agents that change files take turns.
5. The lead delivers the result. Changes go through your approval as usual.

## The built-in skills

| Skill | Steps | Use it for |
| --- | --- | --- |
| `coding` | explorer, then implementer and tester, then reviewer | Building, fixing or refactoring code |
| `planning` | analyst, architect, critic, planner | Designs and step-by-step plans |
| `review` | mapper, then correctness and security, then lead | Finding bugs and security problems |
| `research` | researcher, writer | Questions, comparisons and documents |

## The permission profiles

| Profile | The team may |
| --- | --- |
| `answer-only` | Answer from what it is given. No access to files or commands |
| `read-only` | Read and search the project |
| `propose-changes` | Read the project and propose changes for you to approve |
| `edit-workspace` | Change files in the project |
| `build-project` | Change files and run allowed commands, such as tests |
| `integrations` | Use connected MCP servers, databases, Docker and HTTP APIs |

A profile can only narrow what your execution mode allows.

## Choose for yourself

```bash
velune run --skill review "check the login code for ways around the permission check"
velune run --skill coding --permission read-only "how would you add input validation?"
velune run --dry-run "split utils.py into modules"
```

`/review --bg` runs in the background and only reads. `/tasks` shows its progress.

## Limits

A run stops when it reaches a limit. Change them in `velune.toml`:

```toml
[swarm]
max_seconds = 600       # time
max_calls = 40          # model calls
max_tokens = 200000     # tokens
parallel_cloud = 3      # agents at once on a cloud provider
parallel_local = 1      # agents at once on a local server

[swarm.models]
reviewer = "anthropic/<model-id>"   # another model for one role
lead = "ollama/<model-id>"          # or for whoever leads
```

![Roles and execution order for coding, planning, review and research teams.](../assets/velune-swarm.svg)

## Related

[/skills](../slash-commands/skills.md) · [/review](../slash-commands/review.md) · [velune run](../terminal-commands/run.md) · [Writing skills](../extending/skills.md)
