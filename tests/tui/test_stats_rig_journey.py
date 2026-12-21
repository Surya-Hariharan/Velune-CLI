"""``/stats`` and ``/rig`` in the real terminal app."""

from __future__ import annotations

import pytest

from . import flows


@pytest.mark.parametrize("cols", [120, 60])
def test_stats_count_a_real_turn_and_rig_reads_the_machine(launch, cols):
    s = launch(cols=cols, rows=60)
    flows.skip_onboarding(s)
    flows.connect(s)
    s.wait_for("OpenAI connected.", 30)
    flows.idle(s)
    flows.ask(s, "hello there")
    s.wait_for("tokens", 30)
    flows.idle(s)

    flows.run_command(s, "/stats")
    text = s.wait_for("Velune process", 15)
    assert "1 reply" in text and "1 completed" in text
    assert "≈" not in text  # the backend reports its counts, so nothing is estimated
    s.snapshot(f"stats_{cols}")

    flows.run_command(s, "/rig")
    text = s.wait_for("Local models", 30)
    assert "Traceback" not in text and "Storage" in text
    s.snapshot(f"rig_{cols}")

    flows.run_command(s, "/new")
    s.wait_for("New session started", 15)
    flows.run_command(s, "/stats")
    s.wait_for("0 replies", 15)
