"""Cross-boundary federated budget & HW/SW co-design roll-up engine (SYS-12).

Evaluates system-level hardware/software co-design margins (Capella PA nodes,
links, and real-time latency chains) using explicitly mapped quantitative
contributions owned by mounted SysML v2 subsystems:
- Replaces mapped parent estimates rather than double-counting.
- Converts documented compatible units (e.g. ``us`` -> ``ms``, ``MiB`` -> ``KiB``)
  and rejects incompatible dimensions explicitly.
- Distinguishes resident memory, active scratch, and mutually exclusive modes.
- Stops dependent calculations whenever a federated boundary contract is
  quarantined (e.g. ``FED-002`` incompatible PCM item).
- Reports missing values, conflicting owners, or unsupported aggregations as
  explicit ``indeterminate`` / ``unknown`` findings (never zero-substituting).
- Reconciles rolled-up graph margins with parametric v2 budgets when supplied.
"""
from __future__ import annotations

import copy
from importlib.metadata import version
import json
from pathlib import Path
from typing import Any

from . import codesign, evidence
from .backends import FederatedBundle, load_federated_bundle
from .inspection import InspectionError, inside
from .ir import compute_analysis_digest

MAPPING_SCHEMA_VERSION = 1

# Dimension -> {unit: factor_to_canonical_base}
_UNIT_TABLE: dict[str, dict[str, float]] = {
    "time": {"ns": 1e-6, "us": 1e-3, "ms": 1.0, "s": 1000.0},
    "memory": {"B": 1.0 / 1024.0, "KiB": 1.0, "MiB": 1024.0, "KB": 1000.0 / 1024.0, "MB": 1_000_000.0 / 1024.0},
    "compute": {"KMAC/s": 1e-3, "MMAC/s": 1.0, "GMAC/s": 1000.0},
    "power": {"uW": 1e-3, "mW": 1.0, "W": 1000.0},
    "bandwidth": {"bps": 1e-3, "kbps": 1.0, "Mbps": 1000.0},
}
_UNIT_DIMENSION: dict[str, str] = {
    unit: dim for dim, units in _UNIT_TABLE.items() for unit in units
}
_SUPPORTED_AGGREGATIONS: frozenset[str] = frozenset({"replace_sequential_sum", "replace_sum", "replace_max"})


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` between compatible engineering units, rejecting incompatible dimensions."""
    if from_unit == to_unit:
        return float(value)
    dim_from = _UNIT_DIMENSION.get(from_unit)
    dim_to = _UNIT_DIMENSION.get(to_unit)
    if dim_from is None or dim_to is None:
        raise ValueError(f"Unsupported engineering unit conversion: '{from_unit}' -> '{to_unit}'")
    if dim_from != dim_to:
        raise ValueError(
            f"Incompatible unit dimensions: '{from_unit}' ({dim_from}) cannot convert to '{to_unit}' ({dim_to})"
        )
    base_val = float(value) * _UNIT_TABLE[dim_from][from_unit]
    return base_val / _UNIT_TABLE[dim_to][to_unit]


def _round6(val: float) -> float:
    return round(float(val), 6)


def evaluate_federated_codesign(
    bundle: FederatedBundle,
    resource_study: dict[str, Any],
    mapping_spec: dict[str, Any],
    *,
    budget_spec: dict[str, Any] | None = None,
    evidence_digest: str | None = None,
    variants_digest: str | None = None,
    overrides: dict[str, Any] | None = None,
    fail_on: str = "error",
) -> dict[str, Any]:
    """Roll up mapped SysML v2 subsystem metrics into Capella PA co-design margins."""
    if mapping_spec.get("schema_version") != MAPPING_SCHEMA_VERSION:
        raise InspectionError(f"Budget mapping schema_version must be {MAPPING_SCHEMA_VERSION}")
    mappings = mapping_spec.get("mappings")
    if not isinstance(mappings, list) or not mappings:
        raise InspectionError("Budget mapping must declare a non-empty 'mappings' list")

    tool_versions = {"seh": version("seh")}
    analysis_digest = compute_analysis_digest(
        federation_digest=bundle.federation_digest,
        evidence_digest=evidence_digest,
        variants_digest=variants_digest,
        study_digest=evidence.digest(resource_study),
        mapping_digest=evidence.digest(mapping_spec),
        overrides_digest=evidence.digest(overrides) if overrides is not None else None,
        calculation_schema=MAPPING_SCHEMA_VERSION,
        tool_versions=tool_versions,
    )

    indeterminate_findings: list[dict[str, Any]] = []
    fed_graph = bundle.composed_graph

    # Gate 1: Incompatible or quarantined boundary contract MUST stop dependent calculations!
    if fed_graph.quarantined_bindings:
        for qb in fed_graph.quarantined_bindings:
            indeterminate_findings.append(
                {
                    "code": "FB-001",
                    "severity": "error",
                    "mapping_id": None,
                    "binding_id": qb["binding_id"],
                    "message": (
                        f"Cross-boundary calculation blocked by quarantined binding '{qb['binding_id']}' "
                        f"({qb['code']}): {qb['message']}"
                    ),
                }
            )
        return {
            "schema_version": MAPPING_SCHEMA_VERSION,
            "status": "blocked_by_boundary_contract",
            "passed": False,
            "indeterminate": True,
            "model_digest": bundle.model_digest,
            "federation_digest": bundle.federation_digest,
            "analysis_digest": analysis_digest,
            "input_digests": {
                "model_digest": bundle.model_digest,
                "federation_digest": bundle.federation_digest,
                "study_digest": evidence.digest(resource_study),
                "mapping_digest": evidence.digest(mapping_spec),
                "subsystems": bundle.subsystem_digests(),
            },
            "quarantined_bindings": fed_graph.quarantined_bindings,
            "indeterminate_findings": indeterminate_findings,
            "contributions": [],
            "codesign": None,
            "mode_capacity": {},
            "reconciliation": [],
        }

    # Gate 2: Resolve every mapping entry with full contribution provenance & strict error checks
    effective_study = copy.deepcopy(resource_study)
    fn_demands = effective_study.setdefault("function_demands", {})
    seen_owners: dict[tuple[str, str, str], str] = {}
    resolved_mappings: list[dict[str, Any]] = []
    indeterminate_targets: set[tuple[str, str]] = set()  # (system_element_id, metric)
    mode_demands: dict[str, dict[str, dict[str, float]]] = {}  # mode -> scope -> {metric: sum}

    for entry in mappings:
        mid = str(entry.get("id") or "")
        sys_eid = str(entry.get("system_element_id") or "")
        metric = str(entry.get("metric") or "")
        target_unit = str(entry.get("target_unit") or "")
        mode = str(entry.get("mode") or "default")
        scope = str(entry.get("scope") or "active")
        aggregation = str(entry.get("aggregation") or "")
        contribs = entry.get("contributions")

        owner_key = (sys_eid, metric, mode)
        if owner_key in seen_owners:
            indeterminate_findings.append(
                {
                    "code": "FB-004",
                    "severity": "error",
                    "mapping_id": mid,
                    "message": (
                        f"Conflicting metric owner for ({sys_eid}, {metric}, {mode}): "
                        f"already owned by '{seen_owners[owner_key]}'."
                    ),
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue
        seen_owners[owner_key] = mid

        if aggregation not in _SUPPORTED_AGGREGATIONS:
            indeterminate_findings.append(
                {
                    "code": "FB-005",
                    "severity": "error",
                    "mapping_id": mid,
                    "message": (
                        f"Unsupported aggregation '{aggregation}' on '{mid}'; "
                        f"supported: {', '.join(sorted(_SUPPORTED_AGGREGATIONS))}."
                    ),
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        if not isinstance(contribs, list) or not contribs:
            indeterminate_findings.append(
                {
                    "code": "FB-002",
                    "severity": "error",
                    "mapping_id": mid,
                    "message": f"Mapping '{mid}' declares no subsystem contributions.",
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        if sys_eid not in fn_demands:
            indeterminate_findings.append(
                {
                    "code": "FB-002",
                    "severity": "error",
                    "mapping_id": mid,
                    "message": f"Mapped system element '{sys_eid}' not found in resource study function_demands.",
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        prior_val = (
            fn_demands[sys_eid].get("wcet_ms")
            if metric == "wcet_ms"
            else (fn_demands[sys_eid].get("demand") or {}).get(metric)
        )

        contrib_rows: list[dict[str, Any]] = []
        mapping_ok = True
        converted_values: list[float] = []

        for c in contribs:
            sub_mid = str(c.get("model_id") or "")
            sub_eid = str(c.get("element_id") or "")
            field_name = str(c.get("field") or "")
            declared_unit = c.get("unit")
            c_scope = str(c.get("scope") or scope)

            sub_graph = bundle.subsystem_graphs.get(sub_mid)
            if sub_graph is None:
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "message": f"Mounted subsystem '{sub_mid}' not found for mapping '{mid}'.",
                    }
                )
                mapping_ok = False
                continue

            sub_elem = sub_graph.elements.get(sub_eid)
            if sub_elem is None:
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "message": f"Subsystem element '{sub_eid}' not found in '{sub_mid}' for mapping '{mid}'.",
                    }
                )
                mapping_ok = False
                continue

            attrs = sub_elem.get("attributes") or {}
            if field_name not in attrs or attrs[field_name] is None:
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "message": (
                            f"Missing numeric value for '{sub_eid}.{field_name}' in '{sub_mid}' "
                            "(unknown metric; zero substitution forbidden)."
                        ),
                    }
                )
                mapping_ok = False
                continue

            raw_val = attrs[field_name]
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "message": f"Non-numeric value {raw_val!r} on '{sub_eid}.{field_name}' in '{sub_mid}'.",
                    }
                )
                mapping_ok = False
                continue

            model_unit = (attrs.get("_units") or {}).get(field_name)
            src_unit = str(model_unit or declared_unit or target_unit)
            if model_unit and declared_unit and model_unit != declared_unit:
                # Allow compatible conversion between model_unit and target_unit, but flag mismatch if incompatible
                try:
                    convert_unit(1.0, str(model_unit), str(declared_unit))
                except ValueError as exc:
                    indeterminate_findings.append(
                        {
                            "code": "FB-003",
                            "severity": "error",
                            "mapping_id": mid,
                            "message": f"Unit mismatch on '{sub_eid}.{field_name}': {exc}",
                        }
                    )
                    mapping_ok = False
                    continue

            try:
                conv = convert_unit(float(raw_val), src_unit, target_unit)
            except ValueError as exc:
                indeterminate_findings.append(
                    {
                        "code": "FB-003",
                        "severity": "error",
                        "mapping_id": mid,
                        "message": f"Incompatible unit on '{sub_eid}.{field_name}': {exc}",
                    }
                )
                mapping_ok = False
                continue

            converted_values.append(conv)
            mode_demands.setdefault(mode, {}).setdefault(c_scope, {})
            mode_demands[mode][c_scope][metric] = _round6(mode_demands[mode][c_scope].get(metric, 0.0) + conv)
            contrib_rows.append(
                {
                    "model_id": sub_mid,
                    "element_id": sub_eid,
                    "element_name": sub_elem.get("name", sub_eid),
                    "field": field_name,
                    "scope": c_scope,
                    "raw_value": float(raw_val),
                    "unit": src_unit,
                    "converted_value": _round6(conv),
                    "target_unit": target_unit,
                    "source_digest": sub_graph.model_digest,
                }
            )

        if not mapping_ok or not converted_values:
            indeterminate_targets.add((sys_eid, metric))
            if sys_eid in fn_demands:
                if metric == "wcet_ms":
                    fn_demands[sys_eid].pop("wcet_ms", None)
                elif isinstance(fn_demands[sys_eid].get("demand"), dict):
                    fn_demands[sys_eid]["demand"].pop(metric, None)
            resolved_mappings.append(
                {
                    "id": mid,
                    "system_element_id": sys_eid,
                    "metric": metric,
                    "mode": mode,
                    "scope": scope,
                    "aggregation": aggregation,
                    "prior_estimate": prior_val,
                    "rolled_up_value": None,
                    "target_unit": target_unit,
                    "status": "indeterminate",
                    "contributions": contrib_rows,
                }
            )
            continue

        if aggregation in ("replace_sequential_sum", "replace_sum"):
            rolled = _round6(sum(converted_values))
        else:
            rolled = _round6(max(converted_values))

        # REPLACE the parent estimate (never double-count!)
        if metric == "wcet_ms":
            fn_demands[sys_eid]["wcet_ms"] = rolled
        else:
            fn_demands[sys_eid].setdefault("demand", {})[metric] = rolled

        resolved_mappings.append(
            {
                "id": mid,
                "system_element_id": sys_eid,
                "metric": metric,
                "mode": mode,
                "scope": scope,
                "aggregation": aggregation,
                "prior_estimate": prior_val,
                "rolled_up_value": rolled,
                "delta": _round6(rolled - float(prior_val)) if isinstance(prior_val, (int, float)) else None,
                "target_unit": target_unit,
                "status": "resolved",
                "contributions": contrib_rows,
            }
        )

    # Evaluate effective co-design graph on the replaced study!
    if fail_on not in ("none", "error", "warning"):
        raise InspectionError("fail_on must be one of: none, error, warning")
    cd_report = codesign.evaluate(bundle.root_context, effective_study)
    cd_passed = True
    if fail_on == "error" and cd_report["counts"]["error"]:
        cd_passed = False
    elif fail_on == "warning" and (cd_report["counts"]["error"] + cd_report["counts"]["warning"]):
        cd_passed = False
    cd_report["fail_on"] = fail_on
    cd_report["passed"] = cd_passed

    # Mark any chain referencing an indeterminate wcet_ms function as `unknown` (never zero-substituted!)
    indeterminate_wcet_fns = {eid for eid, m in indeterminate_targets if m == "wcet_ms"}
    for cname, cinfo in cd_report["chains"].items():
        chain_fns = set(effective_study.get("latency_chains", {}).get(cname, {}).get("functions", []))
        if chain_fns & indeterminate_wcet_fns:
            cinfo["status"] = "unknown"
            cinfo["total_ms"] = None
            cinfo["slack_ms"] = None
            cinfo["indeterminate_functions"] = sorted(chain_fns & indeterminate_wcet_fns)

    # Mark any node hosting an indeterminate resource metric as indeterminate!
    indeterminate_res_fns = {eid for eid, m in indeterminate_targets if m != "wcet_ms"}
    if indeterminate_res_fns:
        for ninfo in cd_report["nodes"].values():
            if set(ninfo.get("functions", [])) & indeterminate_res_fns:
                ninfo["status"] = "unknown"

    # Reconcile chain latencies with parametric v2 budget study if provided
    reconciliation: list[dict[str, Any]] = []
    if budget_spec is not None and budget_spec.get("schema_version") == 2:
        mode_chain_map = {
            "Everyday": "EVERYDAY-BYPASS-FRAME",
            "MVDR": "MVDR-SPEECH-FRAME",
            "DNN": "DNN-SPEECH-FRAME",
        }
        parametric_latencies: dict[str, float] = {}
        for prod in budget_spec.get("products", {}).values():
            for mname, mvals in (prod.get("modes") or {}).items():
                if "latency_ms" in mvals and mname not in parametric_latencies:
                    parametric_latencies[mname] = float(mvals["latency_ms"])
        for mname, cname in mode_chain_map.items():
            if cname in cd_report["chains"] and mname in parametric_latencies:
                graph_ms = cd_report["chains"][cname]["total_ms"]
                param_ms = parametric_latencies[mname]
                if graph_ms is None:
                    rec_status = "unknown"
                    diff_ms = None
                else:
                    diff_ms = _round6(float(graph_ms) - param_ms)
                    rec_status = "reconciled" if abs(diff_ms) < 1e-6 else "disagreement"
                reconciliation.append(
                    {
                        "mode": mname,
                        "chain": cname,
                        "parametric_ms": param_ms,
                        "federated_graph_ms": graph_ms,
                        "delta_ms": diff_ms,
                        "status": rec_status,
                    }
                )

    is_indeterminate = bool(indeterminate_findings)
    passed = (not is_indeterminate) and bool(cd_report["passed"])
    status = "indeterminate" if is_indeterminate else ("passed" if passed else "failed")

    return {
        "schema_version": MAPPING_SCHEMA_VERSION,
        "status": status,
        "passed": passed,
        "indeterminate": is_indeterminate,
        "model_digest": bundle.model_digest,
        "federation_digest": bundle.federation_digest,
        "analysis_digest": analysis_digest,
        "input_digests": {
            "model_digest": bundle.model_digest,
            "federation_digest": bundle.federation_digest,
            "study_digest": evidence.digest(resource_study),
            "mapping_digest": evidence.digest(mapping_spec),
            "budget_digest": evidence.digest(budget_spec) if budget_spec is not None else None,
            "subsystems": bundle.subsystem_digests(),
        },
        "quarantined_bindings": [],
        "indeterminate_findings": indeterminate_findings,
        "contributions": resolved_mappings,
        "mode_capacity": mode_demands,
        "codesign": cd_report,
        "reconciliation": reconciliation,
    }


def evaluate_federated_project(
    root: Path,
    study_path: Path,
    mapping_path: Path,
    *,
    workcopy: str | None = None,
    records_path: Path | None = None,
    budget_path: Path | None = None,
    variants_path: Path | None = None,
    fail_on: str = "error",
) -> dict[str, Any]:
    """Load a federated project and run cross-boundary co-design evaluation."""
    from . import guided

    root = root.resolve()
    records = guided.read_records(root, records_path, workcopy) if records_path else None
    bundle = load_federated_bundle(root, workcopy=workcopy, records=records)
    study_spec = json.loads(inside(root, str(study_path)).read_text(encoding="utf-8-sig"))
    mapping_spec = json.loads(inside(root, str(mapping_path)).read_text(encoding="utf-8-sig"))
    budget_spec = json.loads(inside(root, str(budget_path)).read_text(encoding="utf-8-sig")) if budget_path else None
    variants_spec = json.loads(inside(root, str(variants_path)).read_text(encoding="utf-8-sig")) if variants_path else None
    return evaluate_federated_codesign(
        bundle,
        study_spec,
        mapping_spec,
        budget_spec=budget_spec,
        evidence_digest=evidence.digest(records) if records is not None else None,
        variants_digest=evidence.digest(variants_spec) if variants_spec is not None else None,
        fail_on=fail_on,
    )


def format_text(report: dict[str, Any]) -> str:
    """Format a federated co-design report for terminal output."""
    lines = [
        f"Federated HW/SW Co-Design — status={report['status']} passed={report['passed']}",
        f"  model_digest:      {report['model_digest']}",
        f"  federation_digest: {report['federation_digest']}",
        f"  analysis_digest:   {report['analysis_digest']}",
    ]
    if report.get("quarantined_bindings"):
        lines.append("  Quarantined bindings (calculations stopped):")
        for qb in report["quarantined_bindings"]:
            lines.append(f"    - [{qb['code']}] {qb['binding_id']}: {qb['message']}")
    if report.get("indeterminate_findings"):
        lines.append("  Indeterminate findings:")
        for f in report["indeterminate_findings"]:
            lines.append(f"    - [{f['code']}] {f['message']}")
    cd = report.get("codesign")
    if isinstance(cd, dict):
        lines.append("  Latency chains:")
        for cname, cdata in cd.get("chains", {}).items():
            lines.append(
                f"    - {cname}: total={cdata.get('total_ms')} ms / deadline={cdata.get('deadline_ms')} ms "
                f"(slack={cdata.get('slack_ms')} ms, status={cdata.get('status')})"
            )
    return "\n".join(lines)


def format_markdown(report: dict[str, Any]) -> str:
    """Format a federated co-design report as Markdown tables."""
    lines = [
        f"# Federated HW/SW Co-Design ({report['status']})",
        "",
        f"- **Model digest**: `{report['model_digest']}`",
        f"- **Federation digest**: `{report['federation_digest']}`",
        f"- **Analysis digest**: `{report['analysis_digest']}`",
        "",
    ]
    cd = report.get("codesign")
    if isinstance(cd, dict) and cd.get("chains"):
        lines.extend([
            "## End-to-End Latency Chains",
            "",
            "| Chain | Total (ms) | Deadline (ms) | Margin (ms) | Status |",
            "|---|---:|---:|---:|---|",
        ])
        for cname, cdata in cd["chains"].items():
            lines.append(
                f"| `{cname}` | {cdata.get('total_ms')} | {cdata.get('deadline_ms')} | "
                f"{cdata.get('slack_ms')} | {cdata.get('status')} |"
            )
        lines.append("")
    if report.get("contributions"):
        lines.extend([
            "## Cross-Boundary Contributions",
            "",
            "| Mapping | System Function | Metric | Mode | Scope | Value | Unit | Status |",
            "|---|---|---|---|---|---:|---|---|",
        ])
        for m in report["contributions"]:
            lines.append(
                f"| `{m['id']}` | `{m['system_element_id']}` | {m['metric']} | {m['mode']} | "
                f"{m['scope']} | {m.get('rolled_up_value')} | {m['target_unit']} | {m['status']} |"
            )
        lines.append("")
    return "\n".join(lines)

