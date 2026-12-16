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


@dataclass
class FederatedBundle:
    """Single canonical composition & frozen input snapshot shared across all SEH engines (INT-01)."""

    config: ModelConfig
    root_backend: ModelBackend
    root_context: dict[str, Any]
    root_graph: ArchitectureGraph
    subsystem_contexts: dict[str, dict[str, Any]]
    subsystem_graphs: dict[str, ArchitectureGraph]
    bindings: list[BoundaryBinding]
    composed_graph: ArchitectureGraph
    frozen_file_hashes: dict[str, str]

    @property
    def model_digest(self) -> str:
        return self.composed_graph.model_digest

    @property
    def federation_digest(self) -> str:
        return self.composed_graph.federation_digest

    def subsystem_digests(self) -> dict[str, str]:
        return {mid: g.model_digest for mid, g in sorted(self.subsystem_graphs.items())}


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_federated_bundle(
    root: Path,
    *,
    workcopy: str | None = None,
    records: dict[str, Any] | None = None,
) -> FederatedBundle:
    """Single authoritative composition and validation loader used across lint, codesign, impact, and Explorer."""
    root = root.resolve()
    cfg, root_backend = backend_for_project(root, require_reference=workcopy is None)
    root_ctx = root_backend.model_context(root, workcopy=workcopy)
    root_graph = root_backend.project(root_ctx, model_id=DEFAULT_MODEL_ID)

    frozen_hashes: dict[str, str] = {}
    cfg_path = root / "config/model.toml"
    if cfg_path.is_file():
        frozen_hashes["config/model.toml"] = _sha256_file(cfg_path)

    sub_contexts: dict[str, dict[str, Any]] = {}
    sub_graphs_map: dict[str, ArchitectureGraph] = {}
    sub_graphs_list: list[ArchitectureGraph] = []
    mount_metadata: dict[str, dict[str, Any]] = {}
    all_bindings: list[BoundaryBinding] = []

    if cfg.subsystems:
        for sub in cfg.subsystems:
            sub_backend = get_backend(sub.backend)
            sub_entry = inside(root, sub.entrypoint)
            if not sub_entry.exists():
                raise InspectionError(f"Mounted subsystem entrypoint does not exist: {sub.entrypoint}")
            is_kpar_mount = sub_entry.is_file() and sub_entry.suffix.lower() == ".kpar"
            sub_target = sub_entry if is_kpar_mount else sub_entry.parent
            sub_ctx = sub_backend.model_context(sub_target, workcopy=None)
            sub_graph = sub_backend.project(sub_ctx, model_id=sub.model_id)
            sub_contexts[sub.model_id] = sub_ctx
            sub_graphs_map[sub.model_id] = sub_graph
            sub_graphs_list.append(sub_graph)
            mount_metadata[sub.model_id] = {
                "entrypoint": sub.entrypoint.replace("\\", "/"),
                "manifest": sub.manifest.replace("\\", "/") if sub.manifest else None,
                "refines_component_id": sub.refines_component_id,
                "root_element_id": sub.root_element_id,
                **({"format": "kpar"} if is_kpar_mount else {}),
            }
            if is_kpar_mount:
                rel = sub_entry.relative_to(root).as_posix()
                frozen_hashes[rel] = _sha256_file(sub_entry)
            else:
                for fpath in sorted(p for p in sub_target.rglob("*") if p.is_file()):
                    rel = fpath.relative_to(root).as_posix()
                    frozen_hashes[rel] = _sha256_file(fpath)
            if sub.boundary_contract:
                cpath = inside(root, sub.boundary_contract)
                if cpath.is_file():
                    frozen_hashes[cpath.relative_to(root).as_posix()] = _sha256_file(cpath)
            all_bindings.extend(load_boundary_bindings(root, sub))

        composed = compose(
            root_graph,
            sub_graphs_list,
            all_bindings,
            records=records,
            mount_metadata=mount_metadata,
        )
    else:
        composed = root_graph

    return FederatedBundle(
        config=cfg,
        root_backend=root_backend,
        root_context=root_ctx,
        root_graph=root_graph,
        subsystem_contexts=sub_contexts,
        subsystem_graphs=sub_graphs_map,
        bindings=all_bindings,
        composed_graph=composed,
        frozen_file_hashes=frozen_hashes,
    )


def verify_frozen_bundle(
    root: Path,
    bundle: FederatedBundle,
    *,
    workcopy: str | None = None,
    records: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-verify that no root model, mounted subsystem, or boundary contract drifted since freeze (INT-01)."""
    root = root.resolve()
    changed_files: list[str] = []
    for rel, expected_sha in sorted(bundle.frozen_file_hashes.items()):
        fpath = inside(root, rel)
        if not fpath.is_file() or _sha256_file(fpath) != expected_sha:
            changed_files.append(rel)
    fresh = load_federated_bundle(root, workcopy=workcopy, records=records)
    changed_inputs: list[str] = []
    if fresh.model_digest != bundle.model_digest:
        changed_inputs.append("root_model")
    if fresh.subsystem_digests() != bundle.subsystem_digests():
        for mid in sorted(set(fresh.subsystem_digests()) | set(bundle.subsystem_digests())):
            if fresh.subsystem_digests().get(mid) != bundle.subsystem_digests().get(mid):
                changed_inputs.append(f"subsystem:{mid}")
    if fresh.federation_digest != bundle.federation_digest and not changed_inputs:
        changed_inputs.append("boundary_contract_or_mounts")
    passed = not changed_files and fresh.federation_digest == bundle.federation_digest
    return {
        "passed": passed,
        "expected_federation_digest": bundle.federation_digest,
        "actual_federation_digest": fresh.federation_digest,
        "changed_files": changed_files,
        "changed_inputs": changed_inputs,
    }


def verify_proposal_federation(
    root: Path,
    proposal: dict[str, Any],
    *,
    workcopy: str | None = None,
    records: dict[str, Any] | None = None,
    bundle: FederatedBundle | None = None,
) -> dict[str, Any]:
    """Enforce binding federation_digest and clean boundary contracts on federated projects (R2 / INT-01)."""
    resolved_bundle = bundle or load_federated_bundle(root, workcopy=workcopy, records=records)
    has_subsystems = bool(resolved_bundle.config.subsystems)
    root_only = bool(proposal.get("root_only_scope") is True)
    supplied = proposal.get("federation_digest")
    errors: list[str] = []

    if supplied is not None:
        if not isinstance(supplied, str) or supplied != resolved_bundle.federation_digest:
            errors.append(
                f"Stale or mismatched proposal federation_digest: expected {resolved_bundle.federation_digest}, "
                f"got {supplied!r}"
            )
    elif has_subsystems and not root_only:
        errors.append(
            "Federated project requires proposal.federation_digest matching the live federation_digest "
            f"({resolved_bundle.federation_digest}), or explicit root_only_scope=true for root-only work."
        )

    if has_subsystems and not root_only and resolved_bundle.composed_graph.quarantined_bindings:
        q_ids = ", ".join(q["binding_id"] for q in resolved_bundle.composed_graph.quarantined_bindings)
        errors.append(
            f"Federated boundary contract has quarantined binding(s) ({q_ids}); "
            "resolve contract mismatches before planning or applying federated proposals."
        )

    return {
        "passed": not errors,
        "errors": errors,
        "federated": has_subsystems,
        "root_only_scope": root_only,
        "expected_federation_digest": resolved_bundle.federation_digest,
        "supplied_federation_digest": supplied,
        "quarantined_bindings": list(resolved_bundle.composed_graph.quarantined_bindings),
    }


def load_federated_graph(
    root: Path,
    *,
    workcopy: str | None = None,
    records: dict[str, Any] | None = None,
) -> ArchitectureGraph:
    """Load the root model and compose any mounted ``[[subsystems]]`` into one ArchitectureGraph."""
    return load_federated_bundle(root, workcopy=workcopy, records=records).composed_graph
