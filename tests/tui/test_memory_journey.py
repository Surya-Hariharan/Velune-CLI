"""``/memory`` in the real terminal app: save, browse, pin, forget, and survive a restart."""

from __future__ import annotations

import pytest

from . import flows


@pytest.mark.parametrize("cols", [120, 80, 60])
def test_a_memory_is_saved_browsed_pinned_and_forgotten(launch, cols):
    s = launch(cols=cols)
    flows.skip_onboarding(s)
    flows.run_command(s, "/memory add Run the tests with make test")
    s.wait_for("Remembered for this project", 30)

    flows.run_command(s, "/memory")
    s.wait_for("PROJECT", 15)
    text = s.wait_for("Add a memory", 5)
    assert "Run the tests" in text
    s.snapshot(f"memory_browser_{cols}")
    s.key("enter")
    s.wait_for("Pin", 10)
    s.key("down")
    s.key("enter")
    s.wait_for("PINNED", 15)
    s.key("esc")
    s.wait_gone("Add a memory", 10)

    flows.run_command(s, "/memory status")
    s.wait_for("Automatic saving", 15)
    assert "Traceback" not in s.text()
    s.snapshot(f"memory_status_{cols}")
    s.close()

    again = launch(cols=cols)
    assert "Skip Setup" not in flows.idle(again, flows.STARTUP_TIMEOUT)
    # Not before the restart: it writes velune.toml, and the relaunch would ask about trust.
    flows.run_command(again, "/theme ember")
    flows.run_command(again, "/memory")
    again.wait_for("PINNED", 30)
    again.key("enter")
    again.wait_for("Forget it", 10)
    for _ in range(3):
        again.key("down")
    again.key("enter")
    again.wait_for("CANNOT BE UNDONE", 10)
    again.snapshot(f"memory_confirm_{cols}")
    again.key("up")
    again.key("enter")
    again.wait_for("Add a memory", 15)  # back in the browser, without the memory
    assert "PINNED" not in again.text()
    again.key("esc")
    again.wait_for("Deleted", 15)
