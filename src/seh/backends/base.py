"""Model backend protocol, project configuration parsing, and backend registry.

All SEH model backends (Capella/Arcadia today, SysML v2 next, and federated
Arcadia-system + SysML-v2-subsystem compositions) register here so callers can
inspect, project, validate, and edit models through one uniform interface.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import tomllib
from typing import Any, Protocol, runtime_checkable

from ..inspection import InspectionError, inside
from ..ir import ArchitectureGraph, BoundaryBinding, DEFAULT_MODEL_ID, compose

DEFAULT_BACKEND = "capella"


@dataclass(frozen=True)
class BackendCapabilities:
    """Declarative feature matrix exposed by a registered model backend."""

    supports_layers: bool = True
    supports_native_validation: bool = False
    supports_native_diagrams: bool = False
    supports_bounded_edits: bool = True
    supports_federated_subsystems: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {
            "supports_layers": self.supports_layers,
            "supports_native_validation": self.supports_native_validation,
            "supports_native_diagrams": self.supports_native_diagrams,
            "supports_bounded_edits": self.supports_bounded_edits,
            "supports_federated_subsystems": self.supports_federated_subsystems,
        }


@dataclass(frozen=True)
class SubsystemConfig:
    """Declarative mount entry for a federated subsystem model in ``config/model.toml``."""

    id: str
    backend: str
    entrypoint: str
    manifest: str | None = None
    refines_component_id: str | None = None
    boundary_contract: str | None = None
    root_element_id: str | None = None

    @property
    def model_id(self) -> str:
        return self.id if self.id.startswith("subsys:") else f"subsys:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "model_id": self.model_id,
            "backend": self.backend,
            "entrypoint": self.entrypoint,
            "manifest": self.manifest,
            "refines_component_id": self.refines_component_id,
            "boundary_contract": self.boundary_contract,
            "root_element_id": self.root_element_id,
        }


@dataclass(frozen=True)
class ModelConfig:
    """Parsed ``config/model.toml`` configuration (100% backwards-compatible)."""

    name: str
    entrypoint: str
    manifest: str
    backend: str = DEFAULT_BACKEND
    tool_version: str = ""
    policy: str = "reference_fixture"
    work_directory: str = "work"
    reports_directory: str = "reports"
    subsystems: tuple[SubsystemConfig, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "backend": self.backend,
            "entrypoint": self.entrypoint,
            "manifest": self.manifest,
            "tool_version": self.tool_version,
            "policy": self.policy,
            "work_directory": self.work_directory,
            "reports_directory": self.reports_directory,
            "subsystems": [s.to_dict() for s in self.subsystems],
        }


@runtime_checkable
class ModelBackend(Protocol):
    """Contract every SEH model backend must satisfy."""

    name: str
    capabilities: BackendCapabilities

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        """Verify integrity and return a read-only inventory of the model."""
        ...

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        """Return the deterministic semantic graph context (``base_digest``, ``nodes``, ``edges``)."""
        ...

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        """Project a semantic context into SEH's canonical ArchitectureGraph IR."""
        ...

    def extract_viewpoints(
        self,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        """Extract behavioral viewpoints (capabilities/use-cases, scenarios, state machines)."""
        ...

    def apply_proposal(
        self,
        root: Path,
        records: dict[str, Any],
        proposal: dict[str, Any],
        workcopy: str,
        source_workcopy: str | None = None,
        *,
        allow_draft: bool = False,
    ) -> dict[str, Any]:
        """Apply a bounded, reviewed proposal into a new isolated workcopy."""
        ...


_BACKENDS: dict[str, ModelBackend] = {}


def register_backend(backend: ModelBackend, *, replace: bool = False) -> None:
    """Register a backend implementation by its lowercase name."""
    key = backend.name.strip().lower()
    if not key:
        raise ValueError("Backend name must be non-empty")
    if key in _BACKENDS and not replace:
        raise ValueError(f"Backend '{key}' is already registered")
    _BACKENDS[key] = backend


def unregister_backend(name: str) -> None:
    """Remove a registered backend (primarily useful in unit tests)."""
    _BACKENDS.pop(name.strip().lower(), None)


def get_backend(name: str) -> ModelBackend:
    """Look up a registered backend by name."""
    key = name.strip().lower()
    if key not in _BACKENDS:
        available = ", ".join(sorted(_BACKENDS)) or "(none)"
        raise InspectionError(f"Unknown model backend '{name}'. Available backends: {available}")
    return _BACKENDS[key]


def list_backends() -> dict[str, dict[str, Any]]:
    """Return metadata and capabilities for every registered backend."""
    return {
        key: {
            "name": backend.name,
            "capabilities": backend.capabilities.to_dict(),
        }
        for key, backend in sorted(_BACKENDS.items())
    }


def load_project_config(root: Path, *, require_reference: bool = True) -> ModelConfig:
    """Load and validate ``config/model.toml``, defaulting legacy configs to ``capella``.

    When ``require_reference=False`` (e.g., inspecting a standalone workcopy in
    a minimal workspace), ``[reference_model]`` and its keys may be omitted and
    default to the ``capella`` backend.
    """
    root = root.resolve()
    cfg_path = root / "config/model.toml"
    if not cfg_path.is_file():
        raise InspectionError(f"Missing model configuration: {cfg_path}")
    raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    ref = raw.get("reference_model")
    if ref is None and not require_reference:
        ref = {}
    if not isinstance(ref, dict):
        raise InspectionError("config/model.toml must define a [reference_model] table")
    if require_reference:
        for required in ("name", "entrypoint", "manifest"):
            if not ref.get(required):
                raise InspectionError(f"config/model.toml [reference_model] missing required key '{required}'")

    backend_name = str(ref.get("backend", DEFAULT_BACKEND)).strip().lower()
    tool_version = str(ref.get("tool_version") or ref.get("capella_version") or "")
    ws = raw.get("workspace") or {}

    subsystems: list[SubsystemConfig] = []
    seen_ids: set[str] = set()
    for entry in raw.get("subsystems", []):
        if not isinstance(entry, dict):
            raise InspectionError("Each [[subsystems]] entry in config/model.toml must be a table")
        sid = str(entry.get("id", "")).strip()
        sbackend = str(entry.get("backend", "")).strip().lower()
        sentry = str(entry.get("entrypoint", "")).strip()
        if not sid or not sbackend or not sentry:
            raise InspectionError("Each [[subsystems]] entry requires 'id', 'backend', and 'entrypoint'")
        if sid in seen_ids:
            raise InspectionError(f"Duplicate subsystem id in config/model.toml: '{sid}'")
        seen_ids.add(sid)
        subsystems.append(
            SubsystemConfig(
                id=sid,
                backend=sbackend,
                entrypoint=sentry,
                manifest=entry.get("manifest"),
                refines_component_id=entry.get("refines_component_id"),
                boundary_contract=entry.get("boundary_contract"),
                root_element_id=entry.get("root_element_id"),
            )
        )

    return ModelConfig(
        name=str(ref.get("name", "")),
        entrypoint=str(ref.get("entrypoint", "")),
        manifest=str(ref.get("manifest", "")),
        backend=backend_name,
        tool_version=tool_version,
        policy=str(ref.get("policy", "reference_fixture")),
        work_directory=str(ws.get("work_directory", "work")),
        reports_directory=str(ws.get("reports_directory", "reports")),
        subsystems=tuple(subsystems),
        raw=raw,
    )


def backend_for_project(root: Path, *, require_reference: bool = True) -> tuple[ModelConfig, ModelBackend]:
    """Resolve both the parsed ModelConfig and its registered ModelBackend."""
    cfg = load_project_config(root, require_reference=require_reference)
    return cfg, get_backend(cfg.backend)


def load_boundary_bindings(root: Path, sub: SubsystemConfig) -> list[BoundaryBinding]:
    """Load explicit BoundaryBindings for a federated subsystem mount."""
    bindings: list[BoundaryBinding] = []
    if sub.refines_component_id and sub.root_element_id:
        bindings.append(
            BoundaryBinding(
                id=f"BIND-REFINE-{sub.id}",
                subsystem_model_id=sub.model_id,
                system_element_id=sub.refines_component_id,
                subsystem_element_id=sub.root_element_id,
                kind="refines_component",
                description=f"Subsystem '{sub.id}' refines system component '{sub.refines_component_id}'.",
            )
        )
    if sub.boundary_contract:
        contract_path = inside(root, sub.boundary_contract)
        if not contract_path.is_file():
            raise InspectionError(f"Missing subsystem boundary contract: {contract_path}")
        payload = json.loads(contract_path.read_text(encoding="utf-8"))
        for row in payload.get("bindings", []):
            item = dict(row)
            item.setdefault("subsystem_model_id", sub.model_id)
            bindings.append(BoundaryBinding.from_dict(item))
    return bindings


def load_federated_graph(
    root: Path,
    *,
    workcopy: str | None = None,
) -> ArchitectureGraph:
    """Load the root model and compose any mounted ``[[subsystems]]`` into one ArchitectureGraph."""
    cfg, root_backend = backend_for_project(root)
    root_ctx = root_backend.model_context(root, workcopy=workcopy)
    root_graph = root_backend.project(root_ctx, model_id=DEFAULT_MODEL_ID)
    if not cfg.subsystems:
        return root_graph

    sub_graphs: list[ArchitectureGraph] = []
    all_bindings: list[BoundaryBinding] = []
    for sub in cfg.subsystems:
        sub_backend = get_backend(sub.backend)
        sub_entry = inside(root, sub.entrypoint)
        sub_root = sub_entry.parent
        sub_ctx = sub_backend.model_context(sub_root, workcopy=None)
        sub_graphs.append(sub_backend.project(sub_ctx, model_id=sub.model_id))
        all_bindings.extend(load_boundary_bindings(root, sub))
    return compose(root_graph, sub_graphs, all_bindings)
