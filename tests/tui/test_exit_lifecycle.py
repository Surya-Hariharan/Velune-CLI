"""``/exit`` ends the process, in both interfaces, whatever is still running.

The real CLI in a real terminal. Every wait is bounded and the limits are tight on purpose:
the defect was a process that printed "Goodbye" and stayed.
"""

from __future__ import annotations

import time

import pytest

from . import flows
from .fake_backend import FakeBackend

pytestmark = pytest.mark.timeout(150)

PLAIN_PROMPT = "❯"
FORCED = "it was ended"  # printed only by the emergency fallback
MODES = pytest.mark.parametrize("argv", [["--plain"], []], ids=["plain", "fullscreen"])


@pytest.fixture(scope="module")
def backend():
    """Its own: other journeys assert which providers the shared one was asked for."""
    server = FakeBackend().start()
    yield server
    server.stop()


def _start(launch, argv, running: str | None = None):
    env = {"VELUNE_TUI_LEAVE_RUNNING": running} if running else {}
    # A key in the environment skips the first-run wizard, so the session starts at the prompt.
    env["GROQ_API_KEY"] = "gsk_" + "0" * 52
    s = launch(argv=argv, extra_env=env)
    s.wait_for(PLAIN_PROMPT, flows.STARTUP_TIMEOUT)
    return s


def _exit(s, limit: float) -> float:
    flows.run_command(s, "/exit")
    start = time.monotonic()
    assert s.wait_exit(limit), f"still running {limit:.0f}s after /exit\n{s.text()}"
    return time.monotonic() - start


@MODES
def test_exit_right_after_launch(launch, argv):
    s = _start(launch, argv)
    _exit(s, 6)
    assert s._p.exitstatus == 0
    assert FORCED not in s.raw


@pytest.mark.parametrize("argv", [["--plain"], [], ["chat", "--plain"], ["chat"]])
def test_exit_once_warm_up_has_finished(launch, argv):
    s = _start(launch, argv)
    time.sleep(4)
    _exit(s, 6)
    assert s._p.exitstatus == 0
    assert FORCED not in s.raw


@MODES
def test_a_blocked_lookup_does_not_hold_the_exit(launch, argv):
    s = _start(launch, argv, running="lookup")
    time.sleep(1)
    _exit(s, 7)
    assert s._p.exitstatus == 0
    assert FORCED not in s.raw, "orderly shutdown should not need the fallback"


@MODES
def test_indexing_stops_when_asked(launch, argv):
    s = _start(launch, argv, running="index")
    time.sleep(1)
    _exit(s, 6)
    assert s._p.exitstatus == 0
    assert FORCED not in s.raw


@MODES
def test_a_thread_outside_our_control_is_ended_by_the_fallback(launch, argv):
    s = _start(launch, argv, running="thread")
    time.sleep(1)
    _exit(s, 16)
    assert s._p.exitstatus == 0
    s.settle()
    assert "stuck-dependency" in s.raw and FORCED in s.raw
