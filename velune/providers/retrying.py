"""Transparent retry + concurrency-limiting wrapper around ModelProvider.infer()/stream().

Wired in once, at :meth:`velune.providers.registry.ProviderRegistry.get`, so
every call site (the council's agents, the native tool loop, the REPL's
fallback chat path) gets automatic retry on transient failures without
needing its own retry logic.

A :class:`~velune.core.errors.provider.RateLimitError` carrying a
``retry_after`` (parsed from the provider's own ``Retry-After`` header — see
``adapters/_http_errors.py``) drives the wait directly instead of blind
exponential backoff, when the provider tells us how long to wait.

A per-instance ``asyncio.Semaphore`` also caps how many ``infer()``/``stream()``
calls to the *same* provider can be in flight at once (``providers.
max_concurrent_requests``, default 4) — a full council run fanning several
agents out concurrently would otherwise fire them all at the same provider
simultaneously, which is exactly the shape of traffic that trips a per-key
rate limit. Extra callers simply queue rather than fail.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

from velune.core.errors.provider import (
    InferenceError,
    ProviderConnectionError,
    ProviderTimeoutError,
)
from velune.core.retry import RetryPolicy, retry_async
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk
from velune.core.types.model import ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers.base import ModelProvider

logger = logging.getLogger("velune.providers.retrying")

# Transient, worth retrying: connection failures and the generic bucket every
# adapter raises for 5xx/429/timeouts. Deliberately excludes
# ProviderAuthenticationError — retrying a rejected key wastes three attempts
# on something retrying can never fix.
RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (InferenceError, ProviderConnectionError)


DEFAULT_FIRST_CHUNK_TIMEOUT_S = 30.0


class RetryingProvider(ModelProvider):
    """Delegates every :class:`ModelProvider` method to *inner*.

    Only ``infer()``/``stream()`` gain retry behavior; everything else
    (``list_models``, ``embed``, ``health_check``, ...) passes straight
    through unchanged.
    """

    def __init__(
        self,
        inner: ModelProvider,
        *,
        max_attempts: int = 3,
        max_concurrent: int = 4,
        first_chunk_timeout_s: float | None = None,
    ) -> None:
        self._inner = inner
        # Bounds how long stream() will wait for the *first* chunk before
        # treating the provider as unresponsive. Deliberately does not bound
        # the gap between later chunks — a slow-but-progressing long
        # generation is normal and must not be killed for taking a while;
        # only "sent nothing at all" is a timeout. The REPL must reach a
        # terminal state (ProviderTimeoutError, which the caller renders as a
        # clean error) rather than sit at its "thinking" indicator forever if
        # a provider genuinely never responds.
        # A provider that loads large models itself may need longer than the default.
        if first_chunk_timeout_s is None:
            first_chunk_timeout_s = getattr(
                inner, "FIRST_CHUNK_TIMEOUT_S", DEFAULT_FIRST_CHUNK_TIMEOUT_S
            )
        self._first_chunk_timeout_s = first_chunk_timeout_s
        # Adapters that support streamed tool-call turns advertise it as a
        # class attribute the tool loop checks via getattr(provider, ...) —
        # copied onto the instance so wrapping a provider never silently
        # downgrades it to the blocking-only path.
        self.SUPPORTS_STREAMING_TOOL_CALLS = getattr(inner, "SUPPORTS_STREAMING_TOOL_CALLS", False)
        self._policy = RetryPolicy(
            max_attempts=max_attempts,
            base_delay_s=1.0,
            max_delay_s=20.0,
            # Honour a provider's Retry-After only up to the same ceiling as our own backoff;
            # a longer ask (e.g. an exhausted Groq quota) fails fast instead of stalling a run.
            max_retry_after_s=20.0,
            jitter=True,
            retryable_exceptions=RETRYABLE_EXCEPTIONS,
        )
        # Caps concurrent infer()/stream() calls to this one provider — e.g. a
        # council run fanning multiple agents out at once would otherwise
        # fire them all simultaneously and trip the provider's own per-key
        # rate limit. Extra callers simply queue on the semaphore rather than
        # failing; this is throughput shaping, not a hard rejection.
        self._concurrency_gate = asyncio.Semaphore(max(1, max_concurrent))

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        async def attempt() -> InferenceResponse:
            # The slot is held per attempt, not across the whole retry loop, so a call that is
            # only waiting out a backoff does not block other callers from using the provider.
            async with self._concurrency_gate:
                return await self._inner.infer(request)

        return await retry_async(
            self._policy,
            attempt,
            source=f"provider.{self._inner.provider_id}",
        )

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        """Retries only a stream that fails before its first chunk arrives.

        Once real content has already reached the caller, restarting the
        request from scratch would duplicate or silently drop what was
        already delivered — safer to let a mid-stream failure propagate
        untouched, exactly as it did before this wrapper existed.

        The wait for that first chunk is itself bounded by
        ``first_chunk_timeout_s``: a provider that accepts the connection but
        never sends anything back would otherwise leave the caller awaiting
        the async generator forever, with no exception to retry or surface.
        """
        attempt = 0
        while True:
            attempt += 1
            retry_delay: float
            # The slot is held for the attempt (including while streaming), and released
            # before any backoff sleep so a waiting call does not block other callers.
            async with self._concurrency_gate:
                agen = self._inner.stream(request)
                try:
                    first_chunk = await asyncio.wait_for(
                        agen.__anext__(), timeout=self._first_chunk_timeout_s
                    )
                except StopAsyncIteration:
                    return  # a genuinely empty stream is not a failure
                except asyncio.CancelledError:
                    raise
                except (asyncio.TimeoutError, TimeoutError) as exc:  # distinct classes before 3.11
                    if attempt >= self._policy.max_attempts:
                        raise ProviderTimeoutError(
                            f"{self._inner.provider_id} sent no response within "
                            f"{self._first_chunk_timeout_s:.0f}s."
                        ) from exc
                    retry_delay = self._policy._delay(attempt)
                    logger.warning(
                        "Retrying %s.stream() attempt %d/%d after %.1fs (no response within %.0fs)",
                        self._inner.provider_id,
                        attempt,
                        self._policy.max_attempts,
                        retry_delay,
                        self._first_chunk_timeout_s,
                    )
                except RETRYABLE_EXCEPTIONS as exc:
                    if attempt >= self._policy.max_attempts:
                        raise
                    delay = self._policy.delay_for(exc, attempt)
                    if delay is None:  # provider wants a longer wait than we will sit through
                        raise
                    retry_delay = delay
                    logger.warning(
                        "Retrying %s.stream() attempt %d/%d after %.1fs (%s: %s)",
                        self._inner.provider_id,
                        attempt,
                        self._policy.max_attempts,
                        retry_delay,
                        type(exc).__name__,
                        exc,
                    )
                else:
                    # A chunk has reached the caller: no path from here retries
                    # from scratch again — a mid-stream failure propagates as-is,
                    # exactly as it did before this wrapper existed, since
                    # restarting would duplicate or silently drop what was
                    # already delivered.
                    yield first_chunk
                    async for chunk in agen:
                        yield chunk
                    return
            await asyncio.sleep(retry_delay)

    async def list_models(self) -> list[ModelDescriptor]:
        return await self._inner.list_models()

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        return await self._inner.embed(texts, model_id)

    async def health_check(self) -> ProviderHealth:
        return await self._inner.health_check()

    def get_capabilities(self) -> ProviderCapabilities:
        return self._inner.get_capabilities()

    async def initialize(self) -> None:
        await self._inner.initialize()

    async def authenticate(self) -> None:
        await self._inner.authenticate()

    async def reconnect(self) -> None:
        await self._inner.reconnect()

    async def shutdown(self) -> None:
        await self._inner.shutdown()

    def __getattr__(self, name: str):
        # Fallback for adapter-specific extras (e.g. GroqProvider.get_provider_info)
        # that aren't part of the core ModelProvider protocol.
        return getattr(self._inner, name)
