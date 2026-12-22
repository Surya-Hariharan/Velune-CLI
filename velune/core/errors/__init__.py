"""Typed error hierarchy."""

from velune.core.errors.catalog import (
    ModelNotFoundError as ModelNotFoundVeluneError,
)
from velune.core.errors.catalog import (
    NoModelsAvailableError,
    RateLimitError,
    VeluneError,
    WorkspaceNotInitializedError,
)
from velune.core.errors.catalog import (
    PathTraversalError as PathTraversalVeluneError,
)
from velune.core.errors.execution import (
    ExecutionError,
    SandboxError,
    ValidationError,
)
from velune.core.errors.provider import (
    InferenceError,
    ModelNotFoundError,
    ProviderAuthenticationError,
    ProviderConnectionError,
    ProviderError,
    ProviderPermissionError,
    StreamInterruptedError,
)

__all__ = [
    # User-facing catalog errors
    "VeluneError",
    "ModelNotFoundVeluneError",
    "NoModelsAvailableError",
    "WorkspaceNotInitializedError",
    "RateLimitError",
    "PathTraversalVeluneError",
    # Internal provider errors
    "ProviderError",
    "ProviderConnectionError",
    "ProviderAuthenticationError",
    "ProviderPermissionError",
    "ModelNotFoundError",
    "InferenceError",
    "StreamInterruptedError",
    # Internal execution errors
    "ExecutionError",
    "SandboxError",
    "ValidationError",
]
