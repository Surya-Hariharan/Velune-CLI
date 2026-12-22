"""Confidence-calibration log for classifier claims.

the repository-intelligence baseline audit's v1-vs-v2 discussion (referenced
in this repo's architecture review) singles out log-odds/Bayesian evidence
fusion as more principled than a flat weighted sum, but harder to
calibrate — and flags that this codebase has no labeled ground truth to
calibrate it against. Tuning fusion weights without that data is a guess
dressed up as engineering.

This is the prerequisite substrate: an append-only log correlating a claim
(what ``ClaimAccumulator`` produced, and which signals fed it) with its
eventual outcome (was it actually right?), so a future confidence model can
be tuned against real history instead of hand-picked weights. Only claims
are recorded so far: ``RepositoryCognitionService._run_pipeline`` logs every
full-index run's tech-stack claims.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from velune.repository.schemas import Claim

logger = logging.getLogger("velune.repository.calibration")


class ConfidenceCalibrationLog:
    """Append-only JSONL log of claims and their eventual outcomes.

    Append-only by design: unlike ``index_state.json`` (a read-modify-write
    cache that needed a lock — see ``index_state.index_state_lock``), every
    write here is a pure append, so concurrent writers can't lose each
    other's records the same way.
    """

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path

    def record_claim(self, claim_id: str, claim: Claim, context: str = "") -> None:
        """Append a claim record. Never raises — a logging failure must not
        interrupt indexing."""
        self._append(
            {
                "kind": "claim",
                "claim_id": claim_id,
                "value": claim.value,
                "confidence": claim.confidence,
                "source_signals": list(claim.source_signals),
                "context": context,
                "recorded_at": time.time(),
            }
        )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _append(self, record: dict) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError as exc:
            logger.debug("Could not append to confidence calibration log: %s", exc)
