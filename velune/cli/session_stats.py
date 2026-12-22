"""What this conversation has cost so far: the counters behind ``/stats``.

One :class:`SessionStats` lives on the REPL and is replaced whenever the
conversation is (``/new``, ``/fork``, a resumed session, another project), so
every number in it covers the same stretch of time.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from velune.core.types.inference import UsageTally
from velune.models.identity import shown_name

#: What Anthropic charges for a cached input token, relative to a fresh one.
_CACHED_RATE = 0.1


def price(model: Any, usage: UsageTally) -> float | None:
    """Estimated USD for *usage*: 0.0 for a local or free model, None when no price is known."""
    from velune.telemetry.usage_tracker import PROVIDER_COSTS, _estimate_cost

    if model.is_local:
        return 0.0
    billed_input = usage.input_tokens + round(usage.cached_tokens * _CACHED_RATE)
    listed = model.model_id in PROVIDER_COSTS.get(model.provider_id, {})
    if not listed and model.cost_per_1k_tokens is not None:
        return (billed_input + usage.output_tokens) * model.cost_per_1k_tokens / 1000
    return _estimate_cost(model.provider_id, model.model_id, billed_input, usage.output_tokens)


def money(cost: float) -> str:
    """An estimated price: ``~$0.0123``, ``~$4.20``, or ``<$0.0001`` rather than zero."""
    if 0 < cost < 0.0001:
        return "<$0.0001"
    return f"~${cost:.4f}" if cost < 1 else f"~${cost:.2f}"


@dataclass
class ModelTotals:
    """What one model did in this conversation."""

    #: As shown to the user (see `shown_name`).
    name: str
    provider_id: str
    is_local: bool
    usage: UsageTally = field(default_factory=UsageTally)
    #: None once any request could not be priced: a partial sum would read as the whole.
    cost: float | None = 0.0


@dataclass
class SessionStats:
    """Counters for the current conversation."""

    started_at: float = field(default_factory=time.monotonic)
    #: Tokens a resumed session had already used; only the total was saved.
    resumed_tokens: int = 0
    replies: int = 0
    interrupted: int = 0
    failed_requests: int = 0
    tools_ok: int = 0
    tools_failed: int = 0
    tools_denied: int = 0
    models: dict[tuple[str, str], ModelTotals] = field(default_factory=dict)
    #: Tokens in the latest prompt sent, and the model it went to.
    last_prompt: tuple[int, str] = (0, "")

    def record(self, model: Any, usage: UsageTally) -> float | None:
        """Add one turn's usage and return its estimated price (see :func:`price`)."""
        cost = price(model, usage)
        if not usage.calls:
            return cost
        key = (model.provider_id, model.model_id)
        totals = self.models.setdefault(
            key, ModelTotals(shown_name(model), model.provider_id, bool(model.is_local))
        )
        totals.usage.merge(usage)
        totals.cost = None if cost is None or totals.cost is None else totals.cost + cost
        self.last_prompt = (usage.last_prompt_tokens, model.model_id)
        return cost

    @property
    def usage(self) -> UsageTally:
        """Every model added up."""
        total = UsageTally()
        for totals in self.models.values():
            total.merge(totals.usage)
        return total

    @property
    def tool_calls(self) -> int:
        return self.tools_ok + self.tools_failed + self.tools_denied
