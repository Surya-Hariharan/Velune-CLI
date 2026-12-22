"""Strictly-typed schemas for the Cognitive Kernel."""

from velune._compat import StrEnum


class ComponentStatus(StrEnum):
    """Execution status of registered kernel components."""

    UNINITIALIZED = "uninitialized"
    INITIALIZING = "initializing"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILED = "failed"
    SHUTTING_DOWN = "shutting_down"
    SHUTDOWN = "shutdown"
