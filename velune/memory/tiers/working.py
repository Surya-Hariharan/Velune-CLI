"""Working Memory Tier (Tier 1).

Fast, in-process storage for the active session, conversation turns,
and transient execution logs.

Phase 1 repairs:
  * Session isolation: each ``WorkingMemoryTier`` instance is bound to an
    explicit ``session_id``.  Only turns belonging to that session are
    returned by ``get_turns()`` and ``get_recent_turns()``.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger("velune.memory.tiers.working")


class MemoryTurn(BaseModel):
    """A single turn in the working memory."""

    role: str
    content: str
    timestamp: float = Field(default_factory=time.time)
    metadata: dict[str, Any] = Field(default_factory=dict)
    session_id: str = Field(default="default")


class WorkingMemoryTier:
    """Tier 1: Fast, in-memory transient store for the active session.

    Parameters
    ----------
    session_id:
        Logical identifier for this session.  Used to namespace turns so
        that multiple ``WorkingMemoryTier`` instances within the same
        process never accidentally share data.
    """

    def __init__(
        self,
        session_id: str = "default",
    ) -> None:
        self._session_id = session_id
        self._turns: list[MemoryTurn] = []
        self._execution_logs: list[dict[str, Any]] = []
        self._created_at: float = time.time()

    # ------------------------------------------------------------------
    # Session metadata
    # ------------------------------------------------------------------

    @property
    def session_id(self) -> str:
        """The session this tier is bound to."""
        return self._session_id

    # ------------------------------------------------------------------
    # Turn management
    # ------------------------------------------------------------------

    def bind_session(self, session_id: str) -> None:
        """Adopt *session_id* as this tier's session.

        The tier is constructed at Tier-1 warm-up, before the REPL's episodic
        session exists, so it starts on the placeholder ``"default"``. Without
        this, every session in the process shared one undifferentiated bucket
        and ``get_turns()``'s session filter was decorative. Turns already
        recorded under the placeholder are re-stamped so binding never orphans
        the turns that came before it.
        """
        if not session_id or session_id == self._session_id:
            return
        previous = self._session_id
        self._session_id = session_id
        for turn in self._turns:
            if turn.session_id == previous:
                turn.session_id = session_id
        logger.debug("Working memory bound to session %s (was %s)", session_id, previous)

    def add_turn(
        self,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> None:
        """Add a conversation turn to working memory."""
        turn = MemoryTurn(
            role=role,
            content=content,
            metadata=metadata or {},
            session_id=session_id or self._session_id,
        )
        self._turns.append(turn)
        logger.debug("Added turn to working memory [session=%s role=%s]", turn.session_id, role)

    def get_turns(self) -> list[MemoryTurn]:
        """Get all turns for this session in chronological order."""
        return [t for t in self._turns if t.session_id == self._session_id]

    def get_recent_turns(self, limit: int = 10) -> list[MemoryTurn]:
        """Get the N most recent conversation turns for this session."""
        session_turns = self.get_turns()
        return session_turns[-limit:]

    def clear(self) -> None:
        """Clear all active working memory structures."""
        self._turns.clear()
        self._execution_logs.clear()
        logger.info("Cleared working memory tier [session=%s].", self._session_id)
