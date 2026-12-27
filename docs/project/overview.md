# The project

*How Velune is built, what to expect from a beta, and the license.*

| Page | What it covers |
| --- | --- |
| [How Velune works](how-it-works.md) | The main parts, and what happens when you send a prompt |
| [Developing Velune](development.md) | Set up, test and change the code |
| [Release history](release-history.md) | Every version, and the project's origin |

## Status

Velune is **beta** software. Commands, settings and file formats can change between versions. These pages describe the newest code, which can be ahead of the version you installed. Compare `velune --version` with [CHANGELOG.md](../../CHANGELOG.md).

## Known gaps

| Gap | Detail |
| --- | --- |
| Commands are not isolated | They run with your rights unless you turn on the [Docker sandbox](../safety-and-data/permissions.md#use-a-container) |
| Some systems are untested | See [Platform support](../getting-started/platform-support.md) |
| The Velune engine is experimental | It runs only some models. See [Bundled Rust engine](../getting-started/platform-support.md#bundled-rust-engine) |
| Cloud providers are tested with stand-ins | The automated tests do not call live services |

More limits are listed in [SECURITY.md](../../SECURITY.md).

## License

Velune is licensed under the [Apache License 2.0](../../LICENSE). Copyright 2026 Surya HA. If you pass it on, or something made from it, keep the copyright and the notices in [NOTICE](../../NOTICE).

The license covers the code and the images in `docs/assets`. It does not allow using the names "Velune" and "Velune CLI" or the logo, except to say where the work comes from. Forks are welcome, but should not present themselves as the original.

Names of other products belong to their owners.

## Contributing

[CONTRIBUTING.md](../../CONTRIBUTING.md) has the steps for a pull request, and shows how to add a provider, command or skill. What changed in each version is in [CHANGELOG.md](../../CHANGELOG.md).

![19 provider adapters, 35 primary slash commands, 3 kinds of memory, 4 council skills, CI on 3 operating systems and 5 Python versions, and no analytics services.](../assets/velune-numbers.svg)
