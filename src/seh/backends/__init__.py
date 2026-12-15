"""SEH model backend registry and built-in backend adapters."""
from __future__ import annotations

from .base import (
    DEFAULT_BACKEND,
    BackendCapabilities,
    FederatedBundle,
    ModelBackend,
    ModelConfig,
    SubsystemConfig,
    backend_for_project,
    get_backend,
    list_backends,
    load_boundary_bindings,
    load_federated_bundle,
    load_federated_graph,
    load_project_config,
    register_backend,
    unregister_backend,
    verify_frozen_bundle,
    verify_proposal_federation,
)
from .capella import CapellaBackend
from .sysmlv2 import SysMLv2Backend

# Register built-in Capella/Arcadia and SysML v2 backends on package import.
register_backend(CapellaBackend(), replace=True)
register_backend(SysMLv2Backend(), replace=True)

__all__ = [
    "BackendCapabilities",
    "CapellaBackend",
    "DEFAULT_BACKEND",
    "FederatedBundle",
    "ModelBackend",
    "ModelConfig",
    "SubsystemConfig",
    "SysMLv2Backend",
    "backend_for_project",
    "get_backend",
    "list_backends",
    "load_boundary_bindings",
    "load_federated_bundle",
    "load_federated_graph",
    "load_project_config",
    "register_backend",
    "unregister_backend",
    "verify_frozen_bundle",
    "verify_proposal_federation",
]
