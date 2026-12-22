"""Plan mode in the real full-screen app: write a plan, choose, run it, and pause when nothing runs."""

from __future__ import annotations

import time

import pytest

from . import flows

PICKER = "WHAT SHOULD HAPPEN WITH THIS PLAN?"


@pytest.fixture
def planning(launch):
    s = launch(rows=45, cols=110)
    flows.skip_onboarding(s)
    flows.connect(s)
    s.wait_for("OpenAI connected.", 30)
    flows.idle(s)
    s.send("\x1b[Z")  # Shift+Tab
    s.wait_for("PLAN: plans first", 10)
    flows.ask(s, "MAKEPLAN please")
    s.wait_for(PICKER, 30)
    s.settle()
    return s


def test_approve_and_run_from_the_picker_completes_the_plan(planning, tmp_path):
    s = planning
    assert "Plan created" in s.text()
    s.key("down")
    time.sleep(0.2)
    s.key("enter")
    s.wait_for("Plan complete", 40)
    assert (tmp_path / "work" / "hello.txt").read_text(encoding="utf-8") == "hi"
    (plan,) = (tmp_path / "work" / ".velune" / "plans").glob("*.md")
    assert "Status: DONE" in plan.read_text(encoding="utf-8")
    assert "Traceback" not in s.text()


def test_keeping_the_plan_runs_nothing_until_yes(planning, tmp_path):
    s = planning
    s.key("enter")  # the default: keep
    s.wait_gone(PICKER, 10)
    s.settle()
    assert "awaiting approval" in s.text()
    assert not (tmp_path / "work" / "hello.txt").exists()
    # The fake model only answers "yes" with text, so the plan was not carried out.
    flows.ask(s, "yes")
    s.wait_for("Plan paused", 30)
    assert "Plan complete" not in s.text()
