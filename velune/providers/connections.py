"""User-local provider opt-outs. Credentials and model stores stay untouched."""

from pathlib import Path

from velune.providers.catalog import canonical_provider_id, get


def _marker(provider_id: str) -> Path | None:
    name = canonical_provider_id(provider_id)
    if get(name) is None:
        return None
    return Path.home() / ".velune" / "disconnected" / name


def disconnected(provider_id: str) -> bool:
    marker = _marker(provider_id)
    return marker is not None and marker.is_file()


def set_connected(provider_id: str, enabled: bool) -> None:
    marker = _marker(provider_id)
    if marker is None:
        raise ValueError("Unknown provider")
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.parent.mkdir(parents=True, exist_ok=True)
        if not marker.is_file():
            marker.touch(exist_ok=False)
