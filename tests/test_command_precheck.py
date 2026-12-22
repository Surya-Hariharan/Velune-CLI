"""A command that cannot run is refused with the real reason before anyone is asked to approve it."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from velune.core.errors.execution import SandboxError
from velune.execution import command_spec
from velune.execution.command_spec import ALLOWED_EXECUTABLES, CommandSpec, _is_trusted_compiler
from velune.execution.sandbox import SubprocessSandbox
from velune.kernel.config import ExecutionConfig
from velune.permissions import ExecutionMode
from velune.permissions.boundary import Boundary
from velune.permissions.policy import PolicyState, Verdict, authorize
from velune.tools.terminal.execute import ExecuteCommand


@pytest.fixture
def tool(tmp_path: Path) -> ExecuteCommand:
    sandbox = SubprocessSandbox(tmp_path, allowed_executables=sorted(ALLOWED_EXECUTABLES))
    return ExecuteCommand(sandbox=sandbox, workspace_path=str(tmp_path))


def decide(tool: ExecuteCommand, root: Path, mode=ExecutionMode.MANUAL, **args):
    return authorize(tool.describe_actions(args, Boundary(root)), PolicyState(mode=mode))


def test_the_allowlist_has_one_source_and_includes_the_cpp_compilers():
    assert set(ExecutionConfig().allowed_executables) == ALLOWED_EXECUTABLES
    assert {"gcc", "g++", "clang", "clang++"} <= ALLOWED_EXECUTABLES


@pytest.mark.parametrize("mode", list(ExecutionMode))
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cd /d C:/x && g++ calculator.cpp -o calculator", "one command per call"),
        ("cd src", "Set `directory`"),
        ("rustfmt x.rs", "allowed_executables"),
        ("python -c print(1)", "Inline-code"),
    ],
)
def test_a_command_that_cannot_run_is_refused_without_a_prompt(
    tool, tmp_path, mode, command, expected
):
    decision = decide(tool, tmp_path, mode, command=command)
    assert decision.verdict is Verdict.DENY
    assert expected in decision.reason


def test_a_missing_folder_is_reported_as_missing(tool, tmp_path):
    decision = decide(
        tool, tmp_path, ExecutionMode.AUTO, command="pytest", directory=str(tmp_path / "no" / "x")
    )
    assert decision.verdict is Verdict.DENY
    assert "folder not found" in decision.reason


def test_a_built_program_is_named_as_part_of_the_project(tool, tmp_path):
    (tmp_path / "calculator.exe").write_bytes(b"MZ")
    for command in ("calculator.exe", "./calculator"):
        assert "inside the project" in decide(tool, tmp_path, command=command).reason


def test_a_runnable_command_still_asks_in_manual_and_runs_in_auto(tool, tmp_path):
    assert decide(tool, tmp_path, command="python tool.py").verdict is Verdict.ASK
    auto = decide(tool, tmp_path, ExecutionMode.AUTO, command="python tool.py")
    assert auto.verdict is Verdict.ALLOW


def test_the_model_is_told_which_programs_can_run(tool):
    assert "g++" in tool.get_description()


@pytest.mark.parametrize(
    ("path", "trusted"),
    [
        (r"C:\MinGW\bin\g++.exe", True),
        (r"c:\mingw\bin\GCC.EXE", True),
        (r"C:\msys64\ucrt64\bin\clang++.exe", True),
        (r"C:\MinGW\bin\git.exe", False),
        (r"C:\MinGW\evil\gcc.exe", False),
        (r"C:\msys64\home\me\gcc.exe", False),
        (r"D:\MinGW\bin\gcc.exe", False),
    ],
)
def test_only_compilers_in_the_default_folders_are_trusted(path, trusted):
    assert _is_trusted_compiler(path, "win32") is trusted
    assert not _is_trusted_compiler(path, "linux")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folders")
def test_git_planted_in_mingw_is_still_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(command_spec.shutil, "which", lambda _name: r"C:\MinGW\bin\git.exe")
    with pytest.raises(SandboxError, match="untrusted path"):
        CommandSpec("git", ("status",), tmp_path).validate(ALLOWED_EXECUTABLES)


@pytest.mark.parametrize(
    ("command", "safe"),
    [
        ("git add .", True),
        ("ruff format .", True),
        ("tool --sync x", True),
        ("dd if=/dev/zero of=x", False),
        ("/bin/dd if=x", False),
        (r"c:\tools\dd.exe if=x", False),
        ("nc -l 80", False),
        ("format c:", False),
        ("format.com d: /q", False),
    ],
)
def test_the_last_resort_filter_matches_commands_not_substrings(tmp_path, command, safe):
    assert SubprocessSandbox(tmp_path, allowed_executables=[])._is_safe_command(command) is safe


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
async def test_an_approved_folder_outside_the_workspace_runs(tmp_path):
    """The session sandbox used to refuse the folder after the user had approved it."""
    from velune.permissions.gate import _ACTIVE_BOUNDARY

    workspace, other = tmp_path / "ws", tmp_path / "other"
    workspace.mkdir()
    other.mkdir()
    sandbox = SubprocessSandbox(workspace, allowed_executables=["git"])
    tool = ExecuteCommand(sandbox=sandbox, workspace_path=str(workspace))
    args = {"command": "git --version", "directory": str(other)}

    boundary = Boundary(workspace)
    assert authorize(tool.describe_actions(args, boundary), PolicyState()).verdict is Verdict.ASK
    token = _ACTIVE_BOUNDARY.set(boundary)
    try:
        with pytest.raises(Exception, match="not granted"):
            await tool.execute(**args)
        boundary.extra_roots.add(other.resolve())
        assert (await tool.execute(**args))["exit_code"] == 0
    finally:
        _ACTIVE_BOUNDARY.reset(token)
    assert sandbox.workspace_path == workspace.resolve()
