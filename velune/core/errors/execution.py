"""Execution-related errors."""


class ExecutionError(Exception):
    """Base exception for execution errors."""


class SandboxError(ExecutionError):
    """Raised when sandbox operation fails."""


class ValidationError(ExecutionError):
    """Raised when validation fails."""
