"""A small context window gets only the tools it has room for."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from velune.cli.handlers.tool_chat import (
    _BASIC_TOOLS,
    _offered_tools,
    tool_definition_tokens,
    tool_loop_available,
)
from velune.cli.modes import SessionMode
from velune.context.budget import ContextBudget
from velune.orchestration.tool_loop import ToolLoopRunner

from ._fs_registry import production_registry


class _Mcp:
    def all_tools(self):
        raise AssertionError("MCP tools are not offered in a small window")


def _repl(tmp_path):
    registry = production_registry(tmp_path)
    return SimpleNamespace(
        runtime=SimpleNamespace(config=None),
        container=SimpleNamespace(get=lambda key: registry),
        _tools_unsupported_models=set(),
        _mcp_registry=_Mcp(),
    )


def _model(window):
    return SimpleNamespace(
        provider_id="test", model_id="m", context_length=window, metadata={}, is_local=True
    )


PROVIDER = SimpleNamespace(
    provider_id="test",
    get_capabilities=lambda: SimpleNamespace(supports_function_calling=True),
)


@pytest.mark.parametrize("window", [4_096, 6_000])
def test_the_basic_tools_and_the_prompt_fit_together(tmp_path, window):
    tools = tool_definition_tokens(_repl(tmp_path), _model(window), PROVIDER)
    assert 0 < tools <= window // 3, "the prompt budget reserves at most a third for tools"
    budget = ContextBudget.for_chat(SessionMode.NORMAL, window, reserved_tokens=tools)
    assert budget.total_tokens + tools <= window


def test_a_small_window_gets_exactly_the_basic_tools(tmp_path):
    runner = ToolLoopRunner(
        PROVIDER,
        production_registry(tmp_path),
        mcp_registry=_Mcp(),
        only=_offered_tools(_model(4_096)),
    )
    assert {d["function"]["name"] for d in runner.build_tool_definitions()} == _BASIC_TOOLS


@pytest.mark.parametrize("window", [0, 8_192, 128_000])
def test_larger_and_unknown_windows_get_every_tool(window):
    assert _offered_tools(_model(window)) is None


def test_a_tiny_window_uses_plain_chat(tmp_path):
    assert not tool_loop_available(_repl(tmp_path), _model(2_048), PROVIDER)
    assert tool_loop_available(_repl(tmp_path), _model(4_096), PROVIDER)
