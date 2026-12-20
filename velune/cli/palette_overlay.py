"""Where the command, model and theme palettes float over the prompt."""

from __future__ import annotations

from prompt_toolkit import PromptSession
from prompt_toolkit.layout.containers import AnyContainer, Float, FloatContainer


def overlay(session: PromptSession, palette: AnyContainer) -> None:
    """Float ``palette`` over the session's own layout."""
    session.layout.container = FloatContainer(
        content=session.layout.container,
        floats=[
            Float(
                content=palette,
                left=2,
                right=2,
                top=1,
                height=18,
                allow_cover_cursor=True,
                z_index=20,
            )
        ],
    )
