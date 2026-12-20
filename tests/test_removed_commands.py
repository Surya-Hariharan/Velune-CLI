"""Commands that duplicated another one are gone, and say what to use instead."""

from __future__ import annotations

import shlex
import subprocess
import sys

import pytest
import typer

from velune.cli.registry import REMOVED_COMMANDS, removed_command


@pytest.fixture(scope="module")
def tree() -> dict:
    """Every command as nested dicts of names."""
    from velune.cli.app import create_app

    def walk(command) -> dict:
        return {name: walk(sub) for name, sub in getattr(command, "commands", {}).items()}

    return walk(typer.main.get_command(create_app()))


def _exists(tree: dict, words: list[str]) -> bool:
    """True if *words* call a command; what follows its name are its arguments."""
    for word in words:
        if not tree or word.startswith("-"):
            return True
        if word not in tree:
            return False
        tree = tree[word]
    return True


@pytest.mark.parametrize("old", REMOVED_COMMANDS, ids=" ".join)
def test_removed_commands_are_gone_and_point_to_a_real_one(tree, old):
    node: dict | None = tree
    for word in old:
        node = None if node is None else node.get(word)
    assert node is None
    name, new = removed_command([*old, "x"])
    assert name == "velune " + " ".join(old)
    assert _exists(tree, shlex.split(new)[1:])


@pytest.mark.parametrize(
    "args", [[], ["doctor"], ["doctor", "--json"], ["provider", "test", "groq"], ["ask", "health"]]
)
def test_other_commands_are_left_alone(args):
    assert removed_command(args) is None


def test_the_message_comes_before_anything_starts():
    result = subprocess.run(
        [sys.executable, "-m", "velune", "doctor", "check"],
        capture_output=True, text=True, encoding="utf-8",
    )  # fmt: skip
    assert result.returncode == 2
    assert "Use: velune doctor" in result.stderr


def test_hints_only_name_commands_that_exist(tree):
    """Every `velune ...` a user is told to type must work."""
    from velune.cli.guidance import _GUIDANCE

    for steps in _GUIDANCE.values():
        for _label, command, _why in steps:
            if command.startswith("velune "):
                assert _exists(tree, command.split()[1:]), command
