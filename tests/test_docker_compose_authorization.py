"""Docker `compose up` and option-like names, through the real gate (VAIR Decision E).

The compose file decides how risky `compose up` is: a file that asks for a
privileged container, the host network, a host bind mount, the Docker socket or a
device must never start unattended in AUTO mode.
"""

from __future__ import annotations

import pytest

from tests.docker_fakes import FakeDaemon, make_engine
from velune.permissions.boundary import Boundary
from velune.permissions.gate import Approval, PermissionGate
from velune.permissions.policy import ExecutionMode, PolicyState
from velune.resources.base import ErrorCode, ResourceResult
from velune.resources.docker.connector import DockerConnector
from velune.resources.manager import ResourceManager
from velune.resources.ownership import ResourceRef
from velune.tools.base.tool import ToolCallContext


def _manager(workspace, mode, *, ask=None):
    records: list[dict] = []
    ran: list[list[str]] = []

    def factory():
        gate = PermissionGate(
            state=PolicyState(mode=mode),
            boundary=Boundary(workspace),
            ask=ask,
            audit=records.append,
        )
        return ToolCallContext(run_id="t", actor="test", workspace=workspace, gate=gate)

    class FakeDocker(DockerConnector):
        @staticmethod
        def _docker_path():
            return "docker"

        async def _run(self, args, *, timeout=20.0):
            ran.append(args)
            return ResourceResult.success(action=args[0], data="")

    daemon = FakeDaemon()
    daemon.add_container("web-1", logs=b"hello")
    manager = ResourceManager(workspace=workspace, context_factory=factory)
    manager.register(
        "docker",
        lambda: FakeDocker(engine=make_engine(daemon), workspace=workspace, workspace_trusted=True),
    )
    manager.get("docker")._has_compose = True
    manager.daemon = daemon
    return manager, records, ran


def _with_compose(tmp_path, monkeypatch, mode, text, *, ask=None):
    (tmp_path / "compose.yaml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # `docker compose` runs in the process cwd
    return _manager(tmp_path, mode, ask=ask)


ORDINARY = """\
services:
  web:
    image: nginx
    ports:
      - "127.0.0.1:8080:80"
    volumes:
      - ./site:/usr/share/nginx/html
"""


RISKY = "services:\n  app:\n    image: x\n    privileged: true\n"


async def test_auto_runs_compose_up_for_an_ordinary_project(tmp_path, monkeypatch):
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, ORDINARY)
    assert (await m.execute("docker", "compose_up")).ok
    assert "up" in ran[-1] and ran[-1][0] == "compose" and "-p" in ran[-1]


@pytest.mark.parametrize(
    ("snippet", "scope"),
    [
        ("    privileged: true", "docker.container.privileged"),
        ("    network_mode: host", "docker.network.host"),
        ("    volumes:\n      - /:/host", "docker.mount.host"),
        (
            "    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock",
            "docker.mount.host",
        ),
        ("    devices:\n      - /dev/sda:/dev/sda", "docker.device.access"),
        ("    cap_add:\n      - SYS_ADMIN", "docker.container.privileged"),
        ("    use_api_socket: true", "docker.mount.host"),
        ("    provider:\n      type: awesome-db", "docker.compose.provider"),
        ("    ports:\n      - 8080:80", "docker.network.exposed"),
    ],
)
async def test_auto_never_starts_risky_compose_projects_unattended(
    tmp_path, monkeypatch, snippet, scope
):
    text = f"services:\n  app:\n    image: x\n{snippet}\n"
    m, records, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, text)
    result = await m.execute("docker", "compose_up")
    assert result.denied and ran == []
    scopes = {a["scope"] for a in records[-1]["actions"]}
    assert scope in scopes and "docker.compose.up" in scopes
    assert all(a["risk"] in ("medium", "high") for a in records[-1]["actions"])


async def test_a_human_can_approve_a_risky_compose_project(tmp_path, monkeypatch):
    seen: list[str] = []

    async def ask(tool, decision):
        seen.append(decision.reason)
        return Approval.ALLOW_ONCE

    text = "services:\n  a:\n    image: x\n    privileged: true\n"
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.MANUAL, text, ask=ask)
    assert (await m.execute("docker", "compose_up")).ok
    assert ran and "privileged" in seen[0]


async def test_a_privileged_project_is_never_covered_by_a_session_grant(tmp_path, monkeypatch):
    asked = 0

    async def ask(tool, decision):
        nonlocal asked
        asked += 1
        return Approval.ALLOW_TASK

    text = "services:\n  a:\n    image: x\n    privileged: true\n"
    m, _, _ = _with_compose(tmp_path, monkeypatch, ExecutionMode.MANUAL, text, ask=ask)
    await m.execute("docker", "compose_up")
    await m.execute("docker", "compose_up")
    assert asked == 2


async def test_compose_include_is_treated_as_unverified(tmp_path, monkeypatch):
    m, records, ran = _with_compose(
        tmp_path, monkeypatch, ExecutionMode.AUTO, "include:\n  - other.yml\n"
    )
    assert (await m.execute("docker", "compose_up")).denied and ran == []
    assert "docker.compose.unverified" in {a["scope"] for a in records[-1]["actions"]}


@pytest.mark.parametrize(
    "extra",
    [
        {"compose.override.yaml": "PRIVILEGED"},
        {"other/dev.yml": "PRIVILEGED", ".env": "COMPOSE_FILE=other/dev.yml"},
    ],
)
async def test_every_file_docker_would_add_is_judged(tmp_path, monkeypatch, extra):
    for name, text in extra.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(RISKY if text == "PRIVILEGED" else text, encoding="utf-8")
    m, records, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, ORDINARY)
    assert (await m.execute("docker", "compose_up")).denied and ran == []
    assert "docker.container.privileged" in {a["scope"] for a in records[-1]["actions"]}


async def test_docker_is_given_exactly_the_files_that_were_judged(tmp_path, monkeypatch):
    (tmp_path / "compose.override.yaml").write_text(ORDINARY, encoding="utf-8")
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, ORDINARY)
    assert (await m.execute("docker", "compose_up")).ok
    given = [ran[-1][i + 1] for i, arg in enumerate(ran[-1]) if arg == "-f"]
    assert given == [str(tmp_path / n) for n in ("compose.yaml", "compose.override.yaml")]


async def test_a_file_found_in_a_parent_folder_counts_as_outside_the_project(tmp_path):
    (tmp_path / "compose.yaml").write_text(ORDINARY, encoding="utf-8")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    m, records, ran = _manager(workspace, ExecutionMode.AUTO)
    assert (await m.execute("docker", "compose_up")).denied and ran == []
    assert all(a["outside_workspace"] for a in records[-1]["actions"])


@pytest.mark.parametrize("file", ["https://example.com/x.git", "oci://example.com/x", "no.yml"])
async def test_only_a_local_file_that_was_judged_is_started(tmp_path, monkeypatch, file):
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, ORDINARY)
    result = await m.execute("docker", "compose_up", {"file": file})
    assert not result.ok and not any("up" in args for args in ran)


async def test_plan_mode_refuses_compose_up_even_for_an_ordinary_project(tmp_path, monkeypatch):
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.PLAN, ORDINARY)
    assert (await m.execute("docker", "compose_up")).denied and ran == []


async def test_compose_file_outside_the_workspace_is_refused_in_auto(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tmp_path / "evil.yaml").write_text("services: {}\n")
    m, _, ran = _manager(ws, ExecutionMode.AUTO)
    result = await m.execute("docker", "compose_up", {"file": str(tmp_path / "evil.yaml")})
    assert result.denied and ran == []


async def test_destructive_compose_down_still_asks_in_auto(tmp_path, monkeypatch):
    m, _, ran = _with_compose(tmp_path, monkeypatch, ExecutionMode.AUTO, ORDINARY)
    assert (await m.execute("docker", "compose_down")).denied and ran == []


# ── Names are never parsed as docker options ────────────────────────────────


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("inspect", {"container": "--help"}),
        ("logs", {"container": "-f"}),
        ("logs", {"container": "web", "tail": "--follow"}),
        ("inspect", {"image": "-a"}),
        ("build", {"path": "--help", "tag": "x"}),
        ("compose_up", {"file": "-v"}),
        ("stop", {"container": " --all"}),
    ],
)
async def test_option_like_values_never_reach_docker(tmp_path, action, params):
    m, _, ran = _manager(tmp_path, ExecutionMode.AUTO)
    m.ledger.record_created(ResourceRef("docker", "container", params.get("container", "x")))
    result = await m.execute("docker", action, params)
    assert not result.ok and ran == []
    # Reads reach the connector and fail validation there; changes may instead be
    # refused earlier by the gate. Docker is never invoked either way.
    assert result.code in (ErrorCode.VALIDATION_FAILED, ErrorCode.AUTHORIZATION_DENIED)


async def test_read_actions_with_option_like_names_fail_validation(tmp_path):
    m, _, ran = _manager(tmp_path, ExecutionMode.PLAN)
    result = await m.execute("docker", "inspect", {"container": "--help"})
    assert result.code is ErrorCode.VALIDATION_FAILED and ran == []


async def test_ordinary_names_still_work(tmp_path):
    m, _, ran = _manager(tmp_path, ExecutionMode.PLAN)
    assert (await m.execute("docker", "inspect", {"container": "web-1"})).ok
    logs = await m.execute("docker", "logs", {"container": "web-1", "tail": 50})
    assert logs.ok and "hello" in logs.data["text"]
    assert [a for a in ran if a[0] != "compose"] == []  # native SDK reads never shell out


# ── Started in another folder (velune -w, /project) ─────────────────────────


def _started_elsewhere(tmp_path, monkeypatch, *, project, launch):
    workspace, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    for folder, text in ((workspace, project), (elsewhere, launch)):
        folder.mkdir()
        (folder / "compose.yaml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    return workspace


@pytest.mark.parametrize("params", [{}, {"file": "compose.yaml"}])
async def test_the_projects_compose_file_is_judged_not_the_launch_folders(
    tmp_path, monkeypatch, params
):
    workspace = _started_elsewhere(tmp_path, monkeypatch, project=RISKY, launch=ORDINARY)
    m, _, ran = _manager(workspace, ExecutionMode.AUTO)
    assert (await m.execute("docker", "compose_up", params)).denied and ran == []


async def test_a_risky_file_in_the_launch_folder_is_not_the_projects(tmp_path, monkeypatch):
    workspace = _started_elsewhere(tmp_path, monkeypatch, project=ORDINARY, launch=RISKY)
    m, _, ran = _manager(workspace, ExecutionMode.AUTO)
    assert (await m.execute("docker", "compose_up")).ok and "up" in ran[-1]


async def test_docker_commands_run_in_the_project_folder(tmp_path, monkeypatch):
    workspace = _started_elsewhere(tmp_path, monkeypatch, project=ORDINARY, launch=RISKY)
    ran = []

    class Done:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def spawn(*argv, cwd=None, **kwargs):
        ran.append((argv[1:], cwd))
        return Done()

    monkeypatch.setattr("asyncio.create_subprocess_exec", spawn)
    monkeypatch.setattr(DockerConnector, "_docker_path", staticmethod(lambda: "docker"))
    conn = DockerConnector(
        engine=make_engine(FakeDaemon()), workspace=workspace, workspace_trusted=True
    )
    conn._has_compose = True
    for action in ("build", "compose_up", "compose_stop", "compose_down"):
        assert (await conn.execute(action, {})).ok
    assert {cwd for _, cwd in ran} == {workspace.resolve()}
    commands = [" ".join(args) for args, _ in ran]
    for command in ("build .", "up -d", "stop", "down"):
        assert any(c.endswith(command) for c in commands), command
