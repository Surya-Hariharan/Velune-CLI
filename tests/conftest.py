"""Suite-wide fixtures.

``ProviderRegistry`` publishes the endpoints it resolves (Ollama host, cloud
base URLs) to :mod:`velune.providers.endpoints` so validation and discovery use
the same ones. That is process-wide state; reset it after every test so one
test's custom base URL cannot redirect another test's requests.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from tests import _sandbox

# ── Persistent-state sandbox ─────────────────────────────────────────────────
# ``velune`` computes a dozen ``Path.home() / ".velune" / ...`` constants when a
# module is first imported, and ``app_data_root()`` falls back to the real
# %LOCALAPPDATA%. A fixture that changes HOME later is too late for the former and
# opt-in for the latter, so earlier runs wrote test debris into the developer's
# real data (hundreds of ``test_*`` workspace dirs, a 311-entry workspace registry,
# the shared telemetry db, the GPU cache). ``pytest_configure`` runs before any
# test module is imported, so everything below resolves inside one throwaway root.
# Set VELUNE_TEST_NO_SANDBOX=1 to opt out (e.g. to debug against real state).
_SANDBOX: Path | None = None
_SANDBOX_BASE: Path | None = None
_SANDBOX_LEFTOVERS: list[tuple[str, str]] = []


def pytest_configure(config):
    global _SANDBOX, _SANDBOX_BASE
    if os.environ.get("VELUNE_TEST_NO_SANDBOX"):
        return
    root, _SANDBOX_BASE = _sandbox.create_sandbox()
    home = root / "home"
    local = home / "AppData" / "Local"
    roaming = home / "AppData" / "Roaming"
    for d in (local, roaming, root / "data", home / ".config", home / ".local" / "share"):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "HOMEDRIVE": home.drive or "",
        "HOMEPATH": str(home)[len(home.drive) :] if home.drive else str(home),
        "LOCALAPPDATA": str(local),
        "APPDATA": str(roaming),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "VELUNE_DATA_HOME": str(root / "data"),
        # Never ask PyPI for a newer release from a test session.
        "VELUNE_NO_UPDATE_CHECK": "1",
    }
    os.environ.update({k: v for k, v in env.items() if v})
    _SANDBOX = root
    try:  # never reach the OS credential store from a test
        import keyring
        from keyring.backend import KeyringBackend

        class _MemoryKeyring(KeyringBackend):
            priority = 99

            def __init__(self) -> None:
                super().__init__()
                self._data: dict[tuple[str, str], str] = {}

            def get_password(self, service, username):
                return self._data.get((service, username))

            def set_password(self, service, username, password):
                self._data[(service, username)] = password

            def delete_password(self, service, username):
                self._data.pop((service, username), None)

        keyring.set_keyring(_MemoryKeyring())
    except Exception:
        pass


def _cleanup_sandbox() -> None:
    """Remove this session's sandbox (idempotent); remember anything that would not go."""
    global _SANDBOX
    root, base = _SANDBOX, _SANDBOX_BASE
    if root is None or base is None:
        return
    try:
        _SANDBOX_LEFTOVERS.extend(_sandbox.remove_sandbox(root, base))
    except RuntimeError as exc:
        _SANDBOX_LEFTOVERS.append((str(root), str(exc)))
    _SANDBOX = None


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    # Runs after a green or a failed run alike, after the last test's fixtures are gone.
    _cleanup_sandbox()
    if _SANDBOX_LEFTOVERS and session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    if _SANDBOX_LEFTOVERS:
        terminalreporter.section("test sandbox cleanup FAILED", red=True)
        for path, error in _SANDBOX_LEFTOVERS:
            terminalreporter.write_line(f"{path}: {error}")


def pytest_unconfigure(config):
    # Fallback when sessionfinish never ran (e.g. a crash during collection); a leftover
    # here can only be reported on stderr because the terminal summary is already over.
    _cleanup_sandbox()
    for path, error in _SANDBOX_LEFTOVERS:
        print(f"test sandbox cleanup FAILED: {path}: {error}", file=sys.stderr)


@pytest.fixture(scope="session", autouse=True)
def _load_home_constants():
    """Fix the home-derived paths now: a test that replaces ``Path.home`` and is the first to
    load one of these modules would leave its own temporary folder in it for later tests."""
    for module, _name in _sandbox.HOME_CONSTANTS:
        importlib.import_module(module)


@pytest.fixture(scope="session")
def sandbox_root() -> Path | None:
    return _SANDBOX


# The real-terminal suite needs pyte to read the emulated screen back. CI jobs that
# install only the core test tooling (the lowest-dependency-versions matrix) cannot
# even import it, so skip collecting it there instead of erroring.
collect_ignore_glob = [] if importlib.util.find_spec("pyte") else ["tui/*"]


@pytest.fixture(autouse=True)
def _reset_published_endpoints():
    yield
    from velune.providers import endpoints

    endpoints.configure_ollama_url(None)
    for provider_id in list(endpoints.DEFAULT_BASE_URLS):
        endpoints.configure_base_url(provider_id, None)


@pytest.fixture(autouse=True)
def _reset_background_stop_flag():
    yield
    from velune.core import background

    background.clear_stop()
    background._owns_process = False


@pytest.fixture(autouse=True)
def _isolated_docker_ledger_key(monkeypatch):
    """Never create or read the Docker ledger's HMAC key in the developer's real keystore."""
    monkeypatch.setattr(
        "velune.resources.docker.ownership.default_ledger_key", lambda: b"\x07" * 32
    )


@pytest.fixture(autouse=True)
def _no_real_docker(monkeypatch):
    """Velune connects to a running Docker by itself: tests must never reach a real one."""
    if os.environ.get("VELUNE_DOCKER_LIVE"):
        return
    absent = "npipe:////./pipe/velune-tests" if os.name == "nt" else "unix:///velune-tests.sock"
    monkeypatch.setenv("DOCKER_HOST", absent)


@pytest.fixture
def mock_config_dir(tmp_path, monkeypatch):
    """Work in *tmp_path* with a fresh credential manager that saves under it."""
    from velune.providers.keystore import CredentialManager, _manager

    monkeypatch.chdir(tmp_path)
    with patch("velune.providers.keystore.user_config_dir", return_value=str(tmp_path / "cfg")):
        CredentialManager._instance = None
        _manager._init()
        yield tmp_path
        CredentialManager._instance = None
        _manager._init()


@pytest.fixture
def mock_keyring():
    """Encrypt credentials with a fixed 32-byte key."""
    with patch(
        "velune.providers.crypto.get_or_create_master_key", return_value=b"A" * 32
    ) as get_key:
        yield get_key


@pytest.fixture
def isolated_credentials(tmp_path, monkeypatch):
    """Point the credential singleton at a temp file and clear the provider keys in the env."""
    from velune.providers import keystore as ks

    for env_var in ks.PROVIDER_ENV_VARS.values():
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setattr(ks._manager, "_config_dir", tmp_path)
    monkeypatch.setattr(ks._manager, "_credentials_file", tmp_path / "credentials.json")
    monkeypatch.setattr(ks._manager, "_cache", None)


@pytest.fixture
def bounded_config_lookup(tmp_path, monkeypatch):
    """Ignore any velune.toml above the test's temp dir.

    find_config_path() walks up from cwd (git-style), so a real ~/velune.toml on the
    developer's machine would leak into the test.
    """
    from velune.providers import default_provider

    real = default_provider.find_config_path

    def bounded(start=None):
        found = real(start)
        if found is not None and tmp_path.resolve() not in found.resolve().parents:
            return None
        return found

    monkeypatch.setattr(default_provider, "find_config_path", bounded)


@pytest.fixture
def sql_env(tmp_path, monkeypatch):
    """An in-memory database server plus a fake keystore for the SQL integration tests."""
    from tests.sql_fakes import SQLEnv

    return SQLEnv(tmp_path, monkeypatch)


@pytest.fixture
def interpreter_under_test_on_path(monkeypatch):
    """Make a bare ``python`` resolve to the interpreter that is running the suite.

    The sandbox refuses an executable that is not under a system root, the running
    interpreter's ``sys.prefix``/``sys.base_prefix`` or a workspace venv (PATH-hijack
    defence). Tests that spawn ``python script.py`` through the sandbox are exercising
    cancellation or job handling, not that policy, but they only work when the first
    ``python`` on PATH belongs to the interpreter under test. On CI it does; on a machine
    with another Python earlier on PATH (or a venv that is not activated) it is rejected
    as untrusted. Prepending the interpreter's own directory makes the tests independent
    of that, and leaves the trust policy untouched (and separately tested).
    """
    import os
    import sys
    from pathlib import Path

    exe_dir = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", exe_dir + os.pathsep + os.environ.get("PATH", ""))
