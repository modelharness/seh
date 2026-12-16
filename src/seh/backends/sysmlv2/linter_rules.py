"""Deterministic quality linter for SysML v2 models and Federated architectures.

Produces the exact same 0-100 Health Scorecard structure as ``seh.linter`` so
CLI, SARIF, Markdown PR summaries, CI gates, and Architecture Explorer work
identically across Arcadia/Capella, standalone SysML v2, and federated
Arcadia-system + SysML-v2-subsystem models.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ...ir import ArchitectureGraph
from .resolver import ResolvedModel

SEVERITIES: tuple[str, ...] = ("error", "warning", "info")
CATEGORIES: tuple[str, ...] = ("Allocation", "Traceability", "Interfaces", "Deployment", "Hygiene")
SEVERITY_DEDUCTION: dict[str, int] = {"error": 10, "warning": 3, "info": 1}
SEVERITY_RULE_CAP: dict[str, int] = {"error": 50, "warning": 25, "info": 10}


@dataclass(frozen=True)
class SysMLRuleSpec:
    code: str
    severity: str
    category: str
    title: str
    remediation: str


SYSML_RULES: dict[str, SysMLRuleSpec] = {
    spec.code: spec
    for spec in (
        SysMLRuleSpec(
            "SYS-001",
            "error",
            "Hygiene",
            "SysML v2 syntax error",
            "Fix the textual SysML v2 syntax error at the reported file and line.",
        ),
        SysMLRuleSpec(
            "SYS-002",
            "error",
            "Traceability",
            "Unresolved SysML v2 reference",
            "Import the referenced package or define the missing type, port, action, or requirement.",
        ),
        SysMLRuleSpec(
            "SYS-003",
            "error",
            "Allocation",
            "Unallocated leaf action usage",
            "Allocate the action via `allocate <action> to <part>;` or nest it with `perform action`.",
        ),
        SysMLRuleSpec(
            "SYS-004",
            "warning",
            "Interfaces",
            "Untyped SysML v2 port or flow",
            "Specify a PortDefinition/ItemDefinition type on ports and `of <ItemType>` on flows.",
        ),
        SysMLRuleSpec(
            "SYS-005",
            "warning",
            "Traceability",
            "Unsatisfied SysML v2 requirement",
            "Bind at least one implementing part or action via `satisfy <req> by <target>;`.",
        ),
        SysMLRuleSpec(
            "SYS-006",
            "error",
            "Hygiene",
            "Broken state transition endpoint",
            "Ensure both `first <source>` and `then <target>` states exist in the state machine.",
        ),
        SysMLRuleSpec(
            "SYS-007",
            "warning",
            "Deployment",
            "Hardware node missing capacity attributes",
            "Declare numeric capacity attributes (e.g. `compute_mmac_s`, `ram_kib`, or `power_mw`) on #hardware nodes.",
        ),
        SysMLRuleSpec(
            "SYS-008",
            "error",
            "Hygiene",
            "Duplicate qualified SysML v2 symbol",
            "Rename the duplicate declaration so every qualified name in a package is unique.",
        ),
        SysMLRuleSpec(
            "SYS-009",
            "error",
            "Hygiene",
            "KerML/SysML v2 specialization cycle",
            "Break the circular `:>` specialization or typing inheritance cycle so the type hierarchy is a DAG.",
        ),
        SysMLRuleSpec(
            "SYS-010",
            "error",
            "Traceability",
            "Asserted KerML/SysML v2 constraint violated",
            "Adjust subsystem parameters or architecture so the asserted constraint evaluates to true.",
        ),
        SysMLRuleSpec(
            "SYS-011",
            "error",
            "Hygiene",
            "KerML/SysML v2 expression evaluation error",
            "Fix the expression syntax, unresolved identifier, cycle, or incompatible SI/ISQ unit dimensions.",
        ),
        SysMLRuleSpec(
            "FED-001",
            "error",
            "Traceability",
            "Broken federated boundary endpoint",
            "Update config/model.toml or the boundary contract so both system and subsystem IDs exist.",
        ),
        SysMLRuleSpec(
            "FED-002",
            "error",
            "Interfaces",
            "Federated boundary ICD item-type mismatch",
            "Align the SysML v2 boundary port item type with the parent Arcadia/Capella ExchangeItem.",
        ),
        SysMLRuleSpec(
            "FED-003",
            "error",
            "Hygiene",
            "Cross-model element ID collision",
            "Use unique package namespaces or distinct @seh::id values across federated models.",
        ),
        SysMLRuleSpec(
            "FED-004",
            "warning",
            "Traceability",
            "Mounted subsystem lacks component refinement binding",
            "Declare `refines_component_id` and `root_element_id` in [[subsystems]] or the boundary contract.",
        ),
        SysMLRuleSpec(
            "FED-005",
            "error",
            "Traceability",
            "Invalid or swapped federated model ownership",
            "Ensure system_model_id matches the root model and subsystem_model_id matches a mounted subsystem.",
        ),
        SysMLRuleSpec(
            "FED-006",
            "error",
            "Interfaces",
            "Reversed or incompatible boundary flow direction",
            "Align the SysML v2 port direction (in/out) with the bound Capella interface endpoint.",
        ),
        SysMLRuleSpec(
            "FED-007",
            "error",
            "Interfaces",
            "Boundary engineering unit mismatch",
            "Declare matching units on the bound subsystem element or update expected_unit.",
        ),
        SysMLRuleSpec(
            "FED-008",
            "error",
            "Traceability",
            "Missing referenced evidence requirement or supporting trace",
            "Reference an active SEH evidence requirement with an explicit model trace link before flowdown.",
        ),
    )
}


def _grade(score: int) -> str:
    if score >= 95:
        return "A"
    if score >= 85:
        return "B"
    if score >= 75:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _score_findings(
    findings: list[dict[str, Any]],
    *,
    model_digest: str,
    backend: str,
    disabled_rules: set[str] | None = None,
    projection_issues: list[str] | None = None,
) -> dict[str, Any]:
    disabled = {r.upper() for r in (disabled_rules or set())}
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
        spec = SYSML_RULES[code]
        ded = min(count * SEVERITY_DEDUCTION[spec.severity], SEVERITY_RULE_CAP[spec.severity])
        rule_deductions[code] = ded
        category_deductions[spec.category] += ded

    overall_score = max(0, 100 - sum(rule_deductions.values()))
    categories_summary: dict[str, Any] = {}
    for cat in CATEGORIES:
        c_score = max(0, 100 - category_deductions[cat])
        categories_summary[cat] = {
            "score": c_score,
            "grade": _grade(c_score),
            "deduction": category_deductions[cat],
            "counts": by_category_counts[cat],
        }

    return {
        "schema_version": 1,
        "backend": backend,
        "model_digest": model_digest,
        "score": overall_score,
        "grade": _grade(overall_score),
        "counts": {
            "total": len(findings),
            "error": by_severity["error"],
            "warning": by_severity["warning"],
            "info": by_severity["info"],
            "projection_issues": len(projection_issues or []),
        },
        "by_rule": dict(sorted(by_rule.items())),
        "by_layer": dict(sorted(by_layer.items())),
        "categories": categories_summary,
        "disabled_rules": sorted(disabled),
        "projection_issues": list(projection_issues or []),
        "findings": findings,
        "rules_catalog": {
            code: {
                "severity": spec.severity,
                "category": spec.category,
                "title": spec.title,
                "remediation": spec.remediation,
            }
            for code, spec in sorted(SYSML_RULES.items())
        },
    }


def collect_sysmlv2_findings(
    resolved: ResolvedModel,
    graph: ArchitectureGraph,
    *,
    disabled_rules: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Run SYS-001..SYS-008 rules against a resolved SysML v2 model and its IR."""
    disabled = {r.upper() for r in (disabled_rules or set())}
    findings: list[dict[str, Any]] = []

    def add(code: str, *, layer: str, element_id: str | None, element_name: str, message: str) -> None:
        if code in disabled:
            return
        spec = SYSML_RULES[code]
        findings.append(
            {
                "rule": code,
                "severity": spec.severity,
                "category": spec.category,
                "title": spec.title,
                "layer": layer,
                "element_id": element_id,
                "element_name": element_name,
                "message": message,
                "remediation": spec.remediation,
            }
        )

    # SYS-001: Syntax diagnostics
    for syn in resolved.syntax_diagnostics:
        add(
            "SYS-001",
            layer="SYSML",
            element_id=f"{syn.file}:{syn.line}:{syn.col}",
            element_name=syn.file,
            message=f"{syn.file}:{syn.line}:{syn.col}: {syn.message}",
        )

    # SYS-002 / SYS-006 / SYS-008: Semantic diagnostics emitted by resolver
    for sem in resolved.semantic_diagnostics:
        code = sem.code if sem.code in SYSML_RULES else "SYS-002"
        add(
            code,
            layer="SYSML",
            element_id=sem.element_id,
            element_name=sem.element_id,
            message=f"{sem.file}:{sem.line}:{sem.col}: {sem.message}",
        )

    # SYS-003: Unallocated leaf action usages
    parent_actions = {
        elem.get("parent")
        for elem in graph.elements.values()
        if elem.get("category") == "function" and elem.get("parent")
    }
    allocated_actions = {
        rel["target"]
        for rel in graph.relations
        if rel["type"] == "ComponentFunctionalAllocation"
    }
    for uid, elem in sorted(graph.elements.items()):
        attrs = elem.get("attributes") or {}
        if elem["category"] == "function" and not attrs.get("is_definition"):
            if uid in parent_actions:
                continue
            # Also treat an action nested directly inside a part as owned by that part.
            parent_elem = graph.elements.get(elem.get("parent") or "")
            if parent_elem and parent_elem.get("category") == "component":
                continue
            if uid not in allocated_actions:
                add(
                    "SYS-003",
                    layer=elem.get("layer") or "SYSML",
                    element_id=uid,
                    element_name=elem["name"],
                    message=f"SysML v2 action usage '{elem['name']}' is not allocated to any part.",
                )

    # SYS-004: Untyped ports or flows
    for uid, elem in sorted(graph.elements.items()):
        attrs = elem.get("attributes") or {}
        if elem["type"] == "SysML:PortUsage" and not attrs.get("typed_by") and not attrs.get("item_type"):
            add(
                "SYS-004",
                layer=elem.get("layer") or "SYSML",
                element_id=uid,
                element_name=elem["name"],
                message=f"Port usage '{elem['name']}' has no PortDefinition or ItemDefinition type.",
            )
    for rel in graph.relations:
        attrs = rel.get("attributes") or {}
        if attrs.get("sysml_kind") == "flow" and not attrs.get("item_type"):
            add(
                "SYS-004",
                layer=rel.get("layer") or "SYSML",
                element_id=rel["id"],
                element_name=rel["name"] or rel["id"],
                message=f"SysML v2 flow '{rel['name']}' does not declare `of <ItemType>`.",
            )

    # SYS-005: Unsatisfied requirement usages
    satisfied_reqs = {rel["target"] for rel in graph.relations if rel["type"] == "SysMLSatisfy"}
    for uid, elem in sorted(graph.elements.items()):
        attrs = elem.get("attributes") or {}
        if elem["category"] == "requirement" and not attrs.get("is_definition") and uid not in satisfied_reqs:
            add(
                "SYS-005",
                layer=elem.get("layer") or "SYSML",
                element_id=uid,
                element_name=elem["name"],
                message=f"Requirement '{elem['name']}' has no `satisfy` relationship.",
            )

    # SYS-007: Hardware node missing numeric capacity attributes
    capacity_keys = {"compute_mmac_s", "ram_kib", "power_mw", "cpu_mhz", "flash_kib"}
    for uid, elem in sorted(graph.elements.items()):
        attrs = elem.get("attributes") or {}
        if elem.get("nature") == "NODE" and not attrs.get("is_definition"):
            if not (set(attrs.keys()) & capacity_keys):
                add(
                    "SYS-007",
                    layer=elem.get("layer") or "SYSML",
                    element_id=uid,
                    element_name=elem["name"],
                    message=f"Hardware node '{elem['name']}' declares no capacity attributes ({', '.join(sorted(capacity_keys))}).",
                )

    return findings


def collect_federated_findings(
    graph: ArchitectureGraph,
    *,
    disabled_rules: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Run FED-001..FED-008 cross-model boundary checks on a composed ArchitectureGraph."""
    disabled = {r.upper() for r in (disabled_rules or set())}
    findings: list[dict[str, Any]] = []

    def add(code: str, *, element_id: str | None, element_name: str, message: str) -> None:
        if code in disabled or code not in SYSML_RULES:
            return
        spec = SYSML_RULES[code]
        findings.append(
            {
                "rule": code,
                "severity": spec.severity,
                "category": spec.category,
                "title": spec.title,
                "layer": "FED",
                "element_id": element_id,
                "element_name": element_name,
                "message": message,
                "remediation": spec.remediation,
            }
        )

    quarantined_msgs: set[str] = set()
    for qb in graph.quarantined_bindings:
        code = str(qb.get("code", "FED-001"))
        msg = str(qb.get("message", ""))
        quarantined_msgs.add(f"[{code}] {msg}")
        add(
            code,
            element_id=str(qb.get("binding_id") or ""),
            element_name=f"{qb.get('binding_id')} ({qb.get('system_element_id')} <-> {qb.get('subsystem_element_id')})",
            message=msg,
        )

    for issue in graph.issues:
        if issue in quarantined_msgs:
            continue
        if "Boundary contract mismatch" in issue:
            add("FED-002", element_id=None, element_name="boundary-contract", message=issue)
        elif (
            "Element ID collision" in issue
            or "Viewpoint ID collision" in issue
            or "Duplicate federated model_id" in issue
            or "Duplicate relation ID" in issue
            or "Quarantined relation" in issue
        ):
            add("FED-003", element_id=None, element_name="federated-graph", message=issue)
        elif "Boundary binding" in issue:
            add("FED-001", element_id=None, element_name="boundary-binding", message=issue)

    refined_subsystems = {
        rel.get("model_id")
        for rel in graph.relations
        if rel.get("type") == "BoundaryRefinement"
    }
    for sub in graph.subsystems:
        mid = sub["model_id"]
        if mid not in refined_subsystems:
            add(
                "FED-004",
                element_id=mid,
                element_name=mid,
                message=f"Mounted subsystem '{mid}' has no BoundaryRefinement binding to the parent system model.",
            )

    return findings


def lint_sysmlv2(
    resolved: ResolvedModel,
    graph: ArchitectureGraph,
    *,
    disabled_rules: set[str] | None = None,
) -> dict[str, Any]:
    """Produce a full 0-100 Health Scorecard for a standalone SysML v2 model."""
    findings = collect_sysmlv2_findings(resolved, graph, disabled_rules=disabled_rules)
    return _score_findings(
        findings,
        model_digest=graph.model_digest,
        backend="sysmlv2",
        disabled_rules=disabled_rules,
        projection_issues=graph.issues,
    )
