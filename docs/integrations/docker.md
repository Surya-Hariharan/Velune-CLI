# Docker

*Look at and manage containers, images, volumes, networks and Compose projects.*

## Connect

Nothing to set up. When Docker runs on this computer, Velune connects at the start. If you start Docker later, it connects when needed, or with `/resource connect docker`.

On Windows, open Docker Desktop or run `docker desktop start` in a terminal if the engine is stopped. Once it starts, run `/resource connect docker` in Velune.

You need Docker 20.10 or newer.

## What you can ask

```text
why does the api container keep restarting?
show the last errors from the worker
start the compose project and wait until the database is ready
```

| Area | What Velune can do |
| --- | --- |
| Look | List containers, images, volumes and networks, read logs, check health and use of memory |
| Containers | Create, start, stop, restart, pause, remove |
| Images | Download, build, tag, remove |
| Volumes and networks | Create, remove, connect |
| Compose | Check the file, start, stop, take down, read logs |

The `exec` operation accepts four fixed diagnostics, `id`, `uname` (with `-a`), `uptime` and `df` (with `-h`). It asks for approval even for containers Velune created. Arbitrary commands and shell arguments are refused. A container controls its own binaries, so use this only on images you trust.

To publish an existing image, use `image_push` with a fully qualified name such as `registry.example.org/team/api:v2`. Verify the destination in the approval prompt. Docker uses your registry login. If the result is uncertain, check the remote digest before retrying.

## What needs your approval

| Action | Manual | Plan | Auto |
| --- | --- | --- | --- |
| Looking at things | allowed | allowed | allowed |
| Run a diagnostic or publish an image | asks | refused | asks |
| Create an ordinary container, start an ordinary Compose file | asks | refused | allowed |
| Start or stop something Velune created in this session | asks | refused | allowed |
| Start, stop or remove anything else | asks | refused | asks |
| Remove an image or a volume, take a Compose project down | asks | refused | asks |
| Full access to the computer, host network, devices, open ports | asks | refused | asks |
| Give a container a folder outside the project | asks | refused | refused |

Before it starts a Compose project, Velune checks every file Docker would use, including `compose.override.yaml` and the files named in `COMPOSE_FILE`. A Compose file outside the project is refused in Auto mode and asks in Manual mode.

In a Compose file, a port such as `8080:80` can be reached from your whole network, so starting it asks even in Auto mode. Write `127.0.0.1:8080:80` to keep it on this computer.

Velune keeps a record of what it created, and does not go by names or labels. Your own containers always ask.

Names of environment variables are shown, never their values. The ports of a container Velune creates are open only to this computer unless you say otherwise.

## Settings

```toml
[resources.docker]
enabled = true            # false hides Docker completely
auto_connect = true       # connect when Velune starts
host = ""                 # another Docker address, for trusted projects
workspace_mounts = true   # false: ask even for folders inside the project
```

Without `host`, Velune uses `DOCKER_HOST`, then your active Docker context, then the usual address. Another computer needs `ssh://`, or `tcp://` with certificates (`tls_ca`, `tls_cert`, `tls_key`). Every change there asks.

## Problems

| Problem | What to do |
| --- | --- |
| "not running or not reachable" | Start Docker, then `/resource connect docker` |
| Compose or build does not work | Install the `docker` program with its Compose plugin |

## Related

[/resource](../slash-commands/resource.md) · [Permissions and safety](../safety-and-data/permissions.md)
