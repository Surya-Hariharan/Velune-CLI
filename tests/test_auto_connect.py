"""Git and Docker are found and connected without anyone asking, and nothing else is."""

from __future__ import annotations

import asyncio
import os
import threading
from types import SimpleNamespace

import pytest

from tests.docker_fakes import FakeDaemon, make_engine
from velune.cli.repl import VeluneREPL
from velune.core import tool_paths
from velune.kernel.config import ResourcesConfig
from velune.resources.base import ResourceState
from velune.resources.docker.connector import DockerConnector
from velune.resources.docker.engine import DockerEngine
from velune.resources.docker.ownership import DockerOwnershipStore
from velune.resources.manager import build_default_manager

LOCAL = {"environ": {"DOCKER_HOST": "unix:///fake.sock"}}


def manager_with(tmp_path, engine, **docker):
    config = ResourcesConfig(docker=docker).model_dump()
    manager = build_default_manager(config=config, workspace=tmp_path)
    connector = DockerConnector(engine=engine, workspace=tmp_path, session_id="s1")
    manager.register("docker", lambda: connector)
    return manager


def engine_of(factory, host="unix:///fake.sock"):
    return DockerEngine(client_factory=factory, environ={"DOCKER_HOST": host})


def docker_state(manager):
    return manager.status("docker").state


async def test_a_running_docker_is_connected_even_in_an_untrusted_folder(tmp_path):
    manager = manager_with(tmp_path, make_engine(FakeDaemon()))
    assert await manager.auto_connect(trusted=False) == ["docker"]
    assert docker_state(manager) is ResourceState.CONNECTED


@pytest.mark.parametrize(("cli", "reason"), [("docker", "installed but not"), (None, "not found")])
async def test_a_stopped_docker_is_only_a_status_and_works_once_started(
    tmp_path, monkeypatch, cli, reason
):
    monkeypatch.setattr(DockerConnector, "_docker_path", staticmethod(lambda: cli))
    daemon = FakeDaemon()
    daemon.down = True
    manager = manager_with(tmp_path, make_engine(daemon))
    assert await manager.auto_connect(trusted=True) == []
    assert docker_state(manager) is ResourceState.UNAVAILABLE
    assert reason in manager.status("docker").error

    monkeypatch.setattr(DockerConnector, "_docker_path", staticmethod(lambda: None))
    daemon.down = False
    assert (await manager.run_authorized(manager.get("docker"), "ps", {})).ok


@pytest.mark.parametrize("off", [{"auto_connect": False}, {"enabled": False}])
async def test_docker_can_be_opted_out(tmp_path, off):
    daemon = FakeDaemon()
    manager = manager_with(tmp_path, make_engine(daemon), **off)
    assert await manager.auto_connect(trusted=True) == []
    assert daemon.clients_opened == 0


async def test_a_remote_docker_is_not_contacted_at_startup(tmp_path):
    def factory(endpoint, timeout):
        raise AssertionError("contacted a remote daemon")

    manager = manager_with(tmp_path, engine_of(factory, "ssh://me@build-box"))
    assert await manager.auto_connect(trusted=True) == []
    assert docker_state(manager) is ResourceState.DISCONNECTED


@pytest.mark.parametrize("trusted", [True, False])
async def test_a_database_connects_by_itself_only_in_a_trusted_workspace(
    tmp_path, monkeypatch, trusted
):
    (tmp_path / ".env").write_text("DATABASE_URL=postgres://a:b@localhost/c", encoding="utf-8")
    config = ResourcesConfig(docker={"enabled": False})
    manager = build_default_manager(config=config.model_dump(), workspace=tmp_path)
    monkeypatch.setattr("velune.core.trust.is_trusted", lambda folder: trusted)
    tried = []

    async def ensure(rid):
        tried.append(rid)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(manager, "ensure_connected", ensure)
    await manager.auto_connect(trusted=trusted)
    assert tried == (["postgres"] if trusted else [])


async def test_leaving_while_docker_is_still_answering_keeps_no_client(tmp_path):
    """The prompt is not held up, exit is not held up, and the late client is closed."""
    daemon, started, answer = FakeDaemon(), threading.Event(), threading.Event()

    def slow(endpoint, timeout):
        started.set()
        answer.wait(10)
        return daemon.client()

    engine = engine_of(slow)
    manager = manager_with(tmp_path, engine)
    repl = SimpleNamespace(
        _resource_manager=manager,
        _auto_connect_task=asyncio.create_task(manager.auto_connect(trusted=True)),
    )
    repl._within = VeluneREPL._within.__get__(repl)
    try:
        await asyncio.to_thread(started.wait, 5)
        await asyncio.wait_for(VeluneREPL._disconnect_resources(repl), 3)
    finally:
        answer.set()
    for _ in range(100):
        if daemon.clients_closed:
            break
        await asyncio.sleep(0.02)
    assert daemon.clients_closed == daemon.clients_opened == 1 and not engine.connected


async def test_a_missing_sdk_is_not_reported_as_a_stopped_daemon(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "docker", None)
    monkeypatch.setattr(DockerConnector, "_docker_path", staticmethod(lambda: "docker"))
    connector = DockerConnector(engine=DockerEngine(**LOCAL), workspace=tmp_path)
    (hint,) = await connector.discover()
    assert "SDK missing" in hint.display_name
    await connector.connect()
    assert "SDK" in connector.status().error


def test_doctor_never_fails_because_of_docker():
    from velune.cli.commands.doctor import _check_docker

    assert _check_docker()["status"] == "warn"


def test_a_docker_command_is_pointed_at_the_integration(tmp_path):
    from velune.core.errors.execution import SandboxError
    from velune.execution.command_spec import ALLOWED_EXECUTABLES, CommandSpec

    spec = CommandSpec.from_string("docker ps", cwd=tmp_path)
    with pytest.raises(SandboxError, match="integrations_enable"):
        spec.validate(ALLOWED_EXECUTABLES)


async def test_a_docker_planted_in_the_folder_is_never_run(tmp_path, monkeypatch):
    """Connecting happens unasked, so a cloned repository must not supply the program."""
    for name in ("docker", "docker.exe", "docker.bat", "docker.cmd"):
        (tmp_path / name).write_bytes(b"")
        (tmp_path / name).chmod(0o755)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join([str(empty), ".", ""]))

    async def spawn(*args, **kwargs):
        raise AssertionError(f"ran {args[0]}")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    manager = manager_with(tmp_path, make_engine(FakeDaemon()))
    assert await manager.auto_connect(trusted=False) == ["docker"]


async def test_connecting_unasked_never_asks_for_a_passphrase(tmp_path, monkeypatch):
    """In --plain mode the question would compete with the prompt for the keyboard."""
    from velune.providers import crypto

    monkeypatch.setattr(crypto.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(crypto, "_stdin_is_null_device", lambda: False)
    monkeypatch.setattr("getpass.getpass", lambda *a: pytest.fail("asked for a passphrase"))
    answers = []

    def ledger_key():
        answers.append(crypto._prompt_for_passphrase())
        return b"\x07" * 32

    daemon, path = FakeDaemon(), tmp_path / "records.json"
    # The key is only read when an earlier session left a record file for this daemon.
    earlier = DockerOwnershipStore("s0", tmp_path, path=path, key_provider=lambda: b"\x07" * 32)
    earlier.bind_daemon(daemon.client().info()["ID"])
    earlier._save()
    manager = manager_with(tmp_path, make_engine(daemon))
    store = manager.get("docker").store
    store._path, store._key_provider = path, ledger_key
    assert await manager.auto_connect(trusted=True) == ["docker"]
    assert answers and set(answers) == {None}


# ── Finding tools that are not on PATH ──────────────────────────────────────


def program(folder, name="git"):
    folder.mkdir()
    path = folder / (f"{name}.exe" if os.name == "nt" else name)
    path.write_bytes(b"")
    path.chmod(0o755)
    return folder


def test_a_tool_missing_from_path_is_found_and_only_appended(tmp_path, monkeypatch):
    other, installed = tmp_path / "other", program(tmp_path / "installed")
    other.mkdir()
    monkeypatch.setenv("PATH", str(other))
    assert tool_paths.find_installed_tools({"git": [tmp_path / "none", installed]}) == ["git"]
    assert os.environ["PATH"].split(os.pathsep) == [str(other), str(installed)]


def test_a_tool_already_on_path_wins(tmp_path, monkeypatch):
    mine, installed = program(tmp_path / "mine"), program(tmp_path / "installed")
    monkeypatch.setenv("PATH", str(mine))
    assert tool_paths.find_installed_tools({"git": [installed]}) == []
    assert os.environ["PATH"] == str(mine)


def test_windows_folders_are_the_installers_own():
    folders = tool_paths.install_folders(
        "win32", {"ProgramFiles": r"C:\Program Files", "LOCALAPPDATA": r"C:\Users\me\AppData\Local"}
    )
    assert [len(v) for v in folders.values()] == [2, 2]
    assert all(str(p).startswith("C:") for places in folders.values() for p in places)
