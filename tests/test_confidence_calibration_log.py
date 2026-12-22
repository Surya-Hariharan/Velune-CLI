"""Unit tests for ConfidenceCalibrationLog and its wiring into RepositoryCognitionService.

This is the prerequisite data a future confidence-fusion model (log-odds/
Bayesian, per the v1-vs-v2 architecture discussion) would need before its
weights could be tuned against anything other than a guess — see
velune/repository/calibration.py's module docstring for why a flat
weighted sum (ClaimAccumulator) is used today instead of that fancier
model.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from velune.repository.calibration import ConfidenceCalibrationLog
from velune.repository.cognition import RepositoryCognitionService
from velune.repository.schemas import Claim


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_record_claim_and_read_back(tmp_path):
    log = ConfidenceCalibrationLog(tmp_path / "calibration.jsonl")
    claim = Claim(value="Python", confidence=0.5, source_signals=["pyproject.toml present"])
    log.record_claim("language:Python", claim, context="tech_stack.language")

    records = _records(log.log_path)
    assert len(records) == 1
    assert records[0]["value"] == "Python"
    assert records[0]["source_signals"] == ["pyproject.toml present"]


def test_full_index_run_logs_tech_stack_claims():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "pyproject.toml").write_text(
            '[project]\nname="x"\ndependencies=["fastapi"]\n', encoding="utf-8"
        )
        (root / "main.py").write_text("from fastapi import FastAPI\n", encoding="utf-8")

        RepositoryCognitionService(root).index(force=True)

        records = _records(root / ".velune" / "confidence_calibration.jsonl")
        assert any(r["value"] == "Python" for r in records)
        assert any(r["value"] == "FastAPI" for r in records)
