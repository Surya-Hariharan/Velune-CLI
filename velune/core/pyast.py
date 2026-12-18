"""Walking only the statements of a Python syntax tree.

Definitions, imports, assignments and docstrings are all statements, and a statement only ever
sits in the body of another one, never inside an expression. Expressions are most of a tree, so
a search for statements that skips them gives the same answer for a fraction of the work.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

# What can hold a statement list without being a statement itself.
_HOLDERS: tuple[type[ast.AST], ...] = (ast.stmt, ast.excepthandler, ast.match_case)


def child_statements(node: ast.AST) -> Iterator[ast.AST]:
    """The statements (and ``except``/``case`` blocks) directly inside *node*, in source order."""
    for name in node._fields:
        value = getattr(node, name, None)
        if isinstance(value, list) and value and isinstance(value[0], _HOLDERS):
            yield from value


def walk_statements(tree: ast.AST) -> Iterator[ast.AST]:
    """*tree* and every statement below it, in no particular order."""
    pending = [tree]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(child_statements(node))


def parse_or_none(code: str) -> ast.Module | None:
    """The syntax tree of *code*, or None when it is not valid Python."""
    try:
        return ast.parse(code)
    except Exception:  # SyntaxError, ValueError (null bytes), RecursionError, MemoryError
        return None
