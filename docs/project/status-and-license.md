# Status and license

*What to expect from a beta, and what you may do with the code.*

## Status

Velune is **beta** software. Commands, settings and file formats can change between versions. These pages describe the newest code, which can be ahead of the version you installed. Compare `velune --version` with [CHANGELOG.md](../../CHANGELOG.md).

## Known gaps

| Gap | Detail |
| --- | --- |
| Commands are not isolated | They run with your rights unless you turn on the [Docker sandbox](../safety-and-data/permissions.md#use-a-container) |
| Some systems are untested | See [Platform support](../getting-started/platform-support.md) |
| The Velune engine is experimental | [Platform wheels](../getting-started/platform-support.md) bundle the worker. Guarded chat supports CPU streaming and compatible discrete GPUs |
| Cloud providers are tested with stand-ins | The automated tests do not call live services |

More limits are listed in [SECURITY.md](../../SECURITY.md).

## License

Velune is licensed under the [Apache License 2.0](../../LICENSE). Copyright 2026 Surya HA. If you pass it on, or something made from it, keep the copyright and the notices in [NOTICE](../../NOTICE).

The license covers the code and the images in `docs/assets`. It does not allow using the names "Velune" and "Velune CLI" or the logo, except to say where the work comes from. Forks are welcome, but should not present themselves as the original.

Names of other products belong to their owners.

## Related

[AUTHORS.md](../../AUTHORS.md) · [GOVERNANCE.md](../../GOVERNANCE.md) · [Release history](release-history.md)
