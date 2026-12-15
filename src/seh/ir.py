"""Canonical, backend-neutral and federation-ready Architecture IR.

Every model backend (Eclipse Capella / Arcadia, SysML v2, or composed
Arcadia-system + SysML-v2-subsystem architectures) projects into this IR so
downstream SEH engines (quality linting, HW/SW co-design, ICDs, impact
analysis, verification, and the interactive Architecture Explorer) operate on
one consistent semantic graph.

Two design invariants keep federation simple and lossless:
1. Every element and relation carries a ``model_id`` (default ``"system"`` for
   the root model, e.g. ``"subsys:audio_dsp"`` for a mounted subsystem).
2. ``layer`` is an optional view/tier label (``OA``/``SA``/``LA``/``PA`` for
   Arcadia; optional or subsystem-defined tiers for SysML v2).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

IR_SCHEMA_VERSION = 1
DEFAULT_MODEL_ID = "system"
ARCADIA_LAYERS: tuple[str, ...] = ("OA", "SA", "LA", "PA")
BOUNDARY_KINDS: frozenset[str] = frozenset(
    {"refines_component", "interface_flow", "requirement_flowdown"}
)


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

    def __post_init__(self) -> None:
        if self.kind not in BOUNDARY_KINDS:
            allowed = ", ".join(sorted(BOUNDARY_KINDS))
            raise ValueError(f"Unsupported boundary binding kind '{self.kind}'; expected one of: {allowed}")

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
) -> dict[str, Any]:
    """Normalize a projected relation dictionary into canonical IR shape."""
    rel = dict(raw)
    rel["model_id"] = str(rel.get("model_id") or model_id)
    rel["backend"] = str(rel.get("backend") or backend)
    rel.setdefault("layer", None)
    rel.setdefault("name", "")
    rel.setdefault("source_endpoint", rel.get("source"))
    rel.setdefault("target_endpoint", rel.get("target"))
    rel.setdefault("attributes", {})
    return rel


@dataclass
class ArchitectureGraph:
    """Backend-neutral, federation-ready projected architecture graph."""

    backend: str
    model_digest: str
    model_id: str = DEFAULT_MODEL_ID
    layers: tuple[str, ...] = ()
    elements: dict[str, dict[str, Any]] = field(default_factory=dict)
    relations: list[dict[str, Any]] = field(default_factory=list)
    viewpoints: dict[str, Any] = field(
        default_factory=lambda: {"scenarios": {}, "machines": {}, "capabilities": {}}
    )
    issues: list[str] = field(default_factory=list)
    unresolved_references: list[dict[str, Any]] = field(default_factory=list)
    subsystems: list[dict[str, Any]] = field(default_factory=list)
    boundary_bindings: list[dict[str, Any]] = field(default_factory=list)
    schema_version: int = IR_SCHEMA_VERSION

    @classmethod
    def from_projection(
        cls,
        *,
        backend: str,
        model_digest: str,
        elements: dict[str, dict[str, Any]],
        relations: list[dict[str, Any]],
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
        return cls(
            backend=backend,
            model_digest=model_digest,
            model_id=model_id,
            layers=tuple(layers),
            elements=norm_elements,
            relations=norm_relations,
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
            "layers": list(self.layers),
            "elements": self.elements,
            "relations": self.relations,
            "viewpoints": self.viewpoints,
            "issues": self.issues,
            "unresolved_references": self.unresolved_references,
            "subsystems": self.subsystems,
            "boundary_bindings": self.boundary_bindings,
        }


def compose(
    root: ArchitectureGraph,
    subsystems: list[ArchitectureGraph],
    bindings: list[BoundaryBinding] | None = None,
) -> ArchitectureGraph:
    """Compose a root system model with zero or more mounted subsystem models.

    Federation is strictly read-only boundary composition:
    - Each graph retains its own ``model_id`` and ``backend`` provenance.
    - Element IDs must be globally unique across composed models; collisions
      are recorded explicitly as issues rather than silently overwritten.
    - Every ``BoundaryBinding`` is validated against both endpoints and
      projected as an explicit cross-model relation (``BoundaryRefinement`` or
      ``BoundaryInterfaceLink``) so downstream analysis can traverse across
      Arcadia -> SysML v2 boundaries.
    """
    merged_elements: dict[str, dict[str, Any]] = {
        uid: dict(item) for uid, item in root.elements.items()
    }
    merged_relations: list[dict[str, Any]] = [dict(rel) for rel in root.relations]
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

    for sub in subsystems:
        if sub.model_id == root.model_id or sub.model_id in subsystem_index:
            merged_issues.append(f"Duplicate federated model_id '{sub.model_id}'")
            continue
        subsystem_index[sub.model_id] = sub
        subsystem_meta.append(
            {
                "model_id": sub.model_id,
                "backend": sub.backend,
                "model_digest": sub.model_digest,
                "element_count": len(sub.elements),
                "relation_count": len(sub.relations),
                "layers": list(sub.layers),
            }
        )
        for layer in sub.layers:
            if layer not in merged_layers:
                merged_layers.append(layer)
        for uid, elem in sub.elements.items():
            if uid in merged_elements:
                merged_issues.append(
                    f"Element ID collision across models '{merged_elements[uid]['model_id']}' "
                    f"and '{sub.model_id}': {uid}"
                )
                continue
            merged_elements[uid] = dict(elem)
        merged_relations.extend(dict(rel) for rel in sub.relations)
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

    serialized_bindings: list[dict[str, Any]] = []
    for binding in bindings or []:
        serialized_bindings.append(binding.to_dict())
        target_sub = subsystem_index.get(binding.subsystem_model_id)
        if target_sub is None:
            merged_issues.append(
                f"Boundary binding '{binding.id}' references unmounted subsystem '{binding.subsystem_model_id}'"
            )
            continue
        if binding.kind == "requirement_flowdown":
            # Requirement IDs live in evidence records or subsystem elements; check subsystem side if present.
            if binding.subsystem_element_id not in target_sub.elements:
                merged_issues.append(
                    f"Boundary binding '{binding.id}' subsystem requirement/element not found: "
                    f"{binding.subsystem_element_id}"
                )
            continue

        sys_elem = root.elements.get(binding.system_element_id)
        sub_elem = target_sub.elements.get(binding.subsystem_element_id)
        if sys_elem is None:
            merged_issues.append(
                f"Boundary binding '{binding.id}' missing system element '{binding.system_element_id}' "
                f"in '{root.model_id}'"
            )
            continue
        if sub_elem is None:
            merged_issues.append(
                f"Boundary binding '{binding.id}' missing subsystem element '{binding.subsystem_element_id}' "
                f"in '{target_sub.model_id}'"
            )
            continue

        if binding.expected_item_type is not None:
            actual_item_type = (sub_elem.get("attributes") or {}).get("item_type")
            if actual_item_type != binding.expected_item_type:
                merged_issues.append(
                    f"Boundary contract mismatch on '{binding.id}': expected item type "
                    f"'{binding.expected_item_type}', found '{actual_item_type}'"
                )

        rel_type = (
            "BoundaryRefinement"
            if binding.kind == "refines_component"
            else "BoundaryInterfaceLink"
        )
        merged_relations.append(
            normalize_relation(
                {
                    "id": binding.id,
                    "type": rel_type,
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
                        **(
                            {"expected_item_type": binding.expected_item_type}
                            if binding.expected_item_type is not None
                            else {}
                        ),
                    },
                },
                model_id=binding.subsystem_model_id,
                backend="federated",
            )
        )

    backend_label = "federated" if subsystems else root.backend
    return ArchitectureGraph(
        backend=backend_label,
        model_digest=root.model_digest,
        model_id=root.model_id,
        layers=tuple(merged_layers),
        elements=merged_elements,
        relations=merged_relations,
        viewpoints=merged_viewpoints,
        issues=merged_issues,
        unresolved_references=merged_unresolved,
        subsystems=subsystem_meta,
        boundary_bindings=serialized_bindings,
    )
