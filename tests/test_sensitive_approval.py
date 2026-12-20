"""High-risk and outside-workspace actions run only after an explicit "allow" choice."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from velune.cli import interactive
from velune.cli.handlers.tool_chat import _prompt_sensitive
from velune.cli.inline_flow import InlineFlow
from velune.cli.interactive.widgets import Option
from velune.permissions.gate import Approval


async def _answer(monkeypatch, value, *, outside=True):
    async def fake(title, options, **kw):
        assert kw["docked"], "the question must not cover what it asks about"
        return value

    monkeypatch.setattr(interactive, "is_interactive_tty", lambda: True)
    monkeypatch.setattr(interactive, "single_select", fake)
    action = SimpleNamespace(describe=lambda: "CREATE FILE /outside.txt", reason="")
    return await _prompt_sensitive(
        SimpleNamespace(console=Console(file=io.StringIO())),
        SimpleNamespace(pause_status=lambda: None),
        "write_file",
        SimpleNamespace(outside_workspace=outside, actions=[action]),
    )


@pytest.mark.parametrize("outside", [True, False])
@pytest.mark.parametrize(
    "value", [interactive.BACK, interactive.CANCEL, None, "deny", "bogus", True]
)
async def test_anything_but_an_allow_choice_is_refused(monkeypatch, value, outside):
    """Esc answers BACK, which used to count as "allow once"."""
    assert await _answer(monkeypatch, value, outside=outside) is Approval.DENY


async def test_explicit_choices_allow(monkeypatch):
    assert await _answer(monkeypatch, "once") is Approval.ALLOW_ONCE
    assert await _answer(monkeypatch, "task") is Approval.ALLOW_TASK


def test_a_docked_question_is_a_row_of_its_own_and_shows_full_labels():
    from velune.cli.inline_flow import _SelectStage
    from velune.cli.interactive.widgets.palette_select import PaletteSelectWidget

    label = "Always — allow edit_file for this session"
    widget = PaletteSelectWidget(title="Allow?", options=[Option("n", "No"), Option("a", label)])
    flow = InlineFlow()
    flow._stage = _SelectStage(widget, docked=True)
    assert flow.docked_container().filter()
    assert not flow.container().filter()
    assert label in "".join(text for _, text in flow._render_results())

    flow._stage = _SelectStage(widget)
    assert flow.container().filter()
    assert not flow.docked_container().filter()
