"""One set of trusted certificates, shared by every web client.

httpx loads the certificate bundle again for each client it creates. That takes about 0.2 s
and, on the thread that draws the screen, freezes it. Never pass the shared context to a call
that also sets a client certificate: httpx would add it to the context every caller uses.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import threading

_logger = logging.getLogger("velune.core.tls")
_contexts: dict[bool, ssl.SSLContext] = {}
_lock = threading.Lock()


def ssl_context(verify: bool = True) -> ssl.SSLContext:
    """The shared context, loaded on first use. ``verify=False`` accepts any certificate."""
    with _lock:
        if verify not in _contexts:
            # Deferred: commands that never go online should not pay for these. httpx would
            # load httpcore with its first client, which freezes the screen just the same.
            import httpcore  # noqa: F401
            import httpx

            _contexts[verify] = httpx.create_ssl_context(verify)
        return _contexts[verify]


async def preload() -> None:
    """Load the certificates on another thread, so the screen keeps drawing meanwhile."""
    try:
        await asyncio.to_thread(ssl_context)
    except Exception as exc:  # the first real request reports it
        _logger.debug("Could not load certificates early: %s", exc)
