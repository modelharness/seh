"""SEH model backend registry and built-in backend adapters."""
from __future__ import annotations

from .base import (
    DEFAULT_BACKEND,
    BackendCapabilities,
    ModelBackend,
    ModelConfig,
    SubsystemConfig,
    backend_for_project,
    get_backend,
    list_backends,
    load_boundary_bindings,
    load_federated_graph,
    load_project_config,
    register_backend,
    unregister_backend,
)
from .capella import CapellaBackend

# Register built-in Capella/Arcadia backend on package import.
register_backend(CapellaBackend(), replace=True)

__all__ = [
    "BackendCapabilities",
    "CapellaBackend",
    "DEFAULT_BACKEND",
    "ModelBackend",
    "ModelConfig",
    "SubsystemConfig",
    "backend_for_project",
    "get_backend",
    "list_backends",
    "load_boundary_bindings",
    "load_federated_graph",
    "load_project_config",
    "register_backend",
    "unregister_backend",
]
