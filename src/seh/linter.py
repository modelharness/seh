"""Automated Arcadia architecture quality linter and Health Scorecard.

Evaluates a saved Capella/Arcadia semantic graph (and optional SEH evidence
records) against 16 deterministic systems-engineering rules spanning five
categories: Allocation, Traceability, Interfaces, Deployment, and Hygiene.

This linter is a fast, deterministic static check — it complements rather than
replaces native Eclipse Capella Sirius validation or human engineering review.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import architecture, guided
from .inspection import InspectionError

LAYERS: tuple[str, ...] = architecture.LAYERS
SEVERITIES: tuple[str, ...] = ("error", "warning", "info")
CATEGORIES: tuple[str, ...] = ("Allocation", "Traceability", "Interfaces", "Deployment", "Hygiene")

SEVERITY_DEDUCTION: dict[str, int] = {"error": 10, "warning": 3, "info": 1}
SEVERITY_RULE_CAP: dict[str, int] = {"error": 50, "warning": 25, "info": 10}


@dataclass(frozen=True)
class RuleSpec:
    code: str
    severity: str
    category: str
    title: str
    remediation: str


RULES: dict[str, RuleSpec] = {
    "ARC-001": RuleSpec(
        code="ARC-001",
        severity="error",
        category="Allocation",
        title="Unallocated leaf function or activity",
        remediation="Allocate the leaf function/activity to an owning component or entity in the same layer.",
    ),
    "ARC-002": RuleSpec(
        code="ARC-002",
        severity="warning",
        category="Allocation",
        title="Function allocated to multiple components",
        remediation="Assign a single owning component per leaf function (or split the function across owners).",
    ),
    "ARC-003": RuleSpec(
        code="ARC-003",
        severity="warning",
        category="Allocation",
        title="Idle or orphan leaf component",
        remediation="Allocate functions to this component, connect exchanges/deployments, or remove the unused element.",
    ),
    "ARC-004": RuleSpec(
        code="ARC-004",
        severity="warning",
        category="Traceability",
        title="Unrealized upper-layer leaf function",
        remediation="Add a FunctionRealization from the next lower Arcadia layer to refine this function.",
    ),
    "ARC-005": RuleSpec(
        code="ARC-005",
        severity="warning",
        category="Traceability",
        title="Unjustified lower-layer leaf function",
        remediation="Link this function to an upper-layer function via FunctionRealization or document derived scope.",
    ),
    "ARC-006": RuleSpec(
        code="ARC-006",
        severity="warning",
        category="Traceability",
        title="Requirement missing complete 4-layer trace",
        remediation="Connect explicit candidate_target/realization chains spanning OA, SA, LA, and PA.",
    ),
    "ARC-007": RuleSpec(
        code="ARC-007",
        severity="warning",
        category="Traceability",
        title="Requirement missing acceptance criteria",
        remediation="Add one or more concrete, verifiable acceptance_criteria entries to the requirement record.",
    ),
    "ARC-008": RuleSpec(
        code="ARC-008",
        severity="info",
        category="Traceability",
        title="Stakeholder need not covered by any requirement",
        remediation="Derive at least one requirement referencing this need ID (or mark the need rejected).",
    ),
    "ARC-009": RuleSpec(
        code="ARC-009",
        severity="warning",
        category="Interfaces",
        title="Untyped logical or physical functional exchange",
        remediation="Attach one or more ExchangeItems to this LA/PA FunctionalExchange to formalize the ICD contract.",
    ),
    "ARC-010": RuleSpec(
        code="ARC-010",
        severity="info",
        category="Interfaces",
        title="Unused ExchangeItem definition",
        remediation="Convey this ExchangeItem on an interface/exchange or remove obsolete data definitions.",
    ),
    "ARC-011": RuleSpec(
        code="ARC-011",
        severity="warning",
        category="Interfaces",
        title="Unconnected function port",
        remediation="Connect this FunctionInputPort/FunctionOutputPort to a FunctionalExchange or remove the dangling port.",
    ),
    "ARC-012": RuleSpec(
        code="ARC-012",
        severity="error",
        category="Interfaces",
        title="Functional data-flow cycle within layer",
        remediation="Break or explicitly review cyclic functional dependencies within the same Arcadia layer.",
    ),
    "ARC-013": RuleSpec(
        code="ARC-013",
        severity="error",
        category="Deployment",
        title="Undeployed PA behavior component",
        remediation="Deploy this PA BEHAVIOR component onto a PA NODE component via a PartDeploymentLink.",
    ),
    "ARC-014": RuleSpec(
        code="ARC-014",
        severity="warning",
        category="Deployment",
        title="Isolated PA hardware node",
        remediation="Deploy behavior components onto this PA NODE and/or connect it with a PhysicalLink.",
    ),
    "ARC-015": RuleSpec(
        code="ARC-015",
        severity="warning",
        category="Hygiene",
        title="Unnamed or duplicate sibling element",
        remediation="Give every model element a clear, unique name among siblings of the same type.",
    ),
    "ARC-016": RuleSpec(
        code="ARC-016",
        severity="info",
        category="Hygiene",
        title="High-coupling architecture hotspot",
        remediation="Consider decomposing this high fan-in/fan-out element to reduce interface coupling.",
    ),
}


def _grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _tarjan_cycles(nodes: list[str], adjacency: dict[str, list[str]]) -> list[list[str]]:
    """Return deterministic strongly connected components representing cycles (len >= 2 or self-loop)."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(set(adjacency.get(v, []))):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            comp.sort()
            if len(comp) > 1 or (len(comp) == 1 and comp[0] in adjacency.get(comp[0], [])):
                cycles.append(comp)

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)
    cycles.sort()
    return cycles


def _finding(
    rule_code: str,
    *,
    layer: str,
    element_id: str | None,
    element_name: str,
    message: str,
    record_id: str | None = None,
    related_ids: list[str] | None = None,
) -> dict[str, Any]:
    spec = RULES[rule_code]
    item: dict[str, Any] = {
        "rule": spec.code,
        "severity": spec.severity,
        "category": spec.category,
        "title": spec.title,
        "layer": layer,
        "element_id": element_id,
        "element_name": element_name,
        "message": message,
        "remediation": spec.remediation,
    }
    if record_id is not None:
        item["record_id"] = record_id
    if related_ids:
        item["related_ids"] = sorted(set(related_ids))
    return item


def lint_architecture(
    context: dict[str, Any],
    *,
    records: dict[str, Any] | None = None,
    disabled_rules: set[str] | None = None,
    hotspot_threshold: int = 8,
) -> dict[str, Any]:
    """Run all deterministic Arcadia quality rules on a loaded model context."""
    disabled = {r.upper() for r in (disabled_rules or set())}
    unknown_rules = disabled - set(RULES)
    if unknown_rules:
        raise InspectionError("Unknown lint rule(s): " + ", ".join(sorted(unknown_rules)))
    if hotspot_threshold < 2:
        raise InspectionError("hotspot_threshold must be >= 2")

    raw_nodes: dict[str, dict[str, Any]] = context["nodes"]
    raw_edges: list[dict[str, Any]] = context["edges"]
    node_types = {uid: node["type"].rsplit(":", 1)[-1] for uid, node in raw_nodes.items()}

    elements, relations, projection_issues = architecture.project(context)

    # Parent/child hierarchy maps
    child_functions: dict[str, list[str]] = defaultdict(list)
    child_components: dict[str, list[str]] = defaultdict(list)
    for uid, elem in elements.items():
        parent_id = elem.get("parent")
        if parent_id in elements:
            if elem["category"] == "function" and elements[parent_id]["category"] == "function":
                child_functions[parent_id].append(uid)
            elif elem["category"] == "component" and elements[parent_id]["category"] == "component":
                child_components[parent_id].append(uid)

    def _is_root_function(uid: str) -> bool:
        parent_id = elements[uid].get("parent")
        p_type = node_types.get(parent_id, "") if parent_id else ""
        return p_type.endswith(("FunctionPkg", "ActivityPkg"))

    leaf_functions: dict[str, dict[str, Any]] = {
        uid: elem
        for uid, elem in elements.items()
        if elem["category"] == "function" and uid not in child_functions and not _is_root_function(uid)
    }
    leaf_components: dict[str, dict[str, Any]] = {
        uid: elem
        for uid, elem in elements.items()
        if elem["category"] == "component" and uid not in child_components
    }

    # Relation indexes
    func_owners: dict[str, list[str]] = defaultdict(list)
    comp_funcs: dict[str, list[str]] = defaultdict(list)
    func_realizes_up: dict[str, list[str]] = defaultdict(list)  # lower -> upper
    func_realized_by: dict[str, list[str]] = defaultdict(list)  # upper -> lower
    comp_exchanges: dict[str, list[str]] = defaultdict(list)
    func_exchanges_incident: dict[str, list[str]] = defaultdict(list)
    func_flow_adj: dict[str, dict[str, list[str]]] = {layer: defaultdict(list) for layer in LAYERS}
    deployed_on_node: dict[str, list[str]] = defaultdict(list)  # behavior -> nodes
    node_deployments: dict[str, list[str]] = defaultdict(list)  # node -> behaviors
    node_links: dict[str, list[str]] = defaultdict(list)  # node -> physical link IDs
    connected_ports: set[str] = set()

    for rel in relations:
        rtype = rel["type"]
        src = rel["source"]
        dst = rel["target"]
        if rtype == "ComponentFunctionalAllocation":
            comp_funcs[src].append(dst)
            func_owners[dst].append(src)
        elif rtype == "FunctionRealization":
            func_realizes_up[src].append(dst)
            func_realized_by[dst].append(src)
        elif rtype == "FunctionalExchange":
            func_exchanges_incident[src].append(rel["id"])
            func_exchanges_incident[dst].append(rel["id"])
            if rel.get("source_endpoint"):
                connected_ports.add(rel["source_endpoint"])
            if rel.get("target_endpoint"):
                connected_ports.add(rel["target_endpoint"])
            if src in leaf_functions and dst in leaf_functions and elements[src]["layer"] == elements[dst]["layer"]:
                func_flow_adj[elements[src]["layer"]][src].append(dst)
        elif rtype == "ComponentExchange":
            comp_exchanges[src].append(rel["id"])
            comp_exchanges[dst].append(rel["id"])
        elif rtype == "PartDeploymentLink":
            deployed_on_node[src].append(dst)
            node_deployments[dst].append(src)
        elif rtype == "PhysicalLink":
            node_links[src].append(rel["id"])
            node_links[dst].append(rel["id"])

    # ExchangeItem conveyance from raw edges
    conveyed_by_exchange: dict[str, list[str]] = defaultdict(list)
    used_exchange_items: set[str] = set()
    for edge in raw_edges:
        if edge["relation"] == "exchangedItems":
            conveyed_by_exchange[edge["source"]].append(edge["target"])
            used_exchange_items.add(edge["target"])

    # Populated layers (count of leaf functions per layer)
    leaf_funcs_by_layer: dict[str, list[str]] = {layer: [] for layer in LAYERS}
    for uid, elem in leaf_functions.items():
        leaf_funcs_by_layer[elem["layer"]].append(uid)

    findings: list[dict[str, Any]] = []

    def add(rule_code: str, **kwargs: Any) -> None:
        if rule_code not in disabled:
            findings.append(_finding(rule_code, **kwargs))

    # --- Category A: Allocation ---
    for uid in sorted(leaf_functions):
        elem = leaf_functions[uid]
        owners = func_owners.get(uid, [])
        if not owners:
            add(
                "ARC-001",
                layer=elem["layer"],
                element_id=uid,
                element_name=elem["name"],
                message=f"{elem['type']} '{elem['name']}' is not allocated to any {elem['layer']} component.",
            )
        elif len(owners) > 1:
            add(
                "ARC-002",
                layer=elem["layer"],
                element_id=uid,
                element_name=elem["name"],
                message=f"{elem['type']} '{elem['name']}' is allocated to {len(owners)} components.",
                related_ids=owners,
            )

    for uid in sorted(leaf_components):
        elem = leaf_components[uid]
        if elem["layer"] == "PA" and elem.get("nature") == "NODE":
            continue  # Checked by ARC-014
        has_behavior = bool(comp_funcs.get(uid))
        has_links = bool(comp_exchanges.get(uid)) or bool(deployed_on_node.get(uid))
        if not has_behavior and not has_links:
            add(
                "ARC-003",
                layer=elem["layer"],
                element_id=uid,
                element_name=elem["name"],
                message=f"Leaf {elem['type']} '{elem['name']}' has no allocated functions or exchanges.",
            )

    # --- Category B: Traceability ---
    for idx, layer in enumerate(LAYERS):
        next_layer = LAYERS[idx + 1] if idx + 1 < len(LAYERS) else None
        prev_layer = LAYERS[idx - 1] if idx > 0 else None
        for uid in sorted(leaf_funcs_by_layer[layer]):
            elem = leaf_functions[uid]
            if next_layer and leaf_funcs_by_layer[next_layer] and not func_realized_by.get(uid):
                add(
                    "ARC-004",
                    layer=layer,
                    element_id=uid,
                    element_name=elem["name"],
                    message=f"{layer} leaf '{elem['name']}' has no FunctionRealization from {next_layer}.",
                )
            if prev_layer and leaf_funcs_by_layer[prev_layer] and not func_realizes_up.get(uid):
                add(
                    "ARC-005",
                    layer=layer,
                    element_id=uid,
                    element_name=elem["name"],
                    message=f"{layer} leaf '{elem['name']}' does not realize any {prev_layer} function.",
                )

    records_checked = False
    if records is not None:
        records_checked = True
        rejected = {
            r["id"]
            for key, group in records.items()
            if key != "schema_version" and isinstance(group, list)
            for r in group
            if isinstance(r, dict) and r.get("status") == "rejected"
        }
        active_links = [
            link
            for link in records.get("links", [])
            if link.get("id") not in rejected
            and link.get("relation") in architecture.ANCHORS
            and link.get("model_id") in elements
        ]
        used_needs: set[str] = set()
        for req in records.get("requirements", []):
            rid = req["id"]
            if rid in rejected:
                continue
            used_needs.update(req.get("need_ids", []))
            anchors = [link for link in active_links if link.get("record_id") == rid]
            trace_paths = list(architecture.paths(elements, relations, anchors))
            if not any(not p["missing"] for p in trace_paths):
                add(
                    "ARC-006",
                    layer="EVIDENCE",
                    element_id=None,
                    element_name=rid,
                    record_id=rid,
                    message=f"Requirement '{rid}' does not have a complete OA->SA->LA->PA trace path.",
                )
            criteria = [c for c in req.get("acceptance_criteria", []) if isinstance(c, str) and c.strip()]
            if not criteria:
                add(
                    "ARC-007",
                    layer="EVIDENCE",
                    element_id=None,
                    element_name=rid,
                    record_id=rid,
                    message=f"Active requirement '{rid}' has no acceptance criteria.",
                )
        for need in records.get("needs", []):
            if need["id"] in rejected:
                continue
            if need["id"] not in used_needs:
                add(
                    "ARC-008",
                    layer="EVIDENCE",
                    element_id=None,
                    element_name=need["id"],
                    record_id=need["id"],
                    message=f"Active stakeholder need '{need['id']}' is not referenced by any active requirement.",
                )

    # --- Category C: Interfaces ---
    for rel in sorted(relations, key=lambda r: r["id"]):
        if rel["type"] == "FunctionalExchange" and rel["layer"] in ("LA", "PA"):
            if not conveyed_by_exchange.get(rel["id"]):
                add(
                    "ARC-009",
                    layer=rel["layer"],
                    element_id=rel["id"],
                    element_name=rel["name"] or "(unnamed exchange)",
                    message=f"{rel['layer']} FunctionalExchange '{rel['name']}' carries no ExchangeItem.",
                    related_ids=[rel["source"], rel["target"]],
                )

    for uid in sorted(raw_nodes):
        if node_types[uid] == "ExchangeItem" and uid not in used_exchange_items:
            add(
                "ARC-010",
                layer="DATA",
                element_id=uid,
                element_name=raw_nodes[uid]["name"],
                message=f"ExchangeItem '{raw_nodes[uid]['name']}' is not conveyed by any FunctionalExchange.",
            )

    # Parent map for ports
    raw_parents: dict[str, str] = {}
    for edge in raw_edges:
        if edge["relation"] == "contains":
            raw_parents[edge["target"]] = edge["source"]

    for uid in sorted(raw_nodes):
        if node_types[uid] in ("FunctionInputPort", "FunctionOutputPort") and uid not in connected_ports:
            owner_fn = raw_parents.get(uid)
            owner_elem = elements.get(owner_fn or "")
            layer = owner_elem["layer"] if owner_elem else "UNKNOWN"
            add(
                "ARC-011",
                layer=layer,
                element_id=owner_fn if owner_elem else uid,
                element_name=raw_nodes[uid]["name"] or node_types[uid],
                message=f"Unconnected {node_types[uid]} '{raw_nodes[uid]['name']}' on '{owner_elem['name'] if owner_elem else owner_fn}'.",
                related_ids=[uid],
            )

    for layer in LAYERS:
        for cycle in _tarjan_cycles(leaf_funcs_by_layer[layer], func_flow_adj[layer]):
            names = [elements[u]["name"] for u in cycle]
            add(
                "ARC-012",
                layer=layer,
                element_id=cycle[0],
                element_name=" -> ".join(names),
                message=f"Cyclic functional exchange loop in {layer}: {' -> '.join(names)} -> {names[0]}.",
                related_ids=cycle,
            )

    # --- Category D: Deployment ---
    pa_nodes = [uid for uid, e in leaf_components.items() if e["layer"] == "PA" and e.get("nature") == "NODE"]
    pa_behaviors = [
        uid
        for uid, e in leaf_components.items()
        if e["layer"] == "PA" and e.get("nature") == "BEHAVIOR" and not e.get("is_actor")
    ]
    if pa_nodes:
        for uid in sorted(pa_behaviors):
            elem = leaf_components[uid]
            if not deployed_on_node.get(uid):
                add(
                    "ARC-013",
                    layer="PA",
                    element_id=uid,
                    element_name=elem["name"],
                    message=f"PA BEHAVIOR component '{elem['name']}' is not deployed onto any PA NODE.",
                )
    for uid in sorted(pa_nodes):
        elem = leaf_components[uid]
        if not node_deployments.get(uid) and not node_links.get(uid):
            add(
                "ARC-014",
                layer="PA",
                element_id=uid,
                element_name=elem["name"],
                message=f"PA NODE '{elem['name']}' has no deployed behavior components and no PhysicalLinks.",
            )

    # --- Category E: Hygiene ---
    sibling_groups: dict[tuple[str | None, str, str], list[str]] = defaultdict(list)
    for uid in sorted(elements):
        elem = elements[uid]
        clean_name = (elem.get("name") or "").strip()
        if not clean_name:
            add(
                "ARC-015",
                layer=elem["layer"],
                element_id=uid,
                element_name="(unnamed)",
                message=f"{elem['type']} ({uid[:8]}) has an empty name.",
            )
        else:
            sibling_groups[(elem.get("parent"), elem["type"], clean_name.casefold())].append(uid)

    for (_, etype, _), uids in sorted(sibling_groups.items()):
        if len(uids) > 1:
            first = elements[uids[0]]
            add(
                "ARC-015",
                layer=first["layer"],
                element_id=uids[0],
                element_name=first["name"],
                message=f"Duplicate sibling {etype} name '{first['name']}' shared by {len(uids)} elements.",
                related_ids=uids,
            )

    for uid in sorted(leaf_functions):
        deg = len(func_exchanges_incident.get(uid, []))
        if deg >= hotspot_threshold:
            elem = leaf_functions[uid]
            add(
                "ARC-016",
                layer=elem["layer"],
                element_id=uid,
                element_name=elem["name"],
                message=f"{elem['type']} '{elem['name']}' has {deg} incident functional exchanges (threshold {hotspot_threshold}).",
            )
    for uid in sorted(leaf_components):
        deg = len(comp_exchanges.get(uid, [])) + len(node_links.get(uid, []))
        if deg >= hotspot_threshold:
            elem = leaf_components[uid]
            add(
                "ARC-016",
                layer=elem["layer"],
                element_id=uid,
                element_name=elem["name"],
                message=f"{elem['type']} '{elem['name']}' has {deg} incident exchanges/links (threshold {hotspot_threshold}).",
            )

    # Stable deterministic sort: severity -> rule -> layer -> name -> id
    sev_order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(
        key=lambda f: (
            sev_order[f["severity"]],
            f["rule"],
            f["layer"],
            f["element_name"],
            f.get("element_id") or "",
        )
    )

    # Scoring (transparent, capped per rule)
    by_severity: dict[str, int] = {s: 0 for s in SEVERITIES}
    by_rule: dict[str, int] = defaultdict(int)
    by_layer: dict[str, int] = defaultdict(int)
    by_category_counts: dict[str, dict[str, int]] = {
        cat: {"error": 0, "warning": 0, "info": 0} for cat in CATEGORIES
    }

    for f in findings:
        by_severity[f["severity"]] += 1
        by_rule[f["rule"]] += 1
        by_layer[f["layer"]] += 1
        by_category_counts[f["category"]][f["severity"]] += 1

    rule_deductions: dict[str, int] = {}
    category_deductions: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    for code, count in sorted(by_rule.items()):
        spec = RULES[code]
        ded = min(SEVERITY_RULE_CAP[spec.severity], count * SEVERITY_DEDUCTION[spec.severity])
        rule_deductions[code] = ded
        category_deductions[spec.category] += ded

    total_deduction = sum(rule_deductions.values())
    score = max(0, min(100, 100 - total_deduction))
    category_scores: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        c_score = max(0, min(100, 100 - category_deductions[cat]))
        category_scores[cat] = {
            "score": c_score,
            "grade": _grade(c_score),
            "counts": by_category_counts[cat],
            "deduction": category_deductions[cat],
        }

    return {
        "schema_version": 1,
        "model_digest": context["base_digest"],
        "records_checked": records_checked,
        "score": score,
        "grade": _grade(score),
        "total_deduction": total_deduction,
        "counts": {
            "total": len(findings),
            **by_severity,
            "projection_issues": len(projection_issues),
        },
        "by_layer": dict(sorted(by_layer.items())),
        "by_rule": dict(sorted(by_rule.items())),
        "categories": category_scores,
        "metrics": {
            "leaf_functions": len(leaf_functions),
            "leaf_components": len(leaf_components),
            "relations": len(relations),
            "pa_nodes": len(pa_nodes),
            "pa_behaviors": len(pa_behaviors),
            "hotspot_threshold": hotspot_threshold,
        },
        "disabled_rules": sorted(disabled),
        "projection_issues": projection_issues,
        "findings": findings,
        "rule_catalog": {
            code: {
                "severity": spec.severity,
                "category": spec.category,
                "title": spec.title,
                "remediation": spec.remediation,
            }
            for code, spec in RULES.items()
        },
        "native_capella_validation": "separate — seh lint does not replace native Capella Sirius validation",
    }


def lint_project(
    root: Path,
    *,
    workcopy: str | None = None,
    records_path: Path | None = None,
    disabled_rules: set[str] | None = None,
    hotspot_threshold: int = 8,
    fail_on: str = "error",
    min_score: int | None = None,
) -> dict[str, Any]:
    """Load a project/workcopy (and optional records) and evaluate quality lint rules."""
    if fail_on not in ("none", "error", "warning"):
        raise InspectionError("fail_on must be one of: none, error, warning")
    if min_score is not None and not (0 <= min_score <= 100):
        raise InspectionError("min_score must be between 0 and 100")

    from .backends import backend_for_project, get_backend, load_boundary_bindings
    from .backends.sysmlv2.linter_rules import (
        SYSML_RULES,
        collect_federated_findings,
        collect_sysmlv2_findings,
        lint_sysmlv2,
    )
    from .backends.sysmlv2.resolver import ResolvedModel
    from .inspection import inside
    from .ir import DEFAULT_MODEL_ID, compose

    cfg, backend = backend_for_project(root, require_reference=workcopy is None)
    context = backend.model_context(root, workcopy=workcopy)

    if cfg.backend == "sysmlv2":
        resolved = context.get("sysml_model")
        if not isinstance(resolved, ResolvedModel):
            raise InspectionError("SysML v2 lint requires a parsed SysML v2 context")
        graph = backend.project(context, model_id=DEFAULT_MODEL_ID)
        report = lint_sysmlv2(resolved, graph, disabled_rules=disabled_rules)
    else:
        records = guided.read_records(root, records_path, workcopy) if records_path else None
        report = lint_architecture(
            context,
            records=records,
            disabled_rules=disabled_rules,
            hotspot_threshold=hotspot_threshold,
        )
        report["backend"] = cfg.backend

    # If federated [[subsystems]] are mounted, also run FED-001..FED-004 + subsystem SYS-* rules!
    if cfg.subsystems:
        root_graph = backend.project(context, model_id=DEFAULT_MODEL_ID)
        sub_graphs = []
        sub_findings: list[dict[str, Any]] = []
        all_bindings = []
        for sub in cfg.subsystems:
            sub_backend = get_backend(sub.backend)
            sub_entry = inside(root, sub.entrypoint)
            sub_ctx = sub_backend.model_context(sub_entry.parent, workcopy=None)
            sub_graph = sub_backend.project(sub_ctx, model_id=sub.model_id)
            sub_graphs.append(sub_graph)
            all_bindings.extend(load_boundary_bindings(root, sub))
            if sub.backend == "sysmlv2" and isinstance(sub_ctx.get("sysml_model"), ResolvedModel):
                sub_findings.extend(
                    collect_sysmlv2_findings(sub_ctx["sysml_model"], sub_graph, disabled_rules=disabled_rules)
                )
        fed_graph = compose(root_graph, sub_graphs, all_bindings)
        fed_findings = collect_federated_findings(fed_graph, disabled_rules=disabled_rules)
        extra = [*sub_findings, *fed_findings]
        report["backend"] = "federated"
        report["federated_subsystems"] = fed_graph.subsystems
        if extra:
            report["findings"] = [*report["findings"], *extra]
            for f in extra:
                report["counts"]["total"] += 1
                report["counts"][f["severity"]] += 1
                report["by_rule"][f["rule"]] = report["by_rule"].get(f["rule"], 0) + 1
                report["by_layer"][f["layer"]] = report["by_layer"].get(f["layer"], 0) + 1
                cat_info = report["categories"][f["category"]]
                cat_info["counts"][f["severity"]] += 1
                spec = SYSML_RULES[f["rule"]]
                ded = SEVERITY_DEDUCTION[spec.severity]
                cat_info["deduction"] = min(cat_info["deduction"] + ded, SEVERITY_RULE_CAP[spec.severity])
                cat_info["score"] = max(0, 100 - cat_info["deduction"])
                cat_info["grade"] = _grade(cat_info["score"])
            all_ded = sum(
                min(
                    cnt * SEVERITY_DEDUCTION[(RULES[code].severity if code in RULES else SYSML_RULES[code].severity)],
                    SEVERITY_RULE_CAP[(RULES[code].severity if code in RULES else SYSML_RULES[code].severity)],
                )
                for code, cnt in report["by_rule"].items()
            )
            report["score"] = max(0, 100 - all_ded)
            report["grade"] = _grade(report["score"])

    passed = True
    if fail_on == "error" and report["counts"]["error"] > 0:
        passed = False
    elif fail_on == "warning" and (report["counts"]["error"] + report["counts"]["warning"]) > 0:
        passed = False
    if min_score is not None and report["score"] < min_score:
        passed = False
    report["workcopy"] = workcopy or "reference"
    report["fail_on"] = fail_on
    report["min_score"] = min_score
    report["passed"] = passed
    return report


def format_text(report: dict[str, Any]) -> str:
    """Render a crisp CLI summary of lint findings and Health Scorecard."""
    lines = [
        f"SEH Architecture Quality Scorecard: {report['score']}/100 (Grade {report['grade']})",
        f"Target: {report.get('workcopy', 'reference')} · Model digest: {report['model_digest'][:16]}",
        (
            f"Findings: {report['counts']['total']} total "
            f"({report['counts']['error']} error, {report['counts']['warning']} warning, {report['counts']['info']} info)"
        ),
        "Categories: "
        + " | ".join(f"{cat} {info['score']}/100 ({info['grade']})" for cat, info in report["categories"].items()),
    ]
    if report["findings"]:
        lines.append("")
        for f in report["findings"]:
            uid_part = f" [{f['element_id'][:8]}]" if f.get("element_id") else ""
            lines.append(
                f"  [{f['severity'].upper():7s}] {f['rule']} ({f['layer']}) {f['element_name']}{uid_part}: {f['message']}"
            )
    else:
        lines.append("No Arcadia quality findings detected.")
    lines.append(f"Gate status: {'PASSED' if report.get('passed', True) else 'FAILED'}")
    return "\n".join(lines)


def format_markdown(report: dict[str, Any], *, title: str = "SEH Architecture Quality Scorecard") -> str:
    """Render a GitHub PR / Step Summary Markdown scorecard."""
    status = "PASS" if report.get("passed", True) else "FAIL"
    lines = [
        f"## {title} — **{report['score']}/100 (Grade {report['grade']})** [{status}]",
        "",
        f"- **Target:** `{report.get('workcopy', 'reference')}` (`{report['model_digest'][:16]}`)",
        (
            f"- **Findings:** `{report['counts']['error']}` error(s) · "
            f"`{report['counts']['warning']}` warning(s) · `{report['counts']['info']}` info"
        ),
        "",
        "| Category | Score | Grade | Errors | Warnings | Info |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for cat, info in report["categories"].items():
        c = info["counts"]
        lines.append(
            f"| {cat} | **{info['score']}/100** | {info['grade']} | {c['error']} | {c['warning']} | {c['info']} |"
        )
    if report["findings"]:
        lines.extend(["", "### Findings", "", "| Severity | Rule | Layer | Element | Message |", "| :--- | :--- | :---: | :--- | :--- |"])
        for f in report["findings"][:50]:
            elem = f"`{f['element_name']}`"
            lines.append(f"| `{f['severity']}` | `{f['rule']}` | {f['layer']} | {elem} | {f['message']} |")
        if len(report["findings"]) > 50:
            lines.append(f"\n*…and {len(report['findings']) - 50} additional finding(s).*")
    else:
        lines.extend(["", "No Arcadia quality findings detected."])
    lines.extend(["", "> *Note: `seh lint` is a deterministic static check and does not replace native Capella Sirius validation.*"])
    return "\n".join(lines) + "\n"


def format_sarif(report: dict[str, Any]) -> dict[str, Any]:
    """Export findings in SARIF 2.1.0 format for GitHub Code Scanning / IDE viewers."""
    level_map = {"error": "error", "warning": "warning", "info": "note"}
    sarif_rules = [
        {
            "id": code,
            "name": spec.title,
            "shortDescription": {"text": spec.title},
            "help": {"text": spec.remediation},
            "defaultConfiguration": {"level": level_map[spec.severity]},
            "properties": {"category": spec.category},
        }
        for code, spec in RULES.items()
    ]
    results = []
    for f in report["findings"]:
        results.append(
            {
                "ruleId": f["rule"],
                "level": level_map[f["severity"]],
                "message": {"text": f["message"]},
                "locations": [
                    {
                        "logicalLocations": [
                            {
                                "name": f["element_name"],
                                "fullyQualifiedName": f"{f['layer']}/{f['element_name']}",
                                "kind": f["category"].lower(),
                            }
                        ]
                    }
                ],
                "properties": {
                    "layer": f["layer"],
                    "element_id": f.get("element_id"),
                    "record_id": f.get("record_id"),
                    "remediation": f["remediation"],
                },
            }
        )
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "SEH Arcadia Linter",
                        "informationUri": "https://github.com/modelharness/seh",
                        "rules": sarif_rules,
                    }
                },
                "results": results,
                "properties": {
                    "score": report["score"],
                    "grade": report["grade"],
                    "model_digest": report["model_digest"],
                },
            }
        ],
    }
