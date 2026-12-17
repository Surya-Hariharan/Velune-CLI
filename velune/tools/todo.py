"""``todo_write``: the model's live task checklist.

The model sends the whole list each time (content + status per item); Velune
shows it under the tool card so the user can follow multi-step work. It only
changes in-memory session state, so it needs no permission and runs in every
execution mode, PLAN included. The list is cleared when the conversation is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from velune.tools.base.tool import BaseTool

STATUSES = ("pending", "in_progress", "completed")
MAX_ITEMS = 50
MAX_ITEM_CHARS = 300

MARKS = {"pending": "☐", "in_progress": "◐", "completed": "☒"}


@dataclass(frozen=True)
class TodoItem:
    content: str
    status: str


def parse_todos(raw: Any) -> list[TodoItem]:
    """Validate the model's list. Raises ``ValueError`` with a message it can act on."""
    if isinstance(raw, dict) and "todos" in raw:
        raw = raw["todos"]
    if not isinstance(raw, list):
        raise ValueError("todos must be a list of {content, status} objects")
    if len(raw) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} todos; group smaller steps together")
    items: list[TodoItem] = []
    for index, entry in enumerate(raw, start=1):
        if isinstance(entry, str):
            entry = {"content": entry, "status": "pending"}
        if not isinstance(entry, dict):
            raise ValueError(f"todo {index} must be an object with content and status")
        content = " ".join(str(entry.get("content") or "").split())
        if not content:
            raise ValueError(f"todo {index} has no content")
        status = str(entry.get("status") or "pending").strip().lower().replace("-", "_")
        if status not in STATUSES:
            raise ValueError(
                f"todo {index} has status {status!r}; use one of {', '.join(STATUSES)}"
            )
        items.append(TodoItem(content[:MAX_ITEM_CHARS], status))
    if sum(1 for i in items if i.status == "in_progress") > 1:
        raise ValueError("only one todo may be in_progress at a time")
    return items


def render_lines(items: list[TodoItem]) -> list[str]:
    return [f"{MARKS[i.status]} {i.content}" for i in items]


def progress(items: list[TodoItem]) -> str:
    done = sum(1 for i in items if i.status == "completed")
    current = next((i.content for i in items if i.status == "in_progress"), "")
    text = f"{done}/{len(items)} done"
    return f"{text} · {current[:60]}" if current else text


class TodoWrite(BaseTool):
    def __init__(self) -> None:
        self.items: list[TodoItem] = []

    def get_name(self) -> str:
        return "todo_write"

    def get_description(self) -> str:
        return (
            "Create or update your task checklist for the current request; the user sees it "
            "live. Send the complete list every time. Use it for work with 3 or more steps: "
            "mark one item in_progress before starting it and completed as soon as it is done. "
            "Skip it for simple one-step requests."
        )

    def get_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "description": "The full checklist, in order",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "What to do"},
                            "status": {"type": "string", "enum": list(STATUSES)},
                        },
                        "required": ["content", "status"],
                    },
                }
            },
            "required": ["todos"],
        }

    def describe_actions(self, args: dict[str, Any], boundary: Any) -> list[Any]:
        from velune.permissions.actions import Action, ActionType

        return [Action(ActionType.READ, "<todo_write>", "update the task checklist")]

    def reset(self) -> None:
        self.items = []

    async def execute(self, todos: Any = None, **_: Any) -> str:
        items = parse_todos(todos)
        self.items = items
        if not items:
            return "Todo list cleared."
        return f"Todo list updated ({progress(items)}):\n" + "\n".join(render_lines(items))
