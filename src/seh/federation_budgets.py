"""Cross-boundary federated budget & HW/SW co-design roll-up engine (SYS-12 / R1 / R2).

Evaluates system-level hardware/software co-design margins (Capella PA nodes,
links, and real-time latency chains) using explicitly mapped quantitative
contributions owned by mounted SysML v2 subsystems:
- Converts every numeric contribution into the **canonical metric unit** before
  storage (e.g. ``ms`` for ``wcet_ms``, study-declared unit for resources),
  guaranteeing pass/fail invariance under equivalent units (``s``/``ms``/``us``).
- Evaluates declared modes in isolated demand overlays and sorts inputs
  canonically so mapping list order never changes engineering outcomes.
- Enforces independent contributor & refined-node coverage (``FB-009``/``FB-010``)
  so dropping a subsystem step or timing mapping becomes ``indeterminate``
  rather than silently passing with an old estimate or partial sum.
- Stops dependent calculations whenever a boundary contract is quarantined
  (``FED-002`` -> ``FB-001``).
- Binds ``analysis_digest`` to every input including ``budget_digest``,
  ``policy``, and applied ``overrides``.
- Reconciles every ``(product, mode)`` pair in parametric v2 budgets against
  declared or dynamically matched latency chains (no hardcoded domain chains).
"""
from __future__ import annotations

import copy
from importlib.metadata import version
import json
import math
from pathlib import Path
from typing import Any

from . import codesign, evidence
from .backends import FederatedBundle, load_federated_bundle
from .backends.sysmlv2.kerml_units import (
    convert_unit as _kerml_convert_unit,
    is_time_unit as _kerml_is_time_unit,
    units_compatible as _kerml_units_compatible,
)
from .inspection import InspectionError, inside
from .ir import compute_analysis_digest

MAPPING_SCHEMA_VERSION = 1

_SUPPORTED_AGGREGATIONS: frozenset[str] = frozenset({"replace_sequential_sum", "replace_sum", "replace_max"})
_VALID_COVERAGE_MODES: frozenset[str] = frozenset({"strict", "partial"})
_VALID_RECONCILIATION_POLICIES: frozenset[str] = frozenset({"strict_equivalent", "advisory"})
_STATUS_SEVERITY: dict[str, int] = {"within": 0, "reserve": 1, "over": 2, "unknown": 3}


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` between compatible SI/ISQ engineering units, rejecting incompatible dimensions."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"Contribution value must be a finite number, got {value!r}")
    if from_unit == to_unit:
        return float(value)
    return _kerml_convert_unit(float(value), from_unit, to_unit)


def _round6(val: float) -> float:
    fval = float(val)
    if fval == 0.0 or abs(fval) >= 1e-3:
        return round(fval, 6)
    return fval


def _canonical_metric_unit(metric: str, resource_study: dict[str, Any]) -> str | None:
    """Return the canonical storage unit for a metric in ``resource_study``, or None if undeclared."""
    if metric == "wcet_ms":
        return "ms"
    res_meta = (resource_study.get("resources") or {}).get(metric)
    if isinstance(res_meta, dict) and isinstance(res_meta.get("unit"), str) and res_meta["unit"].strip():
        return str(res_meta["unit"]).strip()
    return None


def _derive_declared_modes(
    mapping_spec: dict[str, Any],
    resource_study: dict[str, Any],
    budget_spec: dict[str, Any] | None,
    variants_spec: dict[str, Any] | None,
) -> set[str]:
    """Derive the authoritative set of declared operating modes."""
    explicit = mapping_spec.get("declared_modes")
    if isinstance(explicit, list) and explicit:
        return {str(m).strip() for m in explicit if str(m).strip()}
    modes: set[str] = set()
    if isinstance(mapping_spec.get("mode_chains"), dict):
        modes.update(str(m).strip() for m in mapping_spec["mode_chains"] if str(m).strip())
    if isinstance(budget_spec, dict):
        for prod in (budget_spec.get("products") or {}).values():
            if isinstance(prod, dict):
                modes.update(str(m).strip() for m in (prod.get("modes") or {}) if str(m).strip())
    if isinstance(variants_spec, dict):
        modes.update(str(p).strip() for p in (variants_spec.get("providers") or {}) if str(p).strip())
        for prod in variants_spec.get("products") or []:
            if isinstance(prod, dict):
                modes.update(str(p).strip() for p in (prod.get("providers") or []) if str(p).strip())
        if variants_spec.get("products"):
            modes.add("Everyday")
    if not modes:
        for cid, cdef in (resource_study.get("latency_chains") or {}).items():
            if isinstance(cdef, dict) and cdef.get("mode"):
                modes.add(str(cdef["mode"]).strip())
            else:
                prefix = str(cid).split("-")[0].split("_")[0].strip()
                if prefix:
                    modes.add(prefix)
        modes.add("default")
    return modes


def _resolve_chain_for_mode(
    mode: str,
    mapping_spec: dict[str, Any],
    resource_study: dict[str, Any],
) -> str | None:
    """Resolve the latency chain ID associated with ``mode`` without hardcoding domain names."""
    mode_chains = mapping_spec.get("mode_chains")
    if isinstance(mode_chains, dict):
        if mode in mode_chains:
            return str(mode_chains[mode])
        for k, v in mode_chains.items():
            if str(k).casefold() == mode.casefold():
                return str(v)
    chains = resource_study.get("latency_chains") or {}
    for cid, cdef in sorted(chains.items()):
        if isinstance(cdef, dict) and str(cdef.get("mode") or "").casefold() == mode.casefold():
            return str(cid)
    mode_up = mode.upper()
    for cid in sorted(chains):
        cid_up = str(cid).upper()
        if cid_up == mode_up or cid_up.startswith(mode_up + "-") or cid_up.startswith(mode_up + "_"):
            return str(cid)
    return None


def _resolve_mode_for_chain(
    chain_id: str,
    chain_def: dict[str, Any],
    mapping_spec: dict[str, Any],
    declared_modes: set[str],
) -> str | None:
    """Resolve the declared mode name associated with a latency chain."""
    if chain_def.get("mode"):
        return str(chain_def["mode"]).strip()
    mode_chains = mapping_spec.get("mode_chains")
    if isinstance(mode_chains, dict):
        for m, cid in sorted(mode_chains.items()):
            if str(cid) == chain_id:
                return str(m)
    cid_up = chain_id.upper()
    for m in sorted(declared_modes):
        m_up = m.upper()
        if cid_up == m_up or cid_up.startswith(m_up + "-") or cid_up.startswith(m_up + "_"):
            return m
    return None


def _host_node_map(bundle: FederatedBundle) -> dict[str, set[str]]:
    """Map Capella PA node UUID -> set of hosted PA function UUIDs via deployments and allocations."""
    comp_to_nodes: dict[str, set[str]] = {}
    fn_to_comps: dict[str, set[str]] = {}
    for rel in bundle.root_graph.relations:
        rtype = rel.get("type")
        src = str(rel.get("source") or "")
        dst = str(rel.get("target") or "")
        if rtype == "PartDeploymentLink" and src and dst:
            comp_to_nodes.setdefault(src, set()).add(dst)
        elif rtype == "ComponentFunctionalAllocation" and src and dst:
            fn_to_comps.setdefault(dst, set()).add(src)
    node_to_fns: dict[str, set[str]] = {}
    for fn_id, comps in fn_to_comps.items():
        for comp in comps:
            for node_id in comp_to_nodes.get(comp, ()):
                node_to_fns.setdefault(node_id, set()).add(fn_id)
    return node_to_fns


def evaluate_federated_codesign(
    bundle: FederatedBundle,
    resource_study: dict[str, Any],
    mapping_spec: dict[str, Any],
    *,
    budget_spec: dict[str, Any] | None = None,
    variants_spec: dict[str, Any] | None = None,
    evidence_digest: str | None = None,
    variants_digest: str | None = None,
    overrides: dict[str, Any] | None = None,
    fail_on: str = "error",
    coverage_mode: str | None = None,
    reconciliation_policy: str | None = None,
) -> dict[str, Any]:
    """Roll up mapped SysML v2 subsystem metrics into Capella PA co-design margins."""
    if mapping_spec.get("schema_version") != MAPPING_SCHEMA_VERSION:
        raise InspectionError(f"Budget mapping schema_version must be {MAPPING_SCHEMA_VERSION}")
    mappings = mapping_spec.get("mappings")
    if not isinstance(mappings, list) or not mappings:
        raise InspectionError("Budget mapping must declare a non-empty 'mappings' list")
    if fail_on not in ("none", "error", "warning"):
        raise InspectionError("fail_on must be one of: none, error, warning")
    eff_coverage_mode = str(coverage_mode or mapping_spec.get("coverage_mode") or "strict").strip().lower()
    if eff_coverage_mode not in _VALID_COVERAGE_MODES:
        raise InspectionError(f"Unsupported coverage_mode '{eff_coverage_mode}'; expected 'strict' or 'partial'")
    eff_rec_policy = str(
        reconciliation_policy or mapping_spec.get("reconciliation_policy") or "strict_equivalent"
    ).strip().lower()
    if eff_rec_policy not in _VALID_RECONCILIATION_POLICIES:
        raise InspectionError(
            f"Unsupported reconciliation_policy '{eff_rec_policy}'; expected 'strict_equivalent' or 'advisory'"
        )
    rec_note = str(mapping_spec.get("reconciliation_note") or "")

    if variants_spec is not None and variants_digest is None:
        variants_digest = evidence.digest(variants_spec)

    budget_digest = evidence.digest(budget_spec) if budget_spec is not None else None
    policy = {
        "fail_on": fail_on,
        "coverage_mode": eff_coverage_mode,
        "reconciliation_policy": eff_rec_policy,
    }
    tool_versions = {"seh": version("seh")}

    # Validate & prepare explicit study overrides so override provenance always corresponds to applied inputs!
    applied_overrides: dict[str, dict[str, Any]] = {}
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise InspectionError("overrides must be a JSON object mapping '<model_id>:<element_id>.<field>' to override specs")
        for okey, ospec in sorted(overrides.items()):
            if not isinstance(ospec, dict) or "value" not in ospec:
                raise InspectionError(f"Invalid override spec for '{okey}': must be an object containing 'value'")
            applied_overrides[str(okey)] = dict(ospec)

    analysis_digest = compute_analysis_digest(
        federation_digest=bundle.federation_digest,
        evidence_digest=evidence_digest,
        variants_digest=variants_digest,
        study_digest=evidence.digest(resource_study),
        mapping_digest=evidence.digest(mapping_spec),
        budget_digest=budget_digest,
        overrides_digest=evidence.digest(applied_overrides) if applied_overrides else None,
        policy=policy,
        calculation_schema=MAPPING_SCHEMA_VERSION,
        tool_versions=tool_versions,
    )

    indeterminate_findings: list[dict[str, Any]] = []
    fed_graph = bundle.composed_graph

    input_digests_meta: dict[str, Any] = {
        "model_digest": bundle.model_digest,
        "federation_digest": bundle.federation_digest,
        "study_digest": evidence.digest(resource_study),
        "mapping_digest": evidence.digest(mapping_spec),
        "budget_digest": budget_digest,
        "evidence_digest": evidence_digest,
        "variants_digest": variants_digest,
        "overrides_digest": evidence.digest(applied_overrides) if applied_overrides else None,
        "policy": policy,
        "subsystems": bundle.subsystem_digests(),
    }

    # Gate 1: Quarantined boundary contracts MUST stop dependent calculations!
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
            "graph_feasible": False,
            "recommendation_eligible": False,
            "reconciliation_status": "not_applicable",
            "excluded_from_recommendation": [],
            "indeterminate": True,
            "partial_coverage": False,
            "model_digest": bundle.model_digest,
            "federation_digest": bundle.federation_digest,
            "analysis_digest": analysis_digest,
            "policy": policy,
            "input_digests": input_digests_meta,
            "quarantined_bindings": fed_graph.quarantined_bindings,
            "indeterminate_findings": indeterminate_findings,
            "contributions": [],
            "applied_overrides": [],
            "codesign": None,
            "mode_capacity": {},
            "mode_node_loads": {},
            "mode_node_margins": {},
            "reconciliation": [],
        }

    # Gate 2: Canonical ordering, declared mode enforcement, canonical unit conversion, and coverage checks!
    declared_modes = _derive_declared_modes(mapping_spec, resource_study, budget_spec, variants_spec)
    # Sort mappings canonically so list order NEVER affects results!
    ordered_mappings = sorted(
        mappings,
        key=lambda e: (
            str(e.get("id") or ""),
            str(e.get("system_element_id") or ""),
            str(e.get("metric") or ""),
            str(e.get("mode") or ""),
        ),
    )

    seen_owners: dict[tuple[str, str, str], str] = {}
    resolved_mappings: list[dict[str, Any]] = []
    # (sys_eid, metric, mode) -> canonical value (in canonical metric unit!)
    resolved_mode_values: dict[tuple[str, str, str], float] = {}
    # (sys_eid, metric) -> explicit resident canonical value (retained even when inactive in other modes)
    resolved_resident_values: dict[tuple[str, str], float] = {}
    # (sys_eid, metric) -> set of modes where mapping failed/indeterminate (or "*" for all modes)
    indeterminate_targets: set[tuple[str, str]] = set()
    mode_demands: dict[str, dict[str, dict[str, float]]] = {}
    mapped_contrib_triples: set[tuple[str, str, str]] = set()
    used_override_keys: set[str] = set()
    applied_override_records: list[dict[str, Any]] = []

    base_fn_demands = resource_study.get("function_demands") or {}

    for entry in ordered_mappings:
        mid = str(entry.get("id") or "")
        sys_eid = str(entry.get("system_element_id") or "")
        metric = str(entry.get("metric") or "")
        target_unit = str(entry.get("target_unit") or "").strip()
        mode = str(entry.get("mode") or "default").strip()
        scope = str(entry.get("scope") or "active").strip()
        aggregation = str(entry.get("aggregation") or "").strip()
        contribs = entry.get("contributions")

        # Validate metric and derive canonical storage unit
        canonical_unit = _canonical_metric_unit(metric, resource_study)
        if canonical_unit is None:
            indeterminate_findings.append(
                {
                    "code": "FB-006",
                    "severity": "error",
                    "mapping_id": mid,
                    "system_element_id": sys_eid,
                    "message": f"Undeclared metric '{metric}' in mapping '{mid}'.",
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        # Validate target_unit dimension matches canonical_unit dimension!
        if not target_unit:
            target_unit = canonical_unit
        else:
            if not _kerml_units_compatible(target_unit, canonical_unit):
                indeterminate_findings.append(
                    {
                        "code": "FB-003",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": (
                            f"Incompatible target_unit '{target_unit}' for metric '{metric}' "
                            f"(canonical unit '{canonical_unit}')."
                        ),
                    }
                )
                indeterminate_targets.add((sys_eid, metric))
                continue

        # Reject undeclared operating modes (e.g. stray mode='OFF'!)
        if mode not in declared_modes:
            indeterminate_findings.append(
                {
                    "code": "FB-008",
                    "severity": "error",
                    "mapping_id": mid,
                    "system_element_id": sys_eid,
                    "mode": mode,
                    "message": (
                        f"Undeclared operating mode '{mode}' in mapping '{mid}'; "
                        f"declared modes are {sorted(declared_modes)}."
                    ),
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        # Reject conflicting owners for the same (system_element_id, metric, mode)
        owner_key = (sys_eid, metric, mode)
        if owner_key in seen_owners:
            indeterminate_findings.append(
                {
                    "code": "FB-004",
                    "severity": "error",
                    "mapping_id": mid,
                    "system_element_id": sys_eid,
                    "message": (
                        f"Conflicting owner for ({sys_eid}, {metric}, mode={mode}): "
                        f"already owned by mapping '{seen_owners[owner_key]}'."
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
                    "system_element_id": sys_eid,
                    "message": (
                        f"Unsupported aggregation rule '{aggregation}' in mapping '{mid}'; "
                        f"supported rules: {sorted(_SUPPORTED_AGGREGATIONS)}."
                    ),
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        if sys_eid not in base_fn_demands:
            indeterminate_findings.append(
                {
                    "code": "FB-002",
                    "severity": "error",
                    "mapping_id": mid,
                    "system_element_id": sys_eid,
                    "message": f"Target Capella function '{sys_eid}' not found in resource study function_demands.",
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
                    "system_element_id": sys_eid,
                    "message": f"Mapping '{mid}' declares no subsystem contributions.",
                }
            )
            indeterminate_targets.add((sys_eid, metric))
            continue

        prior_val: float | None = (
            base_fn_demands[sys_eid].get("wcet_ms")
            if metric == "wcet_ms"
            else (base_fn_demands[sys_eid].get("demand") or {}).get(metric)
        )

        # Sort contributions canonically for deterministic order-invariant summation/reporting
        ordered_contribs = sorted(
            contribs,
            key=lambda c: (str(c.get("model_id") or ""), str(c.get("element_id") or ""), str(c.get("field") or "")),
        )

        contrib_rows: list[dict[str, Any]] = []
        canonical_values: list[float] = []
        display_values: list[float] = []
        mapping_ok = True

        for c in ordered_contribs:
            sub_mid = str(c.get("model_id") or "")
            sub_eid = str(c.get("element_id") or "")
            field_name = str(c.get("field") or "")
            c_scope = str(c.get("scope") or scope)
            mapped_contrib_triples.add((sub_mid, sub_eid, field_name))

            sub_graph = bundle.subsystem_graphs.get(sub_mid)
            if sub_graph is None:
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": f"Mapped subsystem model '{sub_mid}' is not mounted.",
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
                        "system_element_id": sys_eid,
                        "message": f"Mapped element '{sub_eid}' not found in subsystem '{sub_mid}'.",
                    }
                )
                mapping_ok = False
                continue

            attrs = sub_elem.get("attributes") or {}
            units = attrs.get("_units") or sub_elem.get("units") or {}
            raw_val = attrs.get(field_name)
            src_unit = units.get(field_name) or c.get("unit")

            # Apply explicit versioned study override if targeted at this exact (model_id, element_id, field)
            okey_full = f"{sub_mid}:{sub_eid}.{field_name}"
            okey_short = f"{sub_eid}.{field_name}"
            matched_okey = okey_full if okey_full in applied_overrides else (okey_short if okey_short in applied_overrides else None)
            if matched_okey is not None:
                ospec = applied_overrides[matched_okey]
                if "expected_prior_value" in ospec and raw_val != ospec["expected_prior_value"]:
                    raise InspectionError(
                        f"Override '{matched_okey}' expected prior value {ospec['expected_prior_value']!r}, "
                        f"found {raw_val!r}"
                    )
                used_override_keys.add(matched_okey)
                applied_override_records.append(
                    {
                        "key": matched_okey,
                        "model_id": sub_mid,
                        "element_id": sub_eid,
                        "field": field_name,
                        "prior_value": raw_val,
                        "override_value": ospec["value"],
                        "override_unit": ospec.get("unit") or src_unit,
                    }
                )
                raw_val = ospec["value"]
                if ospec.get("unit"):
                    src_unit = ospec["unit"]

            if raw_val is None:
                indeterminate_findings.append(
                    {
                        "code": "FB-002",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": (
                            f"Missing numeric attribute '{field_name}' on '{sub_mid}:{sub_eid}' "
                            f"(no zero substitution allowed)."
                        ),
                    }
                )
                mapping_ok = False
                continue

            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                indeterminate_findings.append(
                    {
                        "code": "FB-007",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": f"Non-finite or non-numeric value {raw_val!r} on '{sub_mid}:{sub_eid}.{field_name}'.",
                    }
                )
                mapping_ok = False
                continue

            if float(raw_val) < 0.0:
                indeterminate_findings.append(
                    {
                        "code": "FB-007",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": f"Negative contribution {raw_val!r} on '{sub_mid}:{sub_eid}.{field_name}' is invalid.",
                    }
                )
                mapping_ok = False
                continue

            if not src_unit:
                indeterminate_findings.append(
                    {
                        "code": "FB-003",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": f"Missing engineering unit for '{sub_mid}:{sub_eid}.{field_name}'.",
                    }
                )
                mapping_ok = False
                continue

            try:
                canon_val = convert_unit(float(raw_val), str(src_unit), canonical_unit)
                disp_val = convert_unit(float(raw_val), str(src_unit), target_unit)
            except ValueError as exc:
                indeterminate_findings.append(
                    {
                        "code": "FB-003",
                        "severity": "error",
                        "mapping_id": mid,
                        "system_element_id": sys_eid,
                        "message": f"Unit error on '{sub_mid}:{sub_eid}.{field_name}': {exc}",
                    }
                )
                mapping_ok = False
                continue

            canonical_values.append(canon_val)
            display_values.append(disp_val)
            mode_demands.setdefault(mode, {}).setdefault(c_scope, {})
            mode_demands[mode][c_scope][metric] = _round6(mode_demands[mode][c_scope].get(metric, 0.0) + canon_val)
            sub_exprs = (sub_elem.get("attributes") or {}).get("_expressions") or {}
            contrib_row: dict[str, Any] = {
                "model_id": sub_mid,
                "element_id": sub_eid,
                "element_name": sub_elem.get("name", sub_eid),
                "field": field_name,
                "scope": c_scope,
                "raw_value": float(raw_val),
                "unit": str(src_unit),
                "converted_value": _round6(disp_val),
                "target_unit": target_unit,
                "canonical_value": _round6(canon_val),
                "canonical_unit": canonical_unit,
                "source_digest": sub_graph.model_digest,
            }
            if field_name in sub_exprs:
                contrib_row["expression"] = str(sub_exprs[field_name])
            contrib_rows.append(contrib_row)

        if not mapping_ok or not canonical_values:
            indeterminate_targets.add((sys_eid, metric))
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
                    "canonical_value": None,
                    "canonical_unit": canonical_unit,
                    "status": "indeterminate",
                    "contributions": contrib_rows,
                }
            )
            continue

        if aggregation in ("replace_sequential_sum", "replace_sum"):
            rolled_canon = _round6(sum(canonical_values))
            rolled_disp = _round6(sum(display_values))
        else:
            rolled_canon = _round6(max(canonical_values))
            rolled_disp = _round6(max(display_values))

        resolved_mode_values[(sys_eid, metric, mode)] = rolled_canon
        # Track explicit resident demand (remains allocated on host node even when function is inactive in other modes)
        res_contribs = [float(cr["canonical_value"]) for cr in contrib_rows if cr.get("scope") == "resident"]
        if res_contribs:
            res_total = _round6(sum(res_contribs))
            resolved_resident_values[(sys_eid, metric)] = max(
                resolved_resident_values.get((sys_eid, metric), 0.0), res_total
            )
        resolved_mappings.append(
            {
                "id": mid,
                "system_element_id": sys_eid,
                "metric": metric,
                "mode": mode,
                "scope": scope,
                "aggregation": aggregation,
                "prior_estimate": prior_val,
                "rolled_up_value": rolled_disp,
                "target_unit": target_unit,
                "canonical_value": rolled_canon,
                "canonical_unit": canonical_unit,
                "delta": _round6(rolled_canon - float(prior_val)) if isinstance(prior_val, (int, float)) else None,
                "status": "resolved",
                "contributions": contrib_rows,
            }
        )

    # Reject unused/dangling overrides so override provenance always matches applied inputs!
    unused_overrides = sorted(set(applied_overrides) - used_override_keys)
    if unused_overrides:
        raise InspectionError(f"Unapplied override key(s) do not match any mapped contribution: {', '.join(unused_overrides)}")

    # Gate 3: Independent required coverage & subsystem contributor completeness!
    excluded_triples: set[tuple[str, str, str]] = {
        (str(e.get("model_id") or ""), str(e.get("element_id") or ""), str(e.get("field") or ""))
        for e in (mapping_spec.get("excluded_contributors") or [])
        if isinstance(e, dict)
    }
    intentional_baselines: set[tuple[str, str]] = {
        (str(e.get("system_element_id") or ""), str(e.get("metric") or ""))
        for e in (mapping_spec.get("intentional_baseline_estimates") or [])
        if isinstance(e, dict)
    }

    # Explicit required_coverage checks (always enforced)
    for req_cov in mapping_spec.get("required_coverage") or []:
        r_sys = str(req_cov.get("system_element_id") or "")
        r_met = str(req_cov.get("metric") or "")
        r_mode = str(req_cov.get("mode") or "")
        if r_mode:
            if (r_sys, r_met, r_mode) not in resolved_mode_values:
                indeterminate_findings.append(
                    {
                        "code": "FB-010",
                        "severity": "error",
                        "mapping_id": None,
                        "system_element_id": r_sys,
                        "message": f"Missing required mapping for ({r_sys}, {r_met}, mode={r_mode}).",
                    }
                )
                indeterminate_targets.add((r_sys, r_met))
        else:
            if not any(s == r_sys and m == r_met for s, m, _ in resolved_mode_values):
                indeterminate_findings.append(
                    {
                        "code": "FB-010",
                        "severity": "error",
                        "mapping_id": None,
                        "system_element_id": r_sys,
                        "message": f"Missing required mapping for ({r_sys}, {r_met}).",
                    }
                )
                indeterminate_targets.add((r_sys, r_met))
        for rc in req_cov.get("required_contributors") or []:
            triple = (str(rc.get("model_id") or ""), str(rc.get("element_id") or ""), str(rc.get("field") or ""))
            if triple not in mapped_contrib_triples:
                indeterminate_findings.append(
                    {
                        "code": "FB-009",
                        "severity": "error",
                        "mapping_id": None,
                        "system_element_id": r_sys,
                        "message": f"Missing required subsystem contributor {triple[0]}:{triple[1]}.{triple[2]}.",
                    }
                )
                indeterminate_targets.add((r_sys, r_met))

    # Strict mode: EVERY mounted SysML subsystem action owning a timing attribute MUST be mapped
    # (unless explicitly excluded), and refined PA nodes owning timing actions cannot silently fall back!
    node_to_fns = _host_node_map(bundle)
    refined_node_by_subsys: dict[str, set[str]] = {}
    for b in bundle.bindings:
        if b.kind == "refines_component":
            refined_node_by_subsys.setdefault(b.subsystem_model_id, set()).add(b.system_element_id)

    if eff_coverage_mode == "strict":
        for sub_mid, sub_graph in sorted(bundle.subsystem_graphs.items()):
            refined_nodes = refined_node_by_subsys.get(sub_mid, set())
            hosted_fns = {fn for nid in refined_nodes for fn in node_to_fns.get(nid, set()) if fn in base_fn_demands}
            # Identify every SysML action with a time-dimension attribute (e.g. execution_time)
            sub_time_triples: list[tuple[str, str, str]] = []
            for eid, elem in sorted(sub_graph.elements.items()):
                if elem.get("category") != "function":
                    continue
                attrs = elem.get("attributes") or {}
                units = attrs.get("_units") or elem.get("units") or {}
                for fname, uval in sorted(units.items()):
                    if _kerml_is_time_unit(str(uval)) and fname in attrs:
                        sub_time_triples.append((sub_mid, eid, fname))
            # Check for unmapped timing actions (catches both without-net and without-map!)
            for triple in sub_time_triples:
                if triple not in mapped_contrib_triples and triple not in excluded_triples:
                    indeterminate_findings.append(
                        {
                            "code": "FB-009",
                            "severity": "error",
                            "mapping_id": None,
                            "system_element_id": sorted(hosted_fns)[0] if len(hosted_fns) == 1 else None,
                            "message": (
                                f"Unmapped SysML timing contributor '{triple[0]}:{triple[1]}.{triple[2]}' "
                                f"in strict coverage mode; map it explicitly or declare coverage_mode='partial' "
                                f"with excluded_contributors."
                            ),
                        }
                    )
                    # Mark every mapped function touched by this subsystem (or exclusively hosted on its refined node) indeterminate!
                    touched_fns = {
                        m["system_element_id"]
                        for m in resolved_mappings
                        if m["metric"] == "wcet_ms"
                        and any(c["model_id"] == sub_mid for c in m.get("contributions", []))
                    }
                    if not touched_fns:
                        touched_fns = set(hosted_fns)
                    for fn_id in touched_fns:
                        indeterminate_targets.add((fn_id, "wcet_ms"))

            # If a refined node hosts exactly one PA function with a timing estimate and the subsystem has timing
            # actions, require an explicit wcet_ms mapping (catches without-map even if timing attrs were stripped!)
            if len(hosted_fns) == 1 and sub_time_triples:
                sole_fn = next(iter(hosted_fns))
                if (
                    not any(s == sole_fn and m == "wcet_ms" for s, m, _ in resolved_mode_values)
                    and (sole_fn, "wcet_ms") not in intentional_baselines
                ):
                    indeterminate_findings.append(
                        {
                            "code": "FB-010",
                            "severity": "error",
                            "mapping_id": None,
                            "system_element_id": sole_fn,
                            "message": (
                                f"Refined Capella function '{sole_fn}' hosted on subsystem '{sub_mid}' "
                                f"has no active wcet_ms mapping; refusing silent fallback to Capella baseline estimate."
                            ),
                        }
                    )
                    indeterminate_targets.add((sole_fn, "wcet_ms"))

    # Gate 4: Evaluate EVERY declared mode independently and carry worst-case margins & findings through!
    by_fn_metric: dict[tuple[str, str], dict[str, float]] = {}
    for (s_eid, met, md), val in resolved_mode_values.items():
        by_fn_metric.setdefault((s_eid, met), {})[md] = val

    def _build_study_for_mode(active_mode: str) -> dict[str, Any]:
        eff = copy.deepcopy(resource_study)
        fd = eff.setdefault("function_demands", {})
        for (s_eid, met), mode_map in sorted(by_fn_metric.items()):
            if (s_eid, met) in indeterminate_targets:
                if met == "wcet_ms":
                    fd[s_eid].pop("wcet_ms", None)
                elif isinstance(fd[s_eid].get("demand"), dict):
                    fd[s_eid]["demand"].pop(met, None)
                continue
            if active_mode in mode_map:
                if met == "wcet_ms":
                    fd[s_eid]["wcet_ms"] = mode_map[active_mode]
                else:
                    fd[s_eid].setdefault("demand", {})[met] = mode_map[active_mode]
            elif met != "wcet_ms":
                # Inactive in this mutually exclusive mode: retain only explicit resident demand (0.0 for active-only)!
                inactive_demand = resolved_resident_values.get((s_eid, met), 0.0)
                fd[s_eid].setdefault("demand", {})[met] = inactive_demand
        # Ensure any indeterminate target is strictly removed (never falls back to old estimate!)
        for s_eid, met in indeterminate_targets:
            if s_eid in fd:
                if met == "wcet_ms":
                    fd[s_eid].pop("wcet_ms", None)
                elif isinstance(fd[s_eid].get("demand"), dict):
                    fd[s_eid]["demand"].pop(met, None)
        return eff

    eval_modes = sorted(declared_modes) or ["default"]
    mode_reports: dict[str, dict[str, Any]] = {}
    mode_node_loads: dict[str, dict[str, dict[str, float]]] = {}
    mode_node_margins: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for m in eval_modes:
        m_cd = codesign.evaluate(bundle.root_context, _build_study_for_mode(m))
        mode_reports[m] = m_cd
        mode_node_loads[m] = {
            nid: {rk: float(rv["load"]) for rk, rv in sorted(ninfo.get("resources", {}).items())}
            for nid, ninfo in sorted(m_cd["nodes"].items())
        }
        mode_node_margins[m] = {
            nid: {
                rk: {
                    "load": rv["load"],
                    "capacity": rv["capacity"],
                    "usable": rv["usable"],
                    "utilization_pct": rv["utilization_pct"],
                    "margin": rv["margin"],
                    "status": rv["status"],
                }
                for rk, rv in sorted(ninfo.get("resources", {}).items())
            }
            for nid, ninfo in sorted(m_cd["nodes"].items())
        }

    # Build unified co-design report aggregating worst-case margins across mutually exclusive modes!
    cd_report = copy.deepcopy(mode_reports[eval_modes[0]])

    # 4a. Aggregate per-node, per-resource worst applicable margin across all declared modes
    def _res_worst_key(item: tuple[str, dict[str, Any]]) -> tuple[int, float, float, str]:
        mname, rinfo = item
        sev = _STATUS_SEVERITY.get(str(rinfo.get("status") or "within"), 0)
        margin = rinfo.get("margin")
        margin_rank = -float(margin) if margin is not None else float("inf")
        load_rank = float(rinfo.get("load") or 0.0)
        return (-sev, -margin_rank, -load_rank, mname)

    indeterminate_res_fns = {eid for eid, m in indeterminate_targets if m != "wcet_ms"}
    per_mode_cap_findings: list[dict[str, Any]] = []
    max_node_util: float | None = None
    nodes_over = 0

    for nid, ninfo in sorted(cd_report["nodes"].items()):
        node_indet = bool(set(ninfo.get("functions", [])) & indeterminate_res_fns)
        worst_node_sev = 3 if node_indet else 0
        worst_node_mode: str | None = None

        for rk in sorted(ninfo.get("resources", {})):
            per_mode_res = [(m, mode_reports[m]["nodes"][nid]["resources"][rk]) for m in eval_modes]
            worst_m, worst_r = min(per_mode_res, key=_res_worst_key)
            merged_res = dict(worst_r)
            merged_res["governing_mode"] = worst_m
            merged_res["by_mode"] = {m: mode_node_margins[m][nid][rk] for m in eval_modes}
            ninfo["resources"][rk] = merged_res

            util = merged_res.get("utilization_pct")
            if util is not None and (max_node_util is None or float(util) > max_node_util):
                max_node_util = float(util)
            rsev = _STATUS_SEVERITY.get(str(merged_res.get("status") or "within"), 0)
            if rsev > worst_node_sev or worst_node_mode is None:
                worst_node_sev = max(worst_node_sev, rsev)
                worst_node_mode = worst_m

            # Carry EVERY mode's over/reserve finding with explicit mode, node, resource, margin & severity!
            for m, mr in per_mode_res:
                st = str(mr.get("status") or "within")
                if st in ("over", "reserve"):
                    is_over = st == "over"
                    limit_label = "capacity" if is_over else "usable limit"
                    limit_val = mr["capacity"] if is_over else mr["usable"]
                    per_mode_cap_findings.append(
                        {
                            "code": "CD-001" if is_over else "CD-002",
                            "severity": "error" if is_over else "warning",
                            "mode": m,
                            "element_id": nid,
                            "element_name": ninfo["name"],
                            "resource": rk,
                            "load": mr["load"],
                            "usable": mr["usable"],
                            "capacity": mr["capacity"],
                            "margin": mr["margin"],
                            "message": (
                                f"[mode={m}] Node '{ninfo['name']}' resource '{rk}' load {mr['load']} "
                                f"exceeds {limit_label} ({limit_val}, margin {mr['margin']})."
                            ),
                            "remediation": "Reduce active demand in this mode, redeploy functions, or increase node capacity.",
                        }
                    )

        inv_sev = {0: "within", 1: "reserve", 2: "over", 3: "unknown"}
        ninfo["status"] = inv_sev[worst_node_sev]
        ninfo["governing_mode"] = worst_node_mode
        if ninfo["status"] == "over":
            nodes_over += 1

    # 4b. Evaluate each latency chain against its OWN declared mode's isolated report!
    for cname, cdef in sorted((resource_study.get("latency_chains") or {}).items()):
        chain_mode = _resolve_mode_for_chain(cname, cdef, mapping_spec, declared_modes)
        if chain_mode in mode_reports:
            cd_report["chains"][cname] = copy.deepcopy(mode_reports[chain_mode]["chains"][cname])
        else:
            mode_cd = codesign.evaluate(bundle.root_context, _build_study_for_mode(chain_mode or eval_modes[0]))
            cd_report["chains"][cname] = mode_cd["chains"][cname]
        cd_report["chains"][cname]["mode"] = chain_mode

    # Mark chains referencing indeterminate wcet_ms functions strictly unknown (never zero-substituted!)
    indeterminate_wcet_fns = {eid for eid, m in indeterminate_targets if m == "wcet_ms"}
    for cname, cinfo in cd_report["chains"].items():
        chain_fns = set((resource_study.get("latency_chains") or {}).get(cname, {}).get("functions", []))
        if chain_fns & indeterminate_wcet_fns:
            cinfo["status"] = "unknown"
            cinfo["total_ms"] = None
            cinfo["slack_ms"] = None
            cinfo["indeterminate_functions"] = sorted(chain_fns & indeterminate_wcet_fns)

    # Refresh CD-001, CD-002 (per-mode node capacities) and CD-003 (mode-isolated chains) without losing link/route findings!
    base_non_cap_findings = [
        f for f in cd_report["findings"] if f.get("code") not in ("CD-001", "CD-002", "CD-003")
    ]
    chain_findings: list[dict[str, Any]] = []
    for cname, cinfo in sorted(cd_report["chains"].items()):
        if cinfo.get("status") == "missed":
            chain_findings.append(
                {
                    "code": "CD-003",
                    "severity": "error",
                    "mode": cinfo.get("mode"),
                    "element_id": cname,
                    "element_name": cinfo.get("label", cname),
                    "message": (
                        f"Latency chain '{cname}' takes {cinfo['total_ms']} ms vs "
                        f"{cinfo['deadline_ms']} ms deadline (slack {cinfo['slack_ms']} ms)."
                    ),
                    "remediation": "Reduce step execution time or adjust physical deployment.",
                }
            )

    cd_report["findings"] = [*base_non_cap_findings, *per_mode_cap_findings, *chain_findings]
    err_c = sum(1 for f in cd_report["findings"] if f.get("severity") == "error")
    warn_c = sum(1 for f in cd_report["findings"] if f.get("severity") == "warning")
    info_c = sum(1 for f in cd_report["findings"] if f.get("severity") == "info")
    cd_report["counts"] = {"error": err_c, "warning": warn_c, "info": info_c, "total": len(cd_report["findings"])}

    slacks = [c["slack_ms"] for c in cd_report["chains"].values() if c.get("slack_ms") is not None]
    cd_report["summary"]["nodes_over"] = nodes_over
    cd_report["summary"]["max_node_utilization_pct"] = max_node_util
    cd_report["summary"]["chains_met"] = sum(1 for c in cd_report["chains"].values() if c.get("status") == "met")
    cd_report["summary"]["chains_missed"] = sum(1 for c in cd_report["chains"].values() if c.get("status") == "missed")
    cd_report["summary"]["chains_unknown"] = sum(1 for c in cd_report["chains"].values() if c.get("status") == "unknown")
    cd_report["summary"]["worst_slack_ms"] = min(slacks) if slacks else None

    cd_passed = True
    if fail_on == "error" and cd_report["counts"]["error"]:
        cd_passed = False
    elif fail_on == "warning" and (cd_report["counts"]["error"] + cd_report["counts"]["warning"]):
        cd_passed = False
    cd_report["fail_on"] = fail_on
    cd_report["passed"] = cd_passed

    # Gate 5: Generic multi-product parametric budget reconciliation (kept distinct from graph feasibility!)
    reconciliation: list[dict[str, Any]] = []
    if budget_spec is not None and budget_spec.get("schema_version") == 2:
        for prod_id, prod in sorted((budget_spec.get("products") or {}).items()):
            for mname, mvals in sorted((prod.get("modes") or {}).items()):
                if not isinstance(mvals, dict) or "latency_ms" not in mvals:
                    continue
                param_ms = float(mvals["latency_ms"])
                cname = _resolve_chain_for_mode(mname, mapping_spec, resource_study)
                if cname is None or cname not in cd_report["chains"]:
                    reconciliation.append(
                        {
                            "product": prod_id,
                            "mode": mname,
                            "chain": cname,
                            "parametric_ms": param_ms,
                            "federated_graph_ms": None,
                            "delta_ms": None,
                            "status": "unmapped_chain",
                            "policy": eff_rec_policy,
                            "advisory": eff_rec_policy == "advisory",
                            "excluded_from_recommendation": False,
                        }
                    )
                    continue
                chain_info = cd_report["chains"][cname]
                graph_ms = chain_info.get("total_ms")
                if graph_ms is None or chain_info.get("status") == "unknown":
                    diff_ms: float | None = None
                    rec_status = "indeterminate"
                    excluded = True
                else:
                    diff_ms = _round6(float(graph_ms) - param_ms)
                    if abs(diff_ms) < 1e-6:
                        rec_status = "reconciled"
                        excluded = False
                    elif eff_rec_policy == "advisory":
                        rec_status = "advisory_difference"
                        excluded = False
                    else:
                        rec_status = "disagreement"
                        excluded = True
                row_rec: dict[str, Any] = {
                    "product": prod_id,
                    "mode": mname,
                    "chain": cname,
                    "parametric_ms": param_ms,
                    "federated_graph_ms": graph_ms,
                    "delta_ms": diff_ms,
                    "status": rec_status,
                    "policy": eff_rec_policy,
                    "advisory": eff_rec_policy == "advisory",
                    "excluded_from_recommendation": excluded,
                }
                if rec_note and eff_rec_policy == "advisory":
                    row_rec["note"] = rec_note
                reconciliation.append(row_rec)

    excluded_from_recommendation = [
        {
            "product": r["product"],
            "mode": r["mode"],
            "chain": r["chain"],
            "parametric_ms": r["parametric_ms"],
            "federated_graph_ms": r["federated_graph_ms"],
            "delta_ms": r["delta_ms"],
            "reason": (
                "Indeterminate cross-model latency comparison"
                if r["status"] == "indeterminate"
                else "Unresolved cross-model disagreement between parametric budget and federated graph"
            ),
        }
        for r in reconciliation
        if r.get("excluded_from_recommendation")
    ]
    if not reconciliation:
        reconciliation_status = "not_applicable"
    elif any(r["status"] == "indeterminate" for r in reconciliation):
        reconciliation_status = "indeterminate"
    elif any(r["status"] == "disagreement" for r in reconciliation):
        reconciliation_status = "disagreement"
    elif any(r["status"] == "advisory_difference" for r in reconciliation):
        reconciliation_status = "advisory_difference"
    else:
        reconciliation_status = "reconciled"

    # Label baseline-only unrefined functions transparently when partial coverage is used
    mapped_fn_metrics = {(s, m) for s, m, _ in resolved_mode_values}
    function_sources: dict[str, str] = {}
    for fn_id in sorted(base_fn_demands):
        if (fn_id, "wcet_ms") in indeterminate_targets:
            function_sources[fn_id] = "indeterminate"
        elif (fn_id, "wcet_ms") in mapped_fn_metrics:
            function_sources[fn_id] = "federated_sysml_rollup"
        else:
            function_sources[fn_id] = "baseline_estimate_unrefined"

    # Gate 4: Collect & enforce asserted KerML/SysML v2 subsystem constraints (Phase B / FB-011)
    # Includes both standalone/usage-owned constraints and per-usage inherited constraints (`evaluated_constraints`),
    # preserving both `declaration_id` and `usage_id` and never dropping missing/indeterminate assertions.
    subsystem_constraints: list[dict[str, Any]] = []
    constraint_violations: list[dict[str, Any]] = []

    def _record_constraint_entry(sub_mid: str, rec: dict[str, Any]) -> None:
        subsystem_constraints.append(rec)
        asserted = bool(rec.get("asserted"))
        c_status = str(rec.get("status") or "")
        if not asserted:
            return
        if c_status in ("error", "indeterminate", "unevaluated", ""):
            indeterminate_findings.append(
                {
                    "code": "FB-011",
                    "severity": "error",
                    "mapping_id": None,
                    "system_element_id": None,
                    "declaration_id": rec.get("declaration_id"),
                    "usage_id": rec.get("usage_id"),
                    "message": (
                        f"KerML asserted constraint '{sub_mid}:{rec['element_id']}' "
                        f"(declaration={rec.get('declaration_id')}, usage={rec.get('usage_id')}) "
                        f"is {c_status or 'missing'}: "
                        f"{rec.get('error') or rec.get('expression') or 'missing evaluable body'}"
                    ),
                }
            )
        elif c_status == "failed":
            constraint_violations.append(rec)

    for sub_mid, sub_graph in sorted(bundle.subsystem_graphs.items()):
        for eid, elem in sorted(sub_graph.elements.items()):
            attrs = elem.get("attributes") or {}
            # 4a. Standalone / usage-owned constraint elements
            if elem.get("category") == "constraint" and not attrs.get("is_definition"):
                is_template = bool(attrs.get("is_template_constraint"))
                c_status = attrs.get("constraint_status")
                asserted = bool(attrs.get("asserted"))
                if is_template and not c_status:
                    # Template constraint on a definition is evaluated per concrete usage below
                    continue
                if not c_status and not asserted:
                    continue
                rec: dict[str, Any] = {
                    "model_id": sub_mid,
                    "element_id": eid,
                    "declaration_id": str(attrs.get("declaration_id") or eid),
                    "usage_id": str(attrs.get("usage_id") or eid),
                    "name": elem.get("name", eid),
                    "asserted": asserted,
                    "status": str(c_status or "indeterminate"),
                    "expression": attrs.get("expression"),
                }
                if attrs.get("error"):
                    rec["error"] = str(attrs["error"])
                elif not c_status and asserted:
                    rec["error"] = "Asserted constraint missing evaluation status"
                _record_constraint_entry(sub_mid, rec)
                continue

            # 4b. Inherited per-usage evaluated constraints projected on concrete usages
            for ev in attrs.get("evaluated_constraints") or ():
                if not isinstance(ev, dict):
                    continue
                ev_rec: dict[str, Any] = {
                    "model_id": sub_mid,
                    "element_id": str(ev.get("id") or f"{eid}::{ev.get('name', 'constraint')}"),
                    "declaration_id": str(ev.get("declaration_id") or ""),
                    "usage_id": str(ev.get("usage_id") or eid),
                    "name": str(ev.get("name") or ""),
                    "asserted": bool(ev.get("asserted")),
                    "status": str(ev.get("status") or "indeterminate"),
                    "expression": ev.get("expression"),
                }
                if ev.get("error"):
                    ev_rec["error"] = str(ev["error"])
                _record_constraint_entry(sub_mid, ev_rec)

    is_indeterminate = bool(indeterminate_findings) or cd_report["summary"]["chains_unknown"] > 0
    graph_feasible = (not is_indeterminate) and bool(cd_report["passed"]) and (not constraint_violations)
    passed = graph_feasible
    recommendation_eligible = graph_feasible and not excluded_from_recommendation
    status = "indeterminate" if is_indeterminate else ("passed" if passed else "failed")

    return {
        "schema_version": MAPPING_SCHEMA_VERSION,
        "status": status,
        "passed": passed,
        "graph_feasible": graph_feasible,
        "recommendation_eligible": recommendation_eligible,
        "reconciliation_status": reconciliation_status,
        "excluded_from_recommendation": excluded_from_recommendation,
        "indeterminate": is_indeterminate,
        "partial_coverage": eff_coverage_mode == "partial",
        "model_digest": bundle.model_digest,
        "federation_digest": bundle.federation_digest,
        "analysis_digest": analysis_digest,
        "policy": policy,
        "input_digests": input_digests_meta,
        "quarantined_bindings": [],
        "indeterminate_findings": indeterminate_findings,
        "contributions": resolved_mappings,
        "subsystem_constraints": subsystem_constraints,
        "constraint_violations": constraint_violations,
        "applied_overrides": applied_override_records,
        "function_sources": function_sources,
        "mode_capacity": mode_demands,
        "mode_node_loads": mode_node_loads,
        "mode_node_margins": mode_node_margins,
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
    overrides: dict[str, Any] | None = None,
    fail_on: str = "error",
    coverage_mode: str | None = None,
    reconciliation_policy: str | None = None,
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
        variants_spec=variants_spec,
        evidence_digest=evidence.digest(records) if records is not None else None,
        variants_digest=evidence.digest(variants_spec) if variants_spec is not None else None,
        overrides=overrides,
        fail_on=fail_on,
        coverage_mode=coverage_mode,
        reconciliation_policy=reconciliation_policy,
    )


def format_text(report: dict[str, Any]) -> str:
    """Format a federated co-design report for terminal output."""
    lines = [
        (
            f"Federated HW/SW Co-Design — status={report['status']} passed={report['passed']} "
            f"graph_feasible={report.get('graph_feasible')} reconciliation={report.get('reconciliation_status')} "
            f"recommendation_eligible={report.get('recommendation_eligible')}"
        ),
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
    if report.get("excluded_from_recommendation"):
        lines.append("  Excluded from automatic recommendation (cross-model disagreement):")
        for ex in report["excluded_from_recommendation"]:
            lines.append(
                f"    - {ex['product']} / {ex['mode']} ({ex['chain']}): "
                f"parametric={ex['parametric_ms']} ms vs graph={ex['federated_graph_ms']} ms ({ex['reason']})"
            )
    cd = report.get("codesign")
    if isinstance(cd, dict):
        lines.append("  Node capacities (worst applicable mode):")
        for ninfo in cd.get("nodes", {}).values():
            lines.append(
                f"    - {ninfo.get('name')}: status={ninfo.get('status')} "
                f"(governing_mode={ninfo.get('governing_mode')})"
            )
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
            "| Mapping | System Function | Metric | Mode | Scope | Canonical Value | Display Value | Status |",
            "|---|---|---|---|---|---:|---:|---|",
        ])
        for m in report["contributions"]:
            lines.append(
                f"| `{m['id']}` | `{m['system_element_id']}` | {m['metric']} | {m['mode']} | "
                f"{m['scope']} | {m.get('canonical_value')} {m.get('canonical_unit', '')} | "
                f"{m.get('rolled_up_value')} {m['target_unit']} | {m['status']} |"
            )
        lines.append("")
    return "\n".join(lines)
