"""Nothing but the full-screen UI may write to the terminal while it is running."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import threading

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.output import DummyOutput

from velune.cli import fullscreen
from velune.core import terminal_guard
from velune.core.redaction import REDACTION_PLACEHOLDER
from velune.core.terminal_guard import guard_terminal, screen_owned, subprocess_errlog

# Built at run time so no scanner mistakes this file for holding a key.
_SECRET = "sk-" + "a1B2c3D4" * 5


class _Output(DummyOutput):
    def get_size(self) -> Size:
        return Size(rows=30, columns=100)


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    path = tmp_path / "terminal.log"
    monkeypatch.setattr(terminal_guard, "log_path", lambda: path)
    return path


def test_capture_redacts_credentials_split_across_writes(_log):
    capture = terminal_guard._Capture(None)
    capture.write("captured " + _SECRET[:12])
    capture.write(_SECRET[12:] + "\n")
    text = _log.read_text(encoding="utf-8")
    assert "captured " + REDACTION_PLACEHOLDER in text
    assert _SECRET not in text


async def test_stray_output_goes_to_the_log_and_everything_is_restored(_log, monkeypatch):
    monkeypatch.setattr(threading, "excepthook", threading.__excepthook__)
    real = (sys.stdout, sys.stderr)
    named = logging.getLogger("velune.test.terminal_guard")
    handler = logging.StreamHandler()
    named.addHandler(handler)

    def crash() -> None:
        raise RuntimeError("thread boom")

    try:
        with guard_terminal(lambda _line: None):
            assert screen_owned()
            assert handler.level > logging.CRITICAL
            print("printed line")
            sys.stderr.write("half a ")
            sys.stderr.write("line\n")
            sys.stdout.write("no newline")
            thread = threading.Thread(target=crash)
            thread.start()
            thread.join()
            kept = sys.stderr
    finally:
        named.removeHandler(handler)

    text = _log.read_text(encoding="utf-8")
    for expected in ("printed line", "half a line", "no newline", "thread boom"):
        assert expected in text
    assert (sys.stdout, sys.stderr) == real
    assert not screen_owned()
    assert handler.level == logging.NOTSET
    # A library retaining the old stream cannot bypass redaction after teardown.
    kept.write("after teardown\n")
    assert "after teardown" in _log.read_text(encoding="utf-8")


@pytest.mark.parametrize("with_exception", [True, False])
async def test_loop_error_does_not_suspend_the_ui(_log, with_exception, monkeypatch):
    monkeypatch.setattr(fullscreen, "render_status_bar", lambda *_a: "")
    with create_pipe_input() as pipe:
        ui = fullscreen.FullscreenREPLUI(
            status_state=None,
            history=InMemoryHistory(),
            completer=None,
            validator=None,
            style_fragments={},
            key_bindings=KeyBindings(),
            on_interrupt=lambda _event: False,
            input=pipe,
            output=_Output(),
        )
        running = asyncio.create_task(ui.run())
        loop = asyncio.get_running_loop()
        while not screen_owned():
            await asyncio.sleep(0.01)

        context = {"message": "Task exception was never retrieved"}
        if with_exception:
            context["exception"] = RuntimeError(f"boom {_SECRET}")
        loop.call_exception_handler(context)
        loop.call_exception_handler(context)
        await asyncio.sleep(0.05)

        assert not ui._app._running_in_terminal
        notices = [line.text for line in ui._lines if "background task failed" in line.text]
        assert len(notices) == 1
        pipe.send_text("still here\r")
        assert await asyncio.wait_for(ui.read_input(), 5) == "still here"

        ui.stop()
        await asyncio.wait_for(running, 5)

    text = _log.read_text(encoding="utf-8")
    assert "never retrieved" in text
    assert _SECRET not in text


async def test_child_stderr_is_logged(_log):
    errlog = subprocess_errlog()
    try:
        subprocess.run(
            [sys.executable, "-c", "import sys; print('from the server', file=sys.stderr)"],
            stderr=errlog,
            stdin=subprocess.DEVNULL,
            check=True,
        )
    finally:
        errlog.close()
    for _ in range(200):
        if _log.exists() and "from the server" in _log.read_text(encoding="utf-8"):
            return
        await asyncio.sleep(0.01)
    pytest.fail("the child's stderr never reached the log")


async def test_no_passphrase_prompt_under_the_ui(monkeypatch):
    from velune.providers import crypto

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(crypto, "_stdin_is_null_device", lambda: False)
    monkeypatch.setattr("getpass.getpass", lambda *_a: pytest.fail("prompted under the UI"))
    with guard_terminal(lambda _line: None):
        assert crypto._prompt_for_passphrase() is None


async def test_redraw_stays_on_the_alternate_screen(monkeypatch):
    monkeypatch.setattr(fullscreen, "render_status_bar", lambda *_a: "")
    events: list[str] = []

    class Recording(_Output):
        def enter_alternate_screen(self) -> None:
            events.append("enter")

        def quit_alternate_screen(self) -> None:
            events.append("quit")

        def erase_screen(self) -> None:
            events.append("erase")

    with create_pipe_input() as pipe:
        ui = fullscreen.FullscreenREPLUI(
            status_state=None,
            history=InMemoryHistory(),
            completer=None,
            validator=None,
            style_fragments={},
            key_bindings=KeyBindings(),
            on_interrupt=lambda _event: False,
            input=pipe,
            output=Recording(),
        )
        running = asyncio.create_task(ui.run())
        while "enter" not in events:
            await asyncio.sleep(0.01)
        events.clear()
        pipe.send_text("\x0c")  # Ctrl+L
        while "erase" not in events:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert "quit" not in events
        ui.stop()
        await asyncio.wait_for(running, 5)
