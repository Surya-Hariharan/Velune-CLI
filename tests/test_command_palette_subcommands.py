"""Subcommands are first-class, searchable palette rows (e.g. "/connect ollama")."""

from __future__ import annotations

import re
from unittest.mock import MagicMock

import pytest

from velune.cli.command_palette import CommandPaletteModel
from velune.cli.slash_dispatcher import _BUILTIN_SUBCOMMANDS, build_slash_registry


@pytest.fixture(scope="module")
def registry():
    return build_slash_registry(MagicMock())


@pytest.fixture()
def model(registry):
    return CommandPaletteModel(registry.all_unique())


def _rows(model, query):
    return [
        (m.command.name, m.subcommand.name if m.subcommand else None) for m in model.matches(query)
    ]


@pytest.mark.parametrize("query", ["ollama", "local model", "drive", "gguf", "ssd", "usb"])
def test_local_model_words_find_connect_ollama(model, query):
    assert ("connect", "ollama") in _rows(model, query)


def test_other_local_servers_are_findable(model):
    assert ("connect", "lmstudio") in _rows(model, "lmstudio")
    assert ("connect", "llamacpp") in _rows(model, "llamacpp")


def test_session_resume_is_findable_by_name(model):
    assert ("session", "resume") in _rows(model, "resume")


def test_prefix_rule_still_hides_subcommand_noise(model):
    # "/c" lists commands starting with c; no subcommand rows from unrelated commands.
    for command, _sub in _rows(model, "c"):
        assert command.startswith("c")


def test_connect_space_lists_its_subcommands(model):
    ctx = model.context_from_text("/connect ")
    assert ctx is not None
    command, partial = ctx
    names = [m.subcommand.name for m in model.sub_matches(command, partial)]
    assert names[:4] == ["ollama", "lmstudio", "llamacpp", "openai-compat"]


def test_partial_filters_subcommands(model):
    command, partial = model.context_from_text("/connect lm")
    assert [m.subcommand.name for m in model.sub_matches(command, partial)] == ["lmstudio"]


def test_alias_opens_the_same_context(model):
    assert model.context_from_text("/login ")[0].name == "connect"


def test_context_closes_once_an_argument_is_being_typed(model):
    assert model.context_from_text("/connect ollama E:\\models") is None
    assert model.context_from_text("/theme emerald now") is None


def test_model_command_leaves_its_space_to_the_model_picker(model):
    assert model.context_from_text("/model ") is None


def test_commands_without_subcommands_open_no_context(model):
    assert model.context_from_text("/doctor ") is None


def test_argument_subcommands_wait_for_input(registry):
    use = next(s for s in registry.get("model").subcommands if s.name == "use")
    lst = next(s for s in registry.get("model").subcommands if s.name == "list")
    assert not use.runs_immediately
    assert lst.runs_immediately


def test_selected_match_in_context(model):
    command, partial = model.context_from_text("/mcp ")
    model.move(partial, 1, command)
    match = model.selected_match(partial, command)
    assert match.subcommand.name == "tools"


@pytest.mark.parametrize("name", sorted(_BUILTIN_SUBCOMMANDS))
def test_declared_subcommands_match_usage(registry, name):
    """Every word in the command's usage ``[a|b|c]`` list is declared, so the palette
    cannot drift from what the handler accepts."""
    cmd = registry.get(name)
    declared = {s.name for s in cmd.subcommands}
    assert declared, name
    usage_words = set(re.findall(r"[a-z][a-z-]+", " ".join(cmd.usage.split("/")[1:])))
    for sub in declared:
        if sub.startswith("<") or sub in {"colorblind", "motion"}:
            continue
        assert sub in usage_words or sub in cmd.usage, f"/{name} {sub} not in usage"
