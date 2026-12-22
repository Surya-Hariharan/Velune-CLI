"""Unified event types and CognitiveBus for Velune system."""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("velune.events")


class Event(BaseModel):
    """The central message token in the event bus."""

    event_id: str = Field(default_factory=lambda: f"evt-{uuid.uuid4().hex[:12]}")
    event_type: str
    timestamp: float = Field(default_factory=lambda: datetime.now(tz=timezone.utc).timestamp())
    source: str
    data: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = None

    model_config = ConfigDict(frozen=True)


EventHandler = Callable[[Event], None | Any]


class Subscription:
    """Subscription token allowing easy unsubscribe mechanics."""

    def __init__(self, bus: CognitiveBus, event_type: str, handler: EventHandler) -> None:
        self.bus = bus
        self.event_type = event_type
        self.handler = handler

    def unsubscribe(self) -> None:
        """Cancel this subscription."""
        self.bus.unsubscribe(self.event_type, self.handler)


class CognitiveBus:
    """Async event bus with wildcard subscriptions."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[EventHandler]] = {}

    async def emit(self, event: Event) -> None:
        """Publish an event: run every matching handler."""
        await self._dispatch_immediate(event)

    async def subscribe(self, event_type: str, handler: EventHandler) -> Subscription:
        """Subscribe a handler to event types (supports wildcards like 'Memory*')."""
        if event_type not in self._subscribers:
            self._subscribers[event_type] = set()
        self._subscribers[event_type].add(handler)
        logger.debug("Subscribed to pattern '%s'", event_type)
        return Subscription(self, event_type, handler)

    def unsubscribe(self, event_type: str, handler: EventHandler) -> None:
        """Remove subscriber handler from active pattern list."""
        if event_type in self._subscribers and handler in self._subscribers[event_type]:
            self._subscribers[event_type].remove(handler)
            if not self._subscribers[event_type]:
                del self._subscribers[event_type]
            logger.debug("Unsubscribed from pattern '%s'", event_type)

    async def _dispatch_immediate(self, event: Event) -> None:
        """Match event type and invoke all registered subscriber handlers."""
        handlers_to_run = self._find_matching_handlers(event.event_type)
        if not handlers_to_run:
            return

        tasks = []
        for handler in handlers_to_run:
            try:
                if asyncio.iscoroutinefunction(handler):
                    tasks.append(self._run_async_handler(handler, event))
                else:
                    handler(event)
            except Exception as e:
                logger.error("Error running synchronous event handler: %s", e)

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_async_handler(self, handler: EventHandler, event: Event) -> None:
        """Helper to run a coroutine handler with clean error capture."""
        try:
            await cast(Awaitable[Any], handler(event))
        except Exception as e:
            logger.error("Error running asynchronous event handler: %s", e)

    def _find_matching_handlers(self, event_type: str) -> list[EventHandler]:
        """Find all subscriber handlers whose pattern matches the event_type."""
        matched: list[EventHandler] = []
        for pattern, handlers in self._subscribers.items():
            if fnmatch.fnmatchcase(event_type, pattern):
                matched.extend(handlers)
        return matched
