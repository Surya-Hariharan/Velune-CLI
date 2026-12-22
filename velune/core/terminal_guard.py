"""Keep everything but the full-screen UI off the terminal while that UI owns it.

A stray write (a library's print, a warning, a crashed thread, a subprocess's stderr, an
unhandled event-loop error) lands on top of the composer and leaves the terminal garbled.
While :func:`guard_terminal` is active such output goes to ``~/.velune/logs/terminal.log``
instead, with secrets masked.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import re
import sys
import threading
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TextIO

from velune.core.redaction import redact_secrets

_LOG_LIMIT = 512 * 1024
_LINE_LIMIT = 8192
_ESCAPE_RE = re.compile(r"\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b.")

_log_lock = threading.Lock()
_owners = 0


def screen_owned() -> bool:
    """True while the full-screen UI owns the terminal."""
    return _owners > 0


def log_path() -> Path:
    # Under ~/.velune/logs, so `velune purge` removes it with the other logs.
    return Path.home() / ".velune" / "logs" / "terminal.log"


def record(text: str) -> None:
    """Append *text* to the log, secrets masked. Never raises."""
    text = _ESCAPE_RE.sub("", text).rstrip()
    if not text:
        return
    with contextlib.suppress(Exception), _log_lock:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _LOG_LIMIT:
            os.replace(path, path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8", errors="replace") as log:
            log.write(redact_secrets(text) + "\n")


def subprocess_errlog() -> TextIO:
    """A writable file for a child's stderr that ends up in the log, secrets masked.

    Close it once the child has started: the child keeps its own handle.
    """
    read_fd, write_fd = os.pipe()

    def drain() -> None:
        with open(read_fd, encoding="utf-8", errors="replace") as pipe:
            while line := pipe.readline(_LINE_LIMIT):
                record(line)

    threading.Thread(target=drain, name="velune-errlog", daemon=True).start()
    return open(write_fd, "w", encoding="utf-8")


class _Capture(io.TextIOBase):
    """Stands in for ``sys.stdout``/``sys.stderr``: whole lines go to the log."""

    def __init__(self, real: TextIO | None) -> None:
        self._real = real
        self._pending = ""
        self.active = True

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return getattr(self._real, "encoding", None) or "utf-8"

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return bool(self._real is not None and self._real.isatty())

    def fileno(self) -> int:
        if self._real is None:
            raise io.UnsupportedOperation("fileno")
        return self._real.fileno()

    def write(self, data: str) -> int:
        # A library may keep a reference past the UI's life: pass it through then.
        if not self.active:
            return self._real.write(data) if self._real is not None else len(data)
        self._pending += data
        head, newline, tail = self._pending.rpartition("\n")
        if newline:
            record(head)
            self._pending = tail
        elif len(self._pending) > _LINE_LIMIT:
            self.drain()
        return len(data)

    def flush(self) -> None:
        if not self.active and self._real is not None:
            self._real.flush()

    def drain(self) -> None:
        record(self._pending)
        self._pending = ""


@contextlib.contextmanager
def _muted_console_logging() -> Iterator[None]:
    """Silence terminal log handlers (root and named); file handlers keep logging."""
    loggers = [logging.getLogger()] + [
        item
        for item in list(logging.Logger.manager.loggerDict.values())
        if isinstance(item, logging.Logger)
    ]
    muted = [
        (handler, handler.level)
        for logger in loggers
        for handler in logger.handlers
        if isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
    ]
    for handler, _ in muted:
        handler.setLevel(logging.CRITICAL + 1)

    previous_factory = None
    try:
        import structlog

        previous_factory = structlog.get_config().get("logger_factory")
        structlog.configure(logger_factory=structlog.stdlib.LoggerFactory())
    except Exception:  # structlog is optional here; never block the UI on it
        previous_factory = None
    try:
        yield
    finally:
        for handler, level in reversed(muted):
            handler.setLevel(level)
        if previous_factory is not None:
            with contextlib.suppress(Exception):
                import structlog

                structlog.configure(logger_factory=previous_factory)


def _loop_handler(
    notify: Callable[[str], None], previous: Callable[..., Any] | None
) -> Callable[[asyncio.AbstractEventLoop, dict[str, Any]], None]:
    """Log an unhandled event-loop error and say so in one line."""
    last_notice = ""

    def handle(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        nonlocal last_notice
        from velune.kernel.entrypoint import _is_executor_shutdown_race

        if _is_executor_shutdown_race(context):
            if previous is not None:
                previous(loop, context)
            return
        message = str(context.get("message") or "Unhandled error in a background task")
        exc = context.get("exception")
        if exc is None:
            record(message)
        else:
            record(message + "\n" + "".join(traceback.format_exception(exc)))
        reason = f"{type(exc).__name__}: {exc}" if exc is not None else message
        first_line = redact_secrets(reason).strip().split("\n")[0][:160]
        notice = f"A background task failed ({first_line}). Details: {log_path()}"
        if notice != last_notice:  # a failure that repeats is said once
            last_notice = notice
            with contextlib.suppress(Exception):
                notify(notice)

    return handle


@contextlib.contextmanager
def guard_terminal(notify: Callable[[str], None]) -> Iterator[None]:
    """Own the terminal for the full-screen UI. Call from inside the running loop.

    The Application must already hold its output: it keeps writing to the real stream.
    *notify* shows one line inside the UI.
    """
    global _owners
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    real_out, real_err = sys.stdout, sys.stderr
    out, err = _Capture(real_out), _Capture(real_err)
    with _muted_console_logging():
        sys.stdout, sys.stderr = out, err
        loop.set_exception_handler(_loop_handler(notify, previous_handler))
        _owners += 1
        try:
            yield
        finally:
            _owners -= 1
            loop.set_exception_handler(previous_handler)
            for capture in (out, err):
                capture.drain()
                capture.active = False
            if sys.stdout is out:
                sys.stdout = real_out
            if sys.stderr is err:
                sys.stderr = real_err
