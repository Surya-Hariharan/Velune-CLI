"""Child-process entry point used by the PTY harness (never imported by tests).

Runs the real ``velune.main.main()`` after redirecting every place the CLI would
touch the *user's* machine: the platformdirs config dir (``credentials.json``,
``master.passphrase``) and the OS keyring (Windows Credential Manager,
macOS Keychain). No application code is modified; the redirect happens before
``velune`` is imported so the ``from platformdirs import user_config_dir``
bindings pick up the patched function.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _isolate() -> None:
    root = Path(os.environ["VELUNE_TUI_SANDBOX"])
    config = root / "config"
    config.mkdir(parents=True, exist_ok=True)

    import platformdirs

    def _fake_config_dir(*_a, **_k) -> str:
        return str(config)

    platformdirs.user_config_dir = _fake_config_dir

    import json

    import keyring
    from keyring.backend import KeyringBackend

    keyring_file = root / "keyring.json"

    class _SandboxKeyring(KeyringBackend):
        """Stands in for the OS keyring, persisted inside the sandbox.

        A real keyring outlives the process; an in-memory one handed every
        launch a new master key, so a relaunch could never read what the
        previous launch saved. Persisting it is what lets a journey restart
        the CLI and check that a saved key is still there.
        """

        priority = 99  # type: ignore[assignment]

        def _load(self) -> dict[str, str]:
            try:
                return json.loads(keyring_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}

        def get_password(self, service, username):
            return self._load().get(f"{service}\x00{username}")

        def set_password(self, service, username, password):
            data = self._load()
            data[f"{service}\x00{username}"] = password
            keyring_file.write_text(json.dumps(data), encoding="utf-8")

        def delete_password(self, service, username):
            data = self._load()
            data.pop(f"{service}\x00{username}", None)
            keyring_file.write_text(json.dumps(data), encoding="utf-8")

    keyring.set_keyring(_SandboxKeyring())

    # Reroute every non-loopback httpx request to the local fake backend, so a
    # "Groq"/"OpenAI" call can never leave the machine. The original host is
    # forwarded in a header so tests can assert on it.
    fake = os.environ.get("VELUNE_TUI_FAKE_HOST")
    if fake:
        import httpx

        loopback = {"127.0.0.1", "localhost", "::1"}

        def _reroute(request: httpx.Request) -> None:
            if request.url.host in loopback:
                return
            request.headers["X-Velune-Orig-Host"] = request.url.host
            request.url = request.url.copy_with(
                scheme="http", host=fake.split(":")[0], port=int(fake.split(":")[1])
            )
            request.headers["host"] = fake

        _orig_async = httpx.AsyncHTTPTransport.handle_async_request
        _orig_sync = httpx.HTTPTransport.handle_request

        async def _async(self, request):
            _reroute(request)
            return await _orig_async(self, request)

        def _sync(self, request):
            _reroute(request)
            return _orig_sync(self, request)

        httpx.AsyncHTTPTransport.handle_async_request = _async  # type: ignore[method-assign]
        httpx.HTTPTransport.handle_request = _sync  # type: ignore[method-assign]


def _ignore_outside_settings() -> None:
    """Hide any ``velune.toml`` above the test's own folder.

    Velune looks for one in every parent folder. On Windows ``%TEMP%`` is inside the user's
    profile, so a developer's ``C:\\Users\\<name>\\velune.toml`` would set the theme here, and
    did once end up recorded in the baselines.
    """
    from velune.kernel.config import ConfigLoader
    from velune.providers import default_provider

    test_dir = Path(os.environ["VELUNE_TUI_SANDBOX"]).resolve().parent
    find_for_loader = ConfigLoader._find_config_path
    find_for_provider = default_provider.find_config_path

    def _inside(path: Path | None) -> bool:
        return path is not None and test_dir in path.resolve().parents

    def _find_config_path(self) -> Path | None:
        found = find_for_loader(self)
        if _inside(found):
            return found
        home_config = Path.home() / ".velune" / "velune.toml"  # the loader's own fallback
        return home_config if home_config.exists() else None

    def find_config_path(start: Path | None = None) -> Path | None:
        found = find_for_provider(start)
        return found if _inside(found) else None

    ConfigLoader._find_config_path = _find_config_path  # type: ignore[method-assign]
    default_provider.find_config_path = find_config_path


def _leave_something_running(kind: str) -> None:
    """Give the session work that ignores cancellation, for the exit tests.

    ``lookup``: a blocking call on asyncio's executor, as a DNS lookup on a dead network is.
    ``thread``: a non-daemon thread, as a misbehaving dependency could leave behind.
    ``index``: a long job that stops when asked.
    """
    import asyncio
    import threading
    import time

    from velune.cli.handlers import updates

    def _index() -> None:
        from velune.core.background import raise_if_stopping

        while True:
            raise_if_stopping()
            time.sleep(0.02)

    async def background_check(_repl) -> None:
        if kind == "thread":
            threading.Thread(target=time.sleep, args=(90,), name="stuck-dependency").start()
        else:
            await asyncio.to_thread(_index if kind == "index" else lambda: time.sleep(90))

    updates.background_check = background_check


def _local_tools(which: str | None) -> None:
    """Hide the developer's own Docker, databases and Postman, or show an invented set.

    ``real`` leaves the search as it is, to look at the screen by hand.
    """
    if which == "real":
        return
    from velune.resources import manager

    async def auto_connect(self, *, trusted) -> list[str]:
        return []

    async def local_tools(self) -> list[manager.LocalTool]:
        if which != "invented":
            return []
        return [
            manager.LocalTool("docker", "Docker", "connected"),
            manager.LocalTool("mysql", "MySQL / MariaDB", "needs_setup"),
        ]

    manager.ResourceManager.auto_connect = auto_connect  # type: ignore[method-assign]
    manager.ResourceManager.local_tools = local_tools  # type: ignore[method-assign]


if __name__ == "__main__":
    _isolate()
    _ignore_outside_settings()
    _local_tools(os.environ.get("VELUNE_TUI_LOCAL_TOOLS"))
    if os.environ.get("VELUNE_TUI_LEAVE_RUNNING"):
        _leave_something_running(os.environ["VELUNE_TUI_LEAVE_RUNNING"])
    from velune.main import main

    sys.argv[0] = "velune"
    main()
