"""Eclipse Capella / Arcadia ModelBackend adapter.

Wraps SEH's proven Capella/py-capellambse inspection, semantic graph extraction,
Arcadia projection, native port/exchange endpoint exposure, behavioral
viewpoint extraction, and bounded change application behind ``ModelBackend``.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .. import architecture, changes, evidence, inspection, viewpoints
from ..ir import ARCADIA_LAYERS, ArchitectureGraph, DEFAULT_MODEL_ID
from .base import BackendCapabilities


def _extract_capella_endpoints(
    context: dict[str, Any],
    elements: dict[str, dict[str, Any]],
    relations: list[dict[str, Any]],
    *,
    model_id: str,
) -> dict[str, dict[str, Any]]:
    """Expose native Capella ports and exchanges (with attached ExchangeItems) for boundary binding."""
    nodes = context.get("nodes", {})
    edges = context.get("edges", [])
    parents: dict[str, str] = {}
    exchange_items_by_ex: dict[str, list[str]] = defaultdict(list)

    for edge in edges:
        rel = edge.get("relation")
        if rel == "contains":
            parents[edge["target"]] = edge["source"]
        elif rel == "exchangedItems":
            exchange_items_by_ex[edge["source"]].append(edge["target"])

    # Map port UUID -> attached ExchangeItem names via incident FunctionalExchanges
    port_items: dict[str, set[str]] = defaultdict(set)
    endpoints: dict[str, dict[str, Any]] = {}

    for r in relations:
        if r.get("type") == "FunctionalExchange":
            ex_id = r["id"]
            ei_ids = exchange_items_by_ex.get(ex_id, [])
            ei_names = sorted({str(nodes[eid].get("name", "")) for eid in ei_ids if eid in nodes and nodes[eid].get("name")})
            for ep_id in (r.get("source_endpoint"), r.get("target_endpoint")):
                if ep_id:
                    port_items[ep_id].update(ei_names)
            endpoints[ex_id] = {
                "id": ex_id,
                "kind": "exchange",
                "type": "FunctionalExchange",
                "name": r.get("name", ""),
                "owner": r.get("target"),
                "source": r.get("source"),
                "target": r.get("target"),
                "source_endpoint": r.get("source_endpoint"),
                "target_endpoint": r.get("target_endpoint"),
                "direction": "inout",
                "exchange_item_ids": ei_ids,
                "exchange_item_names": ei_names,
                "layer": r.get("layer"),
                "model_id": model_id,
                "backend": "capella",
            }

    for uid, node in nodes.items():
        short_type = str(node.get("type", "")).rsplit(":", 1)[-1]
        if short_type not in ("FunctionInputPort", "FunctionOutputPort", "PhysicalPort", "ComponentPort"):
            continue
        owner_id = parents.get(uid)
        owner_elem = elements.get(owner_id or "")
        direction = (
            "in"
            if short_type == "FunctionInputPort"
            else "out"
            if short_type == "FunctionOutputPort"
            else "inout"
        )
        endpoints[uid] = {
            "id": uid,
            "kind": "port",
            "type": short_type,
            "name": node.get("name", ""),
            "owner": owner_id,
            "owner_name": owner_elem["name"] if owner_elem else "",
            "direction": direction,
            "exchange_item_names": sorted(port_items.get(uid, set())),
            "layer": owner_elem["layer"] if owner_elem else None,
            "model_id": model_id,
            "backend": "capella",
        }

    return endpoints


class CapellaBackend:
    """ModelBackend implementation for Eclipse Capella 7.1.0 / Arcadia projects."""

    name: str = "capella"
    capabilities: BackendCapabilities = BackendCapabilities(
        supports_layers=True,
        supports_native_validation=True,
        supports_native_diagrams=True,
        supports_bounded_edits=True,
        supports_federated_subsystems=True,
    )

    def inspect(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        return inspection.inspect_capella_project(root, workcopy=workcopy)

    def model_context(self, root: Path, workcopy: str | None = None) -> dict[str, Any]:
        return evidence.capella_model_context(root, workcopy=workcopy)

    def project(
        self,
        context: dict[str, Any],
        *,
        model_id: str = DEFAULT_MODEL_ID,
    ) -> ArchitectureGraph:
        elements, relations, issues = architecture.project(context, model_id=model_id)
        endpoints = _extract_capella_endpoints(context, elements, relations, model_id=model_id)
        vp_data, vp_issues = viewpoints.extract(context)
        return ArchitectureGraph.from_projection(
            backend=self.name,
            model_digest=str(context["base_digest"]),
            elements=elements,
            relations=relations,
            endpoints=endpoints,
            issues=[*issues, *vp_issues],
            viewpoints=vp_data,
            unresolved_references=list(context.get("unresolved_references", [])),
            layers=ARCADIA_LAYERS,
            model_id=model_id,
        )

    def extract_viewpoints(
        self,
        context: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        return viewpoints.extract(context)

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
        return changes.apply_change(
            root,
            records,
            proposal,
            workcopy,
            source_workcopy,
            allow_draft=allow_draft,
        )
