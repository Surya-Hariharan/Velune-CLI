"""todo_write: validation, rendering, permissions and reset with the conversation."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from velune.tools.todo import TodoWrite, parse_todos, progress, render_lines


def _todos(*pairs):
    return [{"content": c, "status": s} for c, s in pairs]


def test_execute_sets_items_and_reports_progress():
    tool = TodoWrite()
    out = asyncio.run(
        tool.execute(
            todos=_todos(
                ("read code", "completed"), ("write fix", "in_progress"), ("test", "pending")
            )
        )
    )
    assert "1/3 done · write fix" in out
    assert [i.status for i in tool.items] == ["completed", "in_progress", "pending"]
    assert render_lines(tool.items)[0] == "☒ read code"


def test_empty_list_clears():
    tool = TodoWrite()
    asyncio.run(tool.execute(todos=_todos(("a", "pending"))))
    assert asyncio.run(tool.execute(todos=[])) == "Todo list cleared."
    assert tool.items == []


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not a list", "must be a list"),
        ([{"content": "", "status": "pending"}], "no content"),
        ([{"content": "x", "status": "done"}], "use one of"),
        (_todos(("a", "in_progress"), ("b", "in_progress")), "only one"),
        ([42], "must be an object"),
        ([{"content": "x", "status": "pending"}] * 51, "at most"),
    ],
)
def test_invalid_input_explains_itself(raw, message):
    with pytest.raises(ValueError, match=message):
        parse_todos(raw)


def test_lenient_forms_are_accepted():
    items = parse_todos(["plain string", {"content": "x", "status": "In-Progress"}])
    assert [i.status for i in items] == ["pending", "in_progress"]
    assert parse_todos({"todos": [{"content": "y", "status": "pending"}]})[0].content == "y"


def test_failed_update_keeps_previous_list():
    tool = TodoWrite()
    asyncio.run(tool.execute(todos=_todos(("keep me", "pending"))))
    with pytest.raises(ValueError):
        asyncio.run(tool.execute(todos=[{"content": "x", "status": "bogus"}]))
    assert tool.items[0].content == "keep me"


@pytest.mark.parametrize("mode", ["MANUAL", "PLAN", "AUTO"])
def test_allowed_without_asking_in_every_mode(mode, tmp_path):
    from velune.permissions.policy import ExecutionMode, PolicyState, Verdict, authorize

    state = PolicyState()
    state.mode = ExecutionMode[mode]
    actions = TodoWrite().describe_actions({"todos": []}, None)
    assert authorize(actions, state).verdict is Verdict.ALLOW


def test_card_summary_and_bad_payload():
    from velune.cli.handlers.tool_chat import _summarize_result

    data = {"arguments": {"todos": _todos(("a", "completed"), ("b", "pending"))}, "result": "x"}
    assert _summarize_result("todo_write", data, None, "")[0][1] == "1/2 done"
    # an errored call falls back to the generic error row
    err = {"error": True, "result": "Error: bad status", "arguments": {"todos": "junk"}}
    assert "bad status" in _summarize_result("todo_write", err, None, "")[0][1]


def test_progress_text():
    assert progress(parse_todos(_todos(("a", "pending")))) == "0/1 done"


def test_registered_in_the_default_registry():
    from velune.tools import subsystems

    assert "TodoWrite()" in open(subsystems.__file__, encoding="utf-8").read()


def test_reset_todos_and_slash_listing():
    from velune.cli.handlers.memory import cmd_todos
    from velune.cli.handlers.tool_chat import reset_todos

    tool = TodoWrite()
    asyncio.run(tool.execute(todos=_todos(("step one", "in_progress"))))
    registry = SimpleNamespace(get=lambda name: tool if name == "todo_write" else None)
    lines: list[str] = []
    repl = SimpleNamespace(
        container=SimpleNamespace(get=lambda key: registry),
        console=SimpleNamespace(print=lambda *a, **k: lines.append(" ".join(map(str, a)))),
    )
    asyncio.run(cmd_todos(repl, ""))
    assert any("step one" in line for line in lines)
    reset_todos(repl)
    assert tool.items == []
    lines.clear()
    asyncio.run(cmd_todos(repl, ""))
    assert any("No checklist" in line for line in lines)


def test_reset_todos_without_registry_is_safe():
    from velune.cli.handlers.tool_chat import reset_todos

    def boom(key):
        raise KeyError(key)

    reset_todos(SimpleNamespace(container=SimpleNamespace(get=boom)))
