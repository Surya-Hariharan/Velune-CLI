"""Formal context budget allocation system.

Defines token budget constraints for each session mode and allocates
budget across retrieval, working memory, and system overhead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from velune.cli.modes import SessionMode


#: Most tokens NORMAL mode sends to a cloud model per request, where every token is billed.
NORMAL_CLOUD_TOKENS = 16_384


@dataclass(frozen=True)
class ContextBudget:
    """Token budget allocation across context sections.

    Frozen dataclass enforcing immutability once created. Budget is
    split proportionally across retrieval, working memory, system overhead,
    and output reservation based on the active SessionMode.
    """

    total_tokens: int
    retrieval_allocation: int
    working_memory_allocation: int
    output_reservation: int
    system_allocation: int = 512

    @classmethod
    def for_chat(
        cls,
        mode: SessionMode,
        model_context_window: int,
        retrieval_bias: float = 0.55,
        reserved_tokens: int = 0,
        local: bool = False,
    ) -> ContextBudget:
        """Create a budget for an interactive chat turn.

        Chat differs from council context assembly in one way: the output
        reservation must be generous enough for a full assistant reply (the
        council's 2048-token cap is tuned for structured phase outputs). The
        input side (``usable_tokens``) bounds how much conversation history +
        retrieved context may be sent, so a small local model is never handed
        more than its window and a large model is not artificially capped.

        Args:
            mode: SessionMode (OPTIMUS, NORMAL, or GODLY)
            model_context_window: Model's reported context length in tokens
            retrieval_bias: Fraction of usable tokens given to retrieval vs.
                working memory, clamped to [0.2, 0.8]. Defaults to 0.55 — the
                original fixed split — so existing callers are unaffected.
                Callers can bias this per query intent, e.g. higher for
                intents that need more retrieved material (SEARCH,
                DEPENDENCY_ANALYSIS), lower for intents that lean on
                conversational continuity (DEBUG).
            reserved_tokens: Part of the window already spoken for (tool
                definitions). At most a third is taken, and never below 1,024
                tokens, so that a small window still has room for the conversation.
            local: The model runs on this computer, where a longer prompt costs no money
                and its window was already sized to the hardware: NORMAL uses all of it.

        Returns:
            ContextBudget sized for a chat turn in the given mode.
        """
        from velune.cli.modes import SessionMode

        window = max(1024, int(model_context_window or 8192))
        window -= min(max(0, reserved_tokens), window // 3, window - 1024)
        if mode == SessionMode.OPTIMUS:
            total = min(4096, window)
        elif mode == SessionMode.GODLY or local:
            total = window
        else:  # NORMAL or unknown
            total = min(NORMAL_CLOUD_TOKENS, window)

        system_alloc = 512
        output_reserve = min(4096, max(256, total // 4))
        usable = total - output_reserve - system_alloc
        if usable < 256:
            # Tiny windows: shrink the reply reservation before starving input.
            output_reserve = max(256, total // 2 - system_alloc)
            usable = max(128, total - output_reserve - system_alloc)

        bias = min(0.8, max(0.2, retrieval_bias))

        return cls(
            total_tokens=total,
            retrieval_allocation=int(usable * bias),
            working_memory_allocation=int(usable * (1.0 - bias)),
            system_allocation=system_alloc,
            output_reservation=output_reserve,
        )

    @property
    def usable_tokens(self) -> int:
        """Total tokens available for context (minus output and system)."""
        return self.total_tokens - self.system_allocation - self.output_reservation

    def __str__(self) -> str:
        """Human-readable budget summary."""
        return (
            f"ContextBudget(total={self.total_tokens}, "
            f"retrieval={self.retrieval_allocation}, "
            f"working_memory={self.working_memory_allocation}, "
            f"system={self.system_allocation}, "
            f"output_reserve={self.output_reservation})"
        )
