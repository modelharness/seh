"""Canonical, backend-neutral and federation-ready Architecture IR (INT-01 & INT-02).

Every model backend (Eclipse Capella / Arcadia, SysML v2, or composed
Arcadia-system + SysML-v2-subsystem architectures) projects into this IR so
downstream SEH engines (quality linting, HW/SW co-design, ICDs, impact
analysis, verification, and the interactive Architecture Explorer) operate on
one consistent semantic graph.

Core integrity invariants (INT-01 / INT-02):
1. Every element and relation carries ``model_id``, ``backend``, and explicit
   ``provenance_kind`` (``native_model``, ``user_selected_link``,
   ``federated_boundary``, or ``inferred_candidate``).
2. ``model_digest`` is preserved for single-model backwards compatibility, while
   ``federation_digest`` cryptographically binds the root model, every mounted
   subsystem model, mount settings (project-relative paths), and every boundary
   contract endpoint/direction/type — excluding timestamps and machine paths.
3. ``analysis_digest`` binds ``federation_digest`` together with evidence,
   variants, study inputs, mappings, explicit overrides, calculation schema,
   and relevant tool versions.
4. Colliding local IDs are rejected BEFORE merging edges so a skipped colliding
   element can NEVER leave a relation pointing into the wrong model.
5. Structurally invalid or mismatched boundary bindings are quarantined in
   ``quarantined_bindings`` with explicit binding IDs, endpoint IDs, rule codes,
   and remediations so they never contribute to passing budgets or coverage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any

IR_SCHEMA_VERSION = 1
FEDERATION_DIGEST_SCHEMA = 1
ANALYSIS_DIGEST_SCHEMA = 1
DEFAULT_MODEL_ID = "system"
ARCADIA_LAYERS: tuple[str, ...] = ("OA", "SA", "LA", "PA")
BOUNDARY_KINDS: frozenset[str] = frozenset(
    {"refines_component", "interface_flow", "requirement_flowdown"}
)
VALID_DIRECTIONS: frozenset[str] = frozenset({"in", "out", "inout"})
PROVENANCE_KINDS: frozenset[str] = frozenset(
    {"native_model", "user_selected_link", "federated_boundary", "inferred_candidate"}
)


def canonical_digest(payload: Any) -> str:
    """Deterministic SHA-256 over canonical JSON (sorted keys, compact separators)."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class BoundaryBinding:
    """Explicit contract binding between a parent system model and a subsystem model."""

    id: str
    subsystem_model_id: str
    system_element_id: str
    subsystem_element_id: str
    kind: str = "refines_component"
    system_model_id: str = DEFAULT_MODEL_ID
    description: str = ""
    expected_item_type: str | None = None
    expected_direction: str | None = None
    expected_unit: str | None = None
    system_endpoint_kind: str | None = None  # element | port | exchange | evidence_requirement

    def __post_init__(self) -> None:
        if self.kind not in BOUNDARY_KINDS:
            allowed = ", ".join(sorted(BOUNDARY_KINDS))
            raise ValueError(f"Unsupported boundary binding kind '{self.kind}'; expected one of: {allowed}")
        if self.expected_direction is not None and self.expected_direction not in VALID_DIRECTIONS:
            allowed_d = ", ".join(sorted(VALID_DIRECTIONS))
            raise ValueError(
                f"Unsupported expected_direction '{self.expected_direction}'; expected one of: {allowed_d}"
            )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "system_model_id": self.system_model_id,
            "subsystem_model_id": self.subsystem_model_id,
            "system_element_id": self.system_element_id,
            "subsystem_element_id": self.subsystem_element_id,
            "description": self.description,
        }
        if self.expected_item_type is not None:
            payload["expected_item_type"] = self.expected_item_type
        if self.expected_direction is not None:
            payload["expected_direction"] = self.expected_direction
        if self.expected_unit is not None:
            payload["expected_unit"] = self.expected_unit
        if self.system_endpoint_kind is not None:
            payload["system_endpoint_kind"] = self.system_endpoint_kind
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoundaryBinding:
        return cls(
            id=str(data["id"]),
            subsystem_model_id=str(data["subsystem_model_id"]),
            system_element_id=str(data["system_element_id"]),
            subsystem_element_id=str(data["subsystem_element_id"]),
            kind=str(data.get("kind", "refines_component")),
            system_model_id=str(data.get("system_model_id", DEFAULT_MODEL_ID)),
            description=str(data.get("description", "")),
            expected_item_type=data.get("expected_item_type"),
            expected_direction=data.get("expected_direction"),
            expected_unit=data.get("expected_unit"),
            system_endpoint_kind=data.get("system_endpoint_kind"),
        )


def normalize_element(
    raw: dict[str, Any],
    *,
    model_id: str = DEFAULT_MODEL_ID,
    backend: str = "capella",
) -> dict[str, Any]:
    """Normalize a projected element dictionary into canonical IR shape."""
    elem = dict(raw)
    elem["model_id"] = str(elem.get("model_id") or model_id)
    elem["backend"] = str(elem.get("backend") or backend)
    elem.setdefault("layer", None)
    elem.setdefault("system", None)
    elem.setdefault("parent", None)
    elem.setdefault("nature", "UNSET")
    elem.setdefault("is_actor", False)
    elem.setdefault("attributes", {})
    return elem


def normalize_relation(
    raw: dict[str, Any],
    *,
    model_id: str = DEFAULT_MODEL_ID,
    backend: str = "capella",
    provenance_kind: str = "native_model",
) -> dict[str, Any]:
    """Normalize a projected relation dictionary into canonical IR shape."""
    rel = dict(raw)
    rel["model_id"] = str(rel.get("model_id") or model_id)
    rel["backend"] = str(rel.get("backend") or backend)
    rel["provenance_kind"] = str(rel.get("provenance_kind") or provenance_kind)
    rel.setdefault("layer", None)
    rel.setdefault("name", "")
    rel.setdefault("source_endpoint", rel.get("source"))
    rel.setdefault("target_endpoint", rel.get("target"))
    rel.setdefault("attributes", {})
    return rel


def compute_federation_digest(
    *,
    root_model_id: str,
    root_backend: str,
    root_digest: str,
    subsystems: list[dict[str, Any]] | None = None,
    bindings: list[BoundaryBinding] | list[dict[str, Any]] | None = None,
) -> str:
    """Compute a path-independent, order-independent SHA-256 federation digest (INT-01).

    Rejects duplicate mounted subsystem ``model_id`` values or duplicate binding
    IDs before normalization. Excludes timestamps and machine-specific paths.
    """
    seen_subs: set[str] = set()
    norm_subs: list[dict[str, Any]] = []
    for sub in subsystems or []:
        mid = str(sub["model_id"])
        if mid == root_model_id or mid in seen_subs:
            raise ValueError(f"Ambiguous duplicate federated subsystem model_id: '{mid}'")
        seen_subs.add(mid)
        norm_subs.append(
            {
                "model_id": mid,
                "backend": str(sub["backend"]),
                "model_digest": str(sub["model_digest"]),
                "entrypoint": str(sub.get("entrypoint", "")).replace("\\", "/"),
                "manifest": str(sub["manifest"]).replace("\\", "/") if sub.get("manifest") else None,
                "refines_component_id": sub.get("refines_component_id"),
                "root_element_id": sub.get("root_element_id"),
            }
        )
    norm_subs.sort(key=lambda item: item["model_id"])

    seen_bindings: set[str] = set()
    norm_bindings: list[dict[str, Any]] = []
    for b in bindings or []:
        bdict = b.to_dict() if isinstance(b, BoundaryBinding) else dict(b)
        bid = str(bdict["id"])
        if bid in seen_bindings:
            raise ValueError(f"Ambiguous duplicate boundary binding id: '{bid}'")
        seen_bindings.add(bid)
        norm_bindings.append(
            {
                "id": bid,
                "kind": str(bdict.get("kind", "refines_component")),
                "system_model_id": str(bdict.get("system_model_id", DEFAULT_MODEL_ID)),
                "subsystem_model_id": str(bdict["subsystem_model_id"]),
                "system_element_id": str(bdict["system_element_id"]),
                "subsystem_element_id": str(bdict["subsystem_element_id"]),
                "expected_item_type": bdict.get("expected_item_type"),
                "expected_direction": bdict.get("expected_direction"),
                "expected_unit": bdict.get("expected_unit"),
                "system_endpoint_kind": bdict.get("system_endpoint_kind"),
            }
        )
    norm_bindings.sort(key=lambda item: item["id"])

    envelope = {
        "schema_version": FEDERATION_DIGEST_SCHEMA,
        "root": {
            "model_id": root_model_id,
            "backend": root_backend,
            "model_digest": root_digest,
        },
        "subsystems": norm_subs,
        "bindings": norm_bindings,
    }
    return canonical_digest(envelope)


def compute_analysis_digest(
    *,
    federation_digest: str,
    evidence_digest: str | None = None,
    variants_digest: str | None = None,
    study_digest: str | None = None,
    mapping_digest: str | None = None,
    budget_digest: str | None = None,
    overrides_digest: str | None = None,
    policy: dict[str, Any] | None = None,
    calculation_schema: int = 1,
    tool_versions: dict[str, str] | None = None,
) -> str:
    """Bind an analysis result to the complete frozen input set (INT-01)."""
    payload: dict[str, Any] = {
        "schema_version": ANALYSIS_DIGEST_SCHEMA,
        "federation_digest": federation_digest,
        "evidence_digest": evidence_digest,
        "variants_digest": variants_digest,
        "study_digest": study_digest,
        "mapping_digest": mapping_digest,
        "budget_digest": budget_digest,
        "overrides_digest": overrides_digest,
        "policy": dict(sorted((policy or {}).items())),
        "calculation_schema": calculation_schema,
        "tool_versions": dict(sorted((tool_versions or {}).items())),
    }
    return canonical_digest(payload)


@dataclass
class ArchitectureGraph:
    """Backend-neutral, federation-ready projected architecture graph."""

    backend: str
    model_digest: str
    model_id: str = DEFAULT_MODEL_ID
    federation_digest: str = ""
    layers: tuple[str, ...] = ()
    elements: dict[str, dict[str, Any]] = field(default_factory=dict)
    relations: list[dict[str, Any]] = field(default_factory=list)
    endpoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    viewpoints: dict[str, Any] = field(
        default_factory=lambda: {"scenarios": {}, "machines": {}, "capabilities": {}}
    )
    issues: list[str] = field(default_factory=list)
    unresolved_references: list[dict[str, Any]] = field(default_factory=list)
    subsystems: list[dict[str, Any]] = field(default_factory=list)
    boundary_bindings: list[dict[str, Any]] = field(default_factory=list)
    quarantined_bindings: list[dict[str, Any]] = field(default_factory=list)
    schema_version: int = IR_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.federation_digest:
            self.federation_digest = compute_federation_digest(
                root_model_id=self.model_id,
                root_backend=self.backend,
                root_digest=self.model_digest,
            )

    @classmethod
    def from_projection(
        cls,
        *,
        backend: str,
        model_digest: str,
        elements: dict[str, dict[str, Any]],
        relations: list[dict[str, Any]],
        endpoints: dict[str, dict[str, Any]] | None = None,
        issues: list[str] | None = None,
        viewpoints: dict[str, Any] | None = None,
        unresolved_references: list[dict[str, Any]] | None = None,
        layers: tuple[str, ...] = (),
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        norm_elements = {
            uid: normalize_element(item, model_id=model_id, backend=backend)
            for uid, item in elements.items()
        }
        norm_relations = [
            normalize_relation(rel, model_id=model_id, backend=backend)
            for rel in relations
        ]
        norm_endpoints = {
            uid: {**dict(ep), "model_id": str(ep.get("model_id") or model_id), "backend": str(ep.get("backend") or backend)}
            for uid, ep in (endpoints or {}).items()
        }
        return cls(
            backend=backend,
            model_digest=model_digest,
            model_id=model_id,
            layers=tuple(layers),
            elements=norm_elements,
            relations=norm_relations,
            endpoints=norm_endpoints,
            viewpoints=viewpoints
            if viewpoints is not None
            else {"scenarios": {}, "machines": {}, "capabilities": {}},
            issues=list(issues or []),
            unresolved_references=list(unresolved_references or []),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "backend": self.backend,
            "model_id": self.model_id,
            "model_digest": self.model_digest,
            "federation_digest": self.federation_digest,
            "layers": list(self.layers),
            "elements": self.elements,
            "relations": self.relations,
            "endpoints": self.endpoints,
            "viewpoints": self.viewpoints,
            "issues": self.issues,
            "unresolved_references": self.unresolved_references,
            "subsystems": self.subsystems,
            "boundary_bindings": self.boundary_bindings,
            "quarantined_bindings": self.quarantined_bindings,
        }


def _quarantine(
    quarantined: list[dict[str, Any]],
    issues: list[str],
    *,
    binding: BoundaryBinding,
    code: str,
    message: str,
    remediation: str,
) -> None:
    quarantined.append(
        {
            "binding_id": binding.id,
            "kind": binding.kind,
            "code": code,
            "system_model_id": binding.system_model_id,
            "subsystem_model_id": binding.subsystem_model_id,
            "system_element_id": binding.system_element_id,
            "subsystem_element_id": binding.subsystem_element_id,
            "message": message,
            "remediation": remediation,
        }
    )
    issues.append(f"[{code}] {message}")


def compose(
    root: ArchitectureGraph,
    subsystems: list[ArchitectureGraph],
    bindings: list[BoundaryBinding] | None = None,
    *,
    records: dict[str, Any] | None = None,
    mount_metadata: dict[str, dict[str, Any]] | None = None,
) -> ArchitectureGraph:
    """Compose a root system model with zero or more mounted subsystem models (INT-01 & INT-02).

    Strict integrity guarantees:
    1. Colliding element IDs across models are detected BEFORE merging edges;
       any relation referencing a colliding element ID is dropped and reported
       so an edge can NEVER point into the wrong model.
    2. Duplicate mount IDs, relation IDs, and binding IDs are rejected explicitly.
    3. Swapped model ownership, missing endpoints, reversed flow directions,
       item-type mismatches (``FED-002``), unit mismatches, and missing
       evidence requirements are quarantined in ``quarantined_bindings`` and
       never enter ``relations``.
    4. Distinct relation semantics are preserved: ``BoundaryRefinement``,
       ``BoundaryInterfaceLink``, and ``BoundaryRequirementFlowdown``.
    """
    merged_elements: dict[str, dict[str, Any]] = {uid: dict(item) for uid, item in root.elements.items()}
    merged_endpoints: dict[str, dict[str, Any]] = {uid: dict(ep) for uid, ep in root.endpoints.items()}
    merged_relations: list[dict[str, Any]] = [dict(rel) for rel in root.relations]
    seen_relation_ids: set[str] = {str(r["id"]) for r in merged_relations}
    merged_issues: list[str] = list(root.issues)
    merged_unresolved: list[dict[str, Any]] = list(root.unresolved_references)
    merged_layers: list[str] = list(root.layers)
    merged_viewpoints: dict[str, dict[str, Any]] = {
        "scenarios": dict(root.viewpoints.get("scenarios", {})),
        "machines": dict(root.viewpoints.get("machines", {})),
        "capabilities": dict(root.viewpoints.get("capabilities", {})),
    }

    subsystem_index: dict[str, ArchitectureGraph] = {}
    subsystem_meta: list[dict[str, Any]] = []
    # Track per-subsystem colliding element IDs so their edges are never merged into root!
    colliding_by_sub: dict[str, set[str]] = {}
    mount_meta = mount_metadata or {}

    for sub in subsystems:
        if sub.model_id == root.model_id or sub.model_id in subsystem_index:
            merged_issues.append(f"Duplicate federated model_id '{sub.model_id}'")
            continue
        subsystem_index[sub.model_id] = sub
        meta_extra = mount_meta.get(sub.model_id, {})
        subsystem_meta.append(
            {
                "model_id": sub.model_id,
                "backend": sub.backend,
                "model_digest": sub.model_digest,
                "element_count": len(sub.elements),
                "relation_count": len(sub.relations),
                "layers": list(sub.layers),
                "entrypoint": meta_extra.get("entrypoint", ""),
                "manifest": meta_extra.get("manifest"),
                "refines_component_id": meta_extra.get("refines_component_id"),
                "root_element_id": meta_extra.get("root_element_id"),
            }
        )
        for layer in sub.layers:
            if layer not in merged_layers:
                merged_layers.append(layer)

        # Pass 1: Detect element ID collisions BEFORE merging any edges!
        sub_collisions: set[str] = set()
        for uid, elem in sub.elements.items():
            if uid in merged_elements:
                sub_collisions.add(uid)
                merged_issues.append(
                    f"Element ID collision across models '{merged_elements[uid]['model_id']}' "
                    f"and '{sub.model_id}': {uid}"
                )
            else:
                merged_elements[uid] = dict(elem)
        colliding_by_sub[sub.model_id] = sub_collisions

        for ep_uid, ep in sub.endpoints.items():
            if ep_uid not in merged_endpoints:
                merged_endpoints[ep_uid] = dict(ep)

        # Pass 2: Merge subsystem relations ONLY if neither endpoint collided AND relation ID is unique!
        for rel in sub.relations:
            rid = str(rel["id"])
            src, dst = str(rel.get("source", "")), str(rel.get("target", ""))
            if src in sub_collisions or dst in sub_collisions:
                merged_issues.append(
                    f"Quarantined relation '{rid}' in '{sub.model_id}' because endpoint collided with another model"
                )
                continue
            if rid in seen_relation_ids:
                merged_issues.append(f"Duplicate relation ID across federated models: '{rid}' in '{sub.model_id}'")
                continue
            seen_relation_ids.add(rid)
            merged_relations.append(dict(rel))

        merged_issues.extend(f"[{sub.model_id}] {msg}" for msg in sub.issues)
        merged_unresolved.extend(dict(u) for u in sub.unresolved_references)
        for vp_key in ("scenarios", "machines", "capabilities"):
            for vp_uid, vp_item in sub.viewpoints.get(vp_key, {}).items():
                if vp_uid in merged_viewpoints[vp_key]:
                    merged_issues.append(
                        f"Viewpoint ID collision in '{vp_key}' for subsystem '{sub.model_id}': {vp_uid}"
                    )
                    continue
                item_copy = dict(vp_item)
                item_copy.setdefault("model_id", sub.model_id)
                merged_viewpoints[vp_key][vp_uid] = item_copy

    # Build evidence lookup if records were provided (for requirement_flowdown validation)
    evidence_reqs: dict[str, dict[str, Any]] = {}
    evidence_links_by_req: dict[str, list[dict[str, Any]]] = {}
    if records is not None:
        for req in records.get("requirements", []):
            if req.get("status") != "rejected":
                evidence_reqs[str(req["id"])] = req
        for lk in records.get("links", []):
            if lk.get("status") != "rejected":
                evidence_links_by_req.setdefault(str(lk["record_id"]), []).append(lk)

    # Resolve all root exchanges by ID for interface_flow validation
    root_exchanges_by_id: dict[str, dict[str, Any]] = {
        str(r["id"]): r for r in root.relations if r.get("type") in ("FunctionalExchange", "ComponentExchange")
    }

    serialized_bindings: list[dict[str, Any]] = []
    quarantined_bindings: list[dict[str, Any]] = []
    seen_binding_ids: set[str] = set()
    valid_bindings_for_digest: list[BoundaryBinding] = []

    for binding in bindings or []:
        serialized_bindings.append(binding.to_dict())
        if binding.id in seen_binding_ids:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-003",
                message=f"Duplicate boundary binding ID '{binding.id}'",
                remediation="Assign a unique binding ID to every boundary contract entry.",
            )
            continue
        seen_binding_ids.add(binding.id)
        valid_bindings_for_digest.append(binding)

        # Ownership guard: reject swapped system_model_id / subsystem_model_id!
        if binding.system_model_id != root.model_id:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-005",
                message=(
                    f"Boundary binding '{binding.id}' declares system_model_id='{binding.system_model_id}' "
                    f"but root model is '{root.model_id}' (possible swapped model IDs)."
                ),
                remediation=f"Set system_model_id to '{root.model_id}' and subsystem_model_id to a mounted subsystem.",
            )
            continue

        if binding.subsystem_model_id == root.model_id:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-005",
                message=f"Boundary binding '{binding.id}' points subsystem_model_id to root '{root.model_id}'.",
                remediation="Set subsystem_model_id to a mounted subsystem model_id (e.g. 'subsys:audio_dsp').",
            )
            continue

        target_sub = subsystem_index.get(binding.subsystem_model_id)
        if target_sub is None:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-001",
                message=f"Boundary binding '{binding.id}' references unmounted subsystem '{binding.subsystem_model_id}'.",
                remediation="Declare the subsystem in config/model.toml [[subsystems]] or remove the stale binding.",
            )
            continue

        sub_collisions = colliding_by_sub.get(target_sub.model_id, set())
        if binding.subsystem_element_id in sub_collisions:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-003",
                message=(
                    f"Boundary binding '{binding.id}' references colliding subsystem element "
                    f"'{binding.subsystem_element_id}' in '{target_sub.model_id}'."
                ),
                remediation="Resolve the element ID collision before binding across models.",
            )
            continue

        # --- Distinct semantics for requirement_flowdown ---
        if binding.kind == "requirement_flowdown":
            sub_elem = target_sub.elements.get(binding.subsystem_element_id)
            if sub_elem is None:
                _quarantine(
                    quarantined_bindings,
                    merged_issues,
                    binding=binding,
                    code="FED-001",
                    message=(
                        f"Boundary binding '{binding.id}' subsystem element '{binding.subsystem_element_id}' "
                        f"not found in '{target_sub.model_id}'."
                    ),
                    remediation="Point subsystem_element_id to an existing SysML v2 requirement, action, or part ID.",
                )
                continue

            req_status = "unverified_without_records"
            evidence_backed = False
            if records is not None:
                req_rec = evidence_reqs.get(binding.system_element_id)
                if req_rec is None:
                    _quarantine(
                        quarantined_bindings,
                        merged_issues,
                        binding=binding,
                        code="FED-008",
                        message=(
                            f"Boundary binding '{binding.id}' references missing or rejected evidence requirement "
                            f"'{binding.system_element_id}'."
                        ),
                        remediation="Reference an active requirement ID present in the project evidence records.",
                    )
                    continue
                supporting = evidence_links_by_req.get(binding.system_element_id, [])
                if not supporting:
                    _quarantine(
                        quarantined_bindings,
                        merged_issues,
                        binding=binding,
                        code="FED-008",
                        message=(
                            f"Boundary binding '{binding.id}' requirement '{binding.system_element_id}' "
                            "has no supporting system-level model trace link in evidence records."
                        ),
                        remediation="Add an explicit requirement-to-model link in evidence records before flowdown.",
                    )
                    continue
                req_status = str(req_rec.get("status", "draft"))
                evidence_backed = True

            merged_relations.append(
                normalize_relation(
                    {
                        "id": binding.id,
                        "type": "BoundaryRequirementFlowdown",
                        "name": binding.description or f"flowdown {binding.system_element_id}",
                        "source": binding.subsystem_element_id,
                        "target": binding.system_element_id,
                        "source_endpoint": binding.subsystem_element_id,
                        "target_endpoint": binding.system_element_id,
                        "layer": sub_elem.get("layer"),
                        "attributes": {
                            "boundary_kind": binding.kind,
                            "system_model_id": binding.system_model_id,
                            "subsystem_model_id": binding.subsystem_model_id,
                            "system_endpoint_kind": "evidence_requirement",
                            "requirement_status": req_status,
                            "evidence_backed": evidence_backed,
                        },
                    },
                    model_id=binding.subsystem_model_id,
                    backend="federated",
                    provenance_kind="federated_boundary",
                )
            )
            continue

        # --- Resolve system & subsystem endpoints for refines_component and interface_flow ---
        sub_elem = target_sub.elements.get(binding.subsystem_element_id)
        if sub_elem is None:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-001",
                message=(
                    f"Boundary binding '{binding.id}' missing subsystem element "
                    f"'{binding.subsystem_element_id}' in '{target_sub.model_id}'."
                ),
                remediation="Update subsystem_element_id to an existing element ID in the mounted subsystem.",
            )
            continue

        sys_elem = root.elements.get(binding.system_element_id)
        sys_ep = root.endpoints.get(binding.system_element_id)
        sys_ex = root_exchanges_by_id.get(binding.system_element_id)

        if binding.kind == "refines_component":
            if sys_elem is None:
                _quarantine(
                    quarantined_bindings,
                    merged_issues,
                    binding=binding,
                    code="FED-001",
                    message=(
                        f"Boundary binding '{binding.id}' missing system element "
                        f"'{binding.system_element_id}' in '{root.model_id}'."
                    ),
                    remediation="Point system_element_id to an existing component or function UUID in the root model.",
                )
                continue
            merged_relations.append(
                normalize_relation(
                    {
                        "id": binding.id,
                        "type": "BoundaryRefinement",
                        "name": binding.description or binding.kind,
                        "source": binding.subsystem_element_id,
                        "target": binding.system_element_id,
                        "source_endpoint": binding.subsystem_element_id,
                        "target_endpoint": binding.system_element_id,
                        "layer": sub_elem.get("layer"),
                        "attributes": {
                            "boundary_kind": binding.kind,
                            "system_model_id": binding.system_model_id,
                            "subsystem_model_id": binding.subsystem_model_id,
                            "system_endpoint_kind": "element",
                        },
                    },
                    model_id=binding.subsystem_model_id,
                    backend="federated",
                    provenance_kind="federated_boundary",
                )
            )
            continue

        # --- interface_flow: accepts native Capella port/exchange endpoint OR component element ---
        resolved_sys_target: str | None = None
        resolved_sys_ep_id: str = binding.system_element_id
        sys_ep_kind = "element"
        inferred_sys_direction: str | None = None
        inferred_sys_items: set[str] = set()

        if sys_ep is not None:
            resolved_sys_target = str(sys_ep.get("owner") or binding.system_element_id)
            sys_ep_kind = str(sys_ep.get("kind") or "port")
            if sys_ep.get("direction") in VALID_DIRECTIONS:
                inferred_sys_direction = str(sys_ep["direction"])
            for iname in sys_ep.get("exchange_item_names", []):
                inferred_sys_items.add(str(iname))
        elif sys_ex is not None:
            resolved_sys_target = str(sys_ex["target"])
            sys_ep_kind = "exchange"
            for iname in (sys_ex.get("attributes") or {}).get("exchange_item_names", []):
                inferred_sys_items.add(str(iname))
        elif sys_elem is not None:
            resolved_sys_target = binding.system_element_id
            sys_ep_kind = "element"
        else:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-001",
                message=(
                    f"Boundary binding '{binding.id}' missing system interface/port/element "
                    f"'{binding.system_element_id}' in '{root.model_id}'."
                ),
                remediation="Point system_element_id to a valid Capella port, exchange, or component UUID.",
            )
            continue

        sub_attrs = sub_elem.get("attributes") or {}

        # Direction compatibility check (catches reversed flows!)
        expected_dir = binding.expected_direction or inferred_sys_direction
        actual_dir = sub_attrs.get("direction")
        if expected_dir in ("in", "out") and actual_dir in ("in", "out") and expected_dir != actual_dir:
            _quarantine(
                quarantined_bindings,
                merged_issues,
                binding=binding,
                code="FED-006",
                message=(
                    f"Boundary flow direction mismatch on '{binding.id}': system endpoint "
                    f"'{binding.system_element_id}' expects '{expected_dir}', subsystem port "
                    f"'{binding.subsystem_element_id}' declares '{actual_dir}'."
                ),
                remediation=f"Align the SysML v2 port direction with '{expected_dir}' or fix the binding endpoint.",
            )
            continue

        # Item type contract check (retains FED-002 AND quarantines invalid edge;
        # accepts declared KerML subtypes e.g. `item def EnhancedAudioFrame :> AudioFrame`).
        actual_item_type = sub_attrs.get("item_type")

        def _matches_item_type(expected_type: str) -> tuple[bool, bool]:
            if actual_item_type == expected_type:
                return True, False
            if not actual_item_type:
                return False, False
            if expected_type in (sub_attrs.get("item_supertypes") or ()):
                return True, True
            for el in target_sub.elements.values():
                el_attrs = el.get("attributes") or {}
                if el.get("name") == actual_item_type or el_attrs.get("qualified_name") == actual_item_type:
                    supers = set(el_attrs.get("supertype_names") or ()) | set(el_attrs.get("supertype_qnames") or ())
                    if expected_type in supers:
                        return True, True
            return False, False

        subtype_matched = False
        if binding.expected_item_type is not None:
            ok_type, is_sub = _matches_item_type(binding.expected_item_type)
            if not ok_type:
                _quarantine(
                    quarantined_bindings,
                    merged_issues,
                    binding=binding,
                    code="FED-002",
                    message=(
                        f"Boundary contract mismatch on '{binding.id}': expected item type "
                        f"'{binding.expected_item_type}', found '{actual_item_type}'"
                    ),
                    remediation=f"Align the SysML v2 port item type with '{binding.expected_item_type}'.",
                )
                continue
            subtype_matched = is_sub
        elif inferred_sys_items:
            matched_any = False
            for exp_item in sorted(inferred_sys_items):
                ok_type, is_sub = _matches_item_type(exp_item)
                if ok_type:
                    matched_any = True
                    subtype_matched = is_sub
                    break
            if not matched_any:
                _quarantine(
                    quarantined_bindings,
                    merged_issues,
                    binding=binding,
                    code="FED-002",
                    message=(
                        f"Boundary contract mismatch on '{binding.id}': Capella endpoint carries "
                        f"{sorted(inferred_sys_items)}, found '{actual_item_type}'"
                    ),
                    remediation="Align the SysML v2 port item type with the Capella ExchangeItem.",
                )
                continue

        # Optional unit check
        if binding.expected_unit is not None:
            actual_units = set((sub_attrs.get("_units") or {}).values())
            if binding.expected_unit not in actual_units and sub_attrs.get("unit") != binding.expected_unit:
                _quarantine(
                    quarantined_bindings,
                    merged_issues,
                    binding=binding,
                    code="FED-007",
                    message=(
                        f"Boundary unit mismatch on '{binding.id}': expected unit '{binding.expected_unit}', "
                        f"found {sorted(actual_units) or 'none'}."
                    ),
                    remediation=f"Declare matching unit '[{binding.expected_unit}]' on the bound subsystem element.",
                )
                continue

        merged_relations.append(
            normalize_relation(
                {
                    "id": binding.id,
                    "type": "BoundaryInterfaceLink",
                    "name": binding.description or binding.kind,
                    "source": binding.subsystem_element_id,
                    "target": resolved_sys_target,
                    "source_endpoint": binding.subsystem_element_id,
                    "target_endpoint": resolved_sys_ep_id,
                    "layer": sub_elem.get("layer"),
                    "attributes": {
                        "boundary_kind": binding.kind,
                        "system_model_id": binding.system_model_id,
                        "subsystem_model_id": binding.subsystem_model_id,
                        "system_endpoint_kind": sys_ep_kind,
                        **({"direction": actual_dir} if actual_dir else {}),
                        **({"item_type": actual_item_type} if actual_item_type else {}),
                        **({"subtype_match": True} if subtype_matched else {}),
                        **(
                            {"expected_item_type": binding.expected_item_type}
                            if binding.expected_item_type is not None
                            else {}
                        ),
                    },
                },
                model_id=binding.subsystem_model_id,
                backend="federated",
                provenance_kind="federated_boundary",
            )
        )

    fed_digest = compute_federation_digest(
        root_model_id=root.model_id,
        root_backend=root.backend,
        root_digest=root.model_digest,
        subsystems=subsystem_meta,
        bindings=valid_bindings_for_digest,
    )

    backend_label = "federated" if subsystems else root.backend
    return ArchitectureGraph(
        backend=backend_label,
        model_digest=root.model_digest,
        model_id=root.model_id,
        federation_digest=fed_digest,
        layers=tuple(merged_layers),
        elements=merged_elements,
        relations=merged_relations,
        endpoints=merged_endpoints,
        viewpoints=merged_viewpoints,
        issues=merged_issues,
        unresolved_references=merged_unresolved,
        subsystems=subsystem_meta,
        boundary_bindings=serialized_bindings,
        quarantined_bindings=quarantined_bindings,
    )
