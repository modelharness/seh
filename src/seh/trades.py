"""Schema-driven, constraint-aware parametric variant trade-off, Pareto, and sensitivity engine.

Supports domain-agnostic ``schema_version: 2`` studies (validated against
``schemas/trade-options.schema.json``) as well as backward-compatible
``schema_version: 1`` Hearing-Aid studies compiled through the same engine.

Phase F guarantees:
- **F1 (Candidate generation & hard filtering before scoring):** Enumerates all
  ``product x upgrade_axis`` combinations with stable canonical keys, exposes
  base inputs, applied deltas, and resulting values, rejects invalid shares or
  impossible/non-finite configurations, and scopes federated/external-validation
  exclusions by explicit dependency paths.
- **F2 (Constraint-aware ranking & Pareto analysis):** Excludes infeasible or
  indeterminate candidates before preference scoring AND from the Pareto
  frontier, reports exact per-criterion score contributions, handles ties
  deterministically, and distinguishes Pareto non-dominance from weighted winners.
- **F3 (Deterministic sensitivity sweeps & replay digests):** Evaluates bounded
  one-at-a-time sweeps (mode share conserving totals, mode fields, product
  fields) reporting sampled first-infeasible/first-feasible points, winner
  changes, and affected requirement IDs, bound by an order-invariant
  ``replay_digest``.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from itertools import product
import math
from typing import Any

from . import budgets, evidence, specifications
from .inspection import InspectionError

# Legacy v1 constants preserved for existing callers and tests.
KEYS: tuple[str, ...] = ("cost", "runtime_h", "ram_kib", "latency_ms", "providers")
LOWER: set[str] = {"cost", "ram_kib", "latency_ms"}
PARETO_TOL: float = 1e-12
SWEEP_MAX_STEPS: int = 200


def require(ok: bool, text: str) -> None:
    if not ok:
        raise InspectionError("Trade study: " + text)


def number(x: Any) -> bool:
    return type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 1e10


def _score(value: float, bounds: list[float] | tuple[float, float], direction: str) -> float:
    low, high = bounds
    fraction = min(1.0, max(0.0, (value - low) / (high - low)))
    return round(100.0 * (1.0 - fraction if direction == "min" else fraction), 10)


def score(value: float, bounds: list[float] | tuple[float, float], key: str) -> float:
    """Legacy v1 helper scoring a named criterion using LOWER."""
    return _score(value, bounds, "min" if key in LOWER else "max")


def _criterion_unit(cdef: dict[str, Any], budget_model: dict[str, Any] | None) -> str:
    if isinstance(cdef.get("unit"), str) and cdef["unit"]:
        return str(cdef["unit"])
    src = str(cdef.get("source") or "")
    model = budgets.HEARING_AID_V1_MODEL if budget_model is None else budget_model
    if src.startswith("metric:"):
        mdef = (model.get("metrics") or {}).get(src.split(":", 1)[1], {})
        return str(mdef.get("unit") or "")
    if src.startswith("field:"):
        fdef = (model.get("product_fields") or {}).get(src.split(":", 1)[1], {})
        return str(fdef.get("unit") or "")
    return ""


def _apply_mode_mix(
    design: dict[str, Any],
    config: dict[str, Any],
    mode_mix: Any,
    weight_field: str | None,
    weight_total: float,
) -> None:
    if mode_mix is None or weight_field is None:
        return
    require(isinstance(mode_mix, dict), "mode_mix must be an object or null")
    if "base_mode" in mode_mix and "enhanced_pct" in mode_mix:
        enhanced = mode_mix["enhanced_pct"]
        if enhanced is None:
            return
        require(
            type(enhanced) in (int, float) and math.isfinite(enhanced) and 0 <= enhanced <= weight_total,
            f"mode_mix.enhanced_pct must be within [0, {weight_total:g}]",
        )
        base_mode = mode_mix["base_mode"]
        default_mode = config.get("default")
        require(base_mode in design["modes"], f"unknown mode_mix base_mode '{base_mode}' for {config['id']}")
        enhanced_mode = default_mode if (default_mode in design["modes"] and default_mode != base_mode) else next(
            (k for k in design["modes"] if k != base_mode),
            None,
        )
        for key, mode in design["modes"].items():
            if enhanced_mode is None:
                mode[weight_field] = weight_total if key == base_mode else 0
            else:
                mode[weight_field] = (
                    weight_total - enhanced
                    if key == base_mode
                    else enhanced
                    if key == enhanced_mode
                    else 0
                )
    else:
        for key, val in mode_mix.items():
            require(
                type(val) in (int, float) and math.isfinite(val) and 0 <= val <= weight_total,
                f"invalid mode_mix share for '{key}'",
            )
        for key, mode in design["modes"].items():
            if key in mode_mix:
                mode[weight_field] = mode_mix[key]


def _apply_deltas(
    design: dict[str, Any],
    attrs: dict[str, Any],
    deltas: dict[str, float],
    *,
    legacy_v1: bool,
) -> None:
    for path, amount in deltas.items():
        require("." in path, f"invalid upgrade delta path: {path}")
        require(type(amount) in (int, float) and math.isfinite(amount), f"non-finite delta for {path}")
        section, field = path.split(".", 1)
        if section == "attributes":
            if attrs.get(field) is not None:
                attrs[field] += amount
        elif section == "limits":
            require(field in design["limits"], f"unknown limit delta target: {field}")
            if design["limits"][field] is not None:
                design["limits"][field] += amount
        elif section == "fields":
            if legacy_v1:
                require(field in design, f"unknown product field delta target: {field}")
                if design[field] is not None:
                    design[field] += amount
            else:
                fields = design.setdefault("fields", {})
                require(field in fields, f"unknown product field delta target: {field}")
                if fields[field] is not None:
                    fields[field] += amount
        else:
            raise InspectionError(f"Trade study: unsupported delta section {section}")


def _extract_value(
    source: str,
    result: dict[str, Any],
    design: dict[str, Any],
    attrs: dict[str, Any],
    config: dict[str, Any],
    *,
    legacy_v1: bool,
) -> float | None:
    if source == "product:provider_count":
        return float(len(config.get("providers", []))) if not legacy_v1 else len(config["providers"])
    prefix, key = source.split(":", 1)
    if prefix == "metric":
        require(key in result["checks"], f"unknown budget metric criterion: {key}")
        val = result["checks"][key]["value"]
        return None if val is None else val
    if prefix == "attribute":
        return attrs.get(key)
    if prefix == "field":
        if legacy_v1:
            return design.get(key)
        return design.get("fields", {}).get(key)
    raise InspectionError(f"Trade study: unsupported criterion source {source}")


def _product_modes_set(config: dict[str, Any]) -> set[str]:
    modes = config.get("modes")
    if isinstance(modes, dict):
        return set(modes.keys())
    if isinstance(modes, list):
        return {str(m) for m in modes}
    return set(config.get("providers", []))


def _derive_scoped_evidence_blocks(
    family: dict[str, Any],
    federated_report: dict[str, Any] | None,
    external_validation: dict[str, Any] | None,
    *,
    require_external_validation: bool = False,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Derive product-scoped hard exclusions from federated co-design & external validation evidence."""
    products = family["products"]
    product_ids = [str(p["id"]) for p in products]
    modes_by_product = {str(p["id"]): _product_modes_set(p) for p in products}
    blocks: dict[str, list[dict[str, Any]]] = {pid: [] for pid in product_ids}
    family_model_digests = {str(p["model_digest"]) for p in products if p.get("model_digest")}

    evidence_meta: dict[str, Any] = {
        "federated_status": federated_report.get("status") if federated_report else "not_provided",
        "federated_analysis_digest": federated_report.get("analysis_digest") if federated_report else None,
        "external_validation_status": external_validation.get("status") if external_validation else "not_run",
        "external_validation_required": bool(require_external_validation),
    }

    if federated_report is not None:
        fed_model_digest = federated_report.get("model_digest")
        if fed_model_digest and family_model_digests and str(fed_model_digest) not in family_model_digests:
            for pid in product_ids:
                blocks[pid].append(
                    {
                        "code": "TRADE-STALE-FED",
                        "category": "stale_evidence",
                        "scope": "family",
                        "message": "Stale federated report: model_digest does not match product family.",
                        "source_ids": [str(fed_model_digest)],
                    }
                )
        else:
            # 1. Quarantined boundary contracts
            qbs = federated_report.get("quarantined_bindings") or []
            if federated_report.get("status") == "blocked_by_boundary_contract" or qbs:
                qb_ids = [str(q.get("binding_id") or q.get("code") or "FED") for q in qbs]
                for pid in product_ids:
                    blocks[pid].append(
                        {
                            "code": "TRADE-FED-BLOCKED",
                            "category": "boundary_contract",
                            "scope": "family",
                            "message": f"Blocked by quarantined boundary contract ({', '.join(qb_ids) or 'FED-002'}).",
                            "source_ids": qb_ids,
                        }
                    )

            # 2. Failed or indeterminate latency chains -> scope to products containing that chain's mode
            chains = ((federated_report.get("codesign") or {}).get("chains") or {})
            reconc = federated_report.get("reconciliation") or []
            chain_to_modes: dict[str, set[str]] = {}
            for rrow in reconc:
                cid = str(rrow.get("chain") or "")
                mode = str(rrow.get("mode") or "")
                if cid and mode:
                    chain_to_modes.setdefault(cid, set()).add(mode)
            for cid, cdata in sorted(chains.items()):
                c_status = str(cdata.get("status") or "")
                if c_status not in ("missed", "unknown"):
                    continue
                affected_modes = set(chain_to_modes.get(cid, set()))
                if not affected_modes:
                    # Fallback prefix match (e.g. DNN-SPEECH-FRAME -> DNN)
                    prefix = str(cid).split("-")[0].split("_")[0]
                    for mset in modes_by_product.values():
                        for m in mset:
                            if m.casefold() == prefix.casefold():
                                affected_modes.add(m)
                target_pids = [
                    pid for pid in product_ids if (not affected_modes or (modes_by_product[pid] & affected_modes))
                ]
                reqs = list(cdata.get("requirement_ids") or [])
                for pid in target_pids:
                    blocks[pid].append(
                        {
                            "code": "TRADE-FED-INDETERMINATE" if c_status == "unknown" else "TRADE-FED-VIOLATION",
                            "category": "indeterminate" if c_status == "unknown" else "federated_constraint",
                            "scope": f"chain:{cid}",
                            "message": (
                                f"Federated chain '{cid}' is {c_status}"
                                + (f" ({cdata.get('total_ms')} ms vs {cdata.get('deadline_ms')} ms)" if cdata.get("total_ms") is not None else "")
                                + "."
                            ),
                            "source_ids": [cid, *reqs],
                        }
                    )

            # 3. Indeterminate findings (missing contributions, broken KerML assertions FB-011, etc.)
            ind_findings = federated_report.get("indeterminate_findings") or []
            if ind_findings:
                # If no chain already flagged a product, apply to all affected products so nothing slips through
                already_ind = {
                    pid
                    for pid, bl in blocks.items()
                    if any(b["code"] in ("TRADE-FED-INDETERMINATE", "TRADE-FED-BLOCKED") for b in bl)
                }
                codes = sorted({str(f.get("code") or "FB") for f in ind_findings})
                if not already_ind:
                    for pid in product_ids:
                        blocks[pid].append(
                            {
                                "code": "TRADE-FED-INDETERMINATE",
                                "category": "indeterminate",
                                "scope": "federation",
                                "message": f"Indeterminate federated calculation ({', '.join(codes)}).",
                                "source_ids": codes,
                            }
                        )

            # 4. Violated asserted KerML subsystem constraints
            c_viols = federated_report.get("constraint_violations") or []
            if c_viols:
                v_ids = [str(v.get("element_id") or v.get("name") or "constraint") for v in c_viols]
                for pid in product_ids:
                    blocks[pid].append(
                        {
                            "code": "TRADE-KERML-CONSTRAINT",
                            "category": "federated_constraint",
                            "scope": "subsystem_constraint",
                            "message": f"Violated asserted subsystem constraint ({', '.join(v_ids)}).",
                            "source_ids": v_ids,
                        }
                    )

            # 5. Scoped reconciliation disagreements (e.g. Flex / DNN 111 ms vs 8 ms -> excludes ONLY Flex!)
            for ex in federated_report.get("excluded_from_recommendation") or []:
                ex_prod = str(ex.get("product") or "")
                ex_mode = str(ex.get("mode") or "")
                if ex_prod in blocks:
                    blocks[ex_prod].append(
                        {
                            "code": "TRADE-RECON-DISAGREEMENT",
                            "category": "reconciliation_disagreement",
                            "scope": f"product:{ex_prod}/mode:{ex_mode}",
                            "message": (
                                f"Unresolved cross-model disagreement for {ex_prod}/{ex_mode} "
                                f"({ex.get('parametric_ms')} ms parametric vs {ex.get('federated_graph_ms')} ms graph)."
                            ),
                            "source_ids": [ex_prod, str(ex.get("chain") or ex_mode)],
                        }
                    )

    if require_external_validation:
        ext_status = str((external_validation or {}).get("status") or "not_run")
        ext_digest = (external_validation or {}).get("model_digest")
        stale_ext = bool(ext_digest and family_model_digests and str(ext_digest) not in family_model_digests)
        if ext_status != "passed" or stale_ext:
            reason_msg = (
                "Stale external validation receipt (model_digest mismatch)."
                if stale_ext
                else f"Required external validation is '{ext_status}' (not passed)."
            )
            for pid in product_ids:
                blocks[pid].append(
                    {
                        "code": "TRADE-EXT-VAL-GAP",
                        "category": "external_validation",
                        "scope": "family",
                        "message": reason_msg,
                        "source_ids": [ext_status],
                    }
                )

    return blocks, evidence_meta


def _generate_candidates(
    family: dict[str, Any],
    report: dict[str, Any],
    base_attributes: dict[str, dict[str, Any]],
    mode_mix: Any,
    upgrade_axes: list[dict[str, Any]],
    score_criteria: dict[str, dict[str, Any]],
    *,
    legacy_v1: bool,
    scoped_blocks: dict[str, list[dict[str, Any]]] | None = None,
    metric_requirements: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    budget_model = report.get("model")
    active_model = budgets.HEARING_AID_V1_MODEL if budget_model is None else budget_model
    weight_field = active_model.get("weight_field")
    weight_total = float(active_model.get("weight_total", 100))
    metric_defs = active_model.get("metrics") or {}
    req_map = metric_requirements or {}

    # Validate uniqueness while preserving declared product enumeration order for backward compatibility;
    # rankings, Pareto frontier, and replay_digest canonicalize order internally for F3b invariance.
    products_list = list(family["products"])
    seen_pids = [str(p["id"]) for p in products_list]
    require(len(seen_pids) == len(set(seen_pids)), "duplicate product IDs in family")

    option_lists = [axis["options"] for axis in upgrade_axes]
    combos = list(product(*option_lists)) if option_lists else [()]

    rows: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for config in products_list:
        pid = str(config["id"])
        base_design = report["inputs"]["products"][pid]
        base_attrs = base_attributes.get(pid, {})
        for combo in combos:
            design = deepcopy(base_design)
            attrs = deepcopy(base_attrs)
            _apply_mode_mix(design, config, mode_mix, weight_field, weight_total)

            applied_deltas: dict[str, float] = {}
            incompat_reasons: list[dict[str, Any]] = []
            for axis, option in zip(upgrade_axes, combo):
                if pid in (option.get("incompatible_products") or ()):
                    incompat_reasons.append(
                        {
                            "code": "TRADE-INCOMPAT-OPTION",
                            "category": "configuration",
                            "scope": f"axis:{axis['id']}/option:{option['id']}",
                            "message": f"Option '{option['id']}' on axis '{axis['id']}' is incompatible with '{pid}'.",
                            "source_ids": [pid, str(axis["id"]), str(option["id"])],
                        }
                    )
                _apply_deltas(design, attrs, option["deltas"], legacy_v1=legacy_v1)
                for dpath, damt in option["deltas"].items():
                    applied_deltas[dpath] = applied_deltas.get(dpath, 0.0) + float(damt)

            # Build canonical order-invariant stable key
            axis_pairs = sorted((str(ax["id"]), str(opt["id"])) for ax, opt in zip(upgrade_axes, combo))
            stable_key = pid + ("::" + "|".join(f"{aid}={oid}" for aid, oid in axis_pairs) if axis_pairs else "")
            require(stable_key not in seen_keys, f"duplicate candidate key: {stable_key}")
            seen_keys.add(stable_key)

            result = budgets.compare(config, design, model=budget_model)

            issues: list[str] = []
            exclusion_reasons: list[dict[str, Any]] = list(incompat_reasons)
            for inc in incompat_reasons:
                issues.append(inc["message"])

            binding_margins: dict[str, dict[str, Any]] = {}
            tightest_margin: dict[str, Any] | None = None
            for k, c in sorted(result["checks"].items()):
                mdef = metric_defs.get(k, {})
                m_entry = {
                    "metric": k,
                    "value": c["value"],
                    "limit": c["limit"],
                    "margin": c["margin"],
                    "status": c["status"],
                    "unit": str(mdef.get("unit") or ""),
                    "direction": str(mdef.get("direction") or "min"),
                }
                binding_margins[k] = m_entry
                if c["margin"] is not None:
                    if tightest_margin is None or float(c["margin"]) < float(tightest_margin["margin"]):
                        tightest_margin = m_entry
                if c["status"] != "within":
                    issues.append(k + " " + c["status"])
                    exclusion_reasons.append(
                        {
                            "code": "TRADE-BUDGET-UNKNOWN" if c["status"] == "unknown" else "TRADE-BUDGET-OVER",
                            "category": "indeterminate" if c["status"] == "unknown" else "hard_budget",
                            "scope": f"metric:{k}",
                            "message": (
                                f"Metric '{k}' is {c['status']}"
                                + (
                                    f" ({c['value']} vs limit {c['limit']}, margin {c['margin']})"
                                    if c["value"] is not None and c["limit"] is not None
                                    else ""
                                )
                                + "."
                            ),
                            "source_ids": [k, *req_map.get(k, [])],
                        }
                    )

            for blk in (scoped_blocks or {}).get(pid, ()):
                exclusion_reasons.append(dict(blk))
                issues.append(str(blk["message"]))

            values: dict[str, Any] = {}
            scores: dict[str, float | None] = {}
            for cname, cdef in score_criteria.items():
                val = _extract_value(cdef["source"], result, design, attrs, config, legacy_v1=legacy_v1)
                values[cname] = val
                if val is None:
                    scores[cname] = None
                    if not cdef["source"].startswith("metric:"):
                        issues.append(f"{cname} unknown")
                        exclusion_reasons.append(
                            {
                                "code": "TRADE-CRITERION-UNKNOWN",
                                "category": "indeterminate",
                                "scope": f"criterion:{cname}",
                                "message": f"Criterion '{cname}' value is unknown.",
                                "source_ids": [cname],
                            }
                        )
                else:
                    scores[cname] = _score(float(val), cdef["bounds"], cdef["direction"])

            cats = {r["category"] for r in exclusion_reasons}
            if not exclusion_reasons:
                elig_status = "eligible"
            elif "boundary_contract" in cats or "stale_evidence" in cats or "external_validation" in cats:
                elig_status = "blocked"
            elif "indeterminate" in cats or "reconciliation_disagreement" in cats:
                elig_status = "indeterminate"
            else:
                elig_status = "infeasible"

            cand_id = " / ".join([pid, *(opt["id"] for opt in combo)])
            row: dict[str, Any] = {
                "id": cand_id,
                "key": stable_key,
                "product": pid,
                "providers": list(config.get("providers", [])),
                "default": config.get("default"),
                "feasible": elig_status == "eligible",
                "eligibility_status": elig_status,
                "values": values,
                "scores": scores,
                "issues": issues,
                "exclusion_reasons": exclusion_reasons,
                "binding_margins": binding_margins,
                "tightest_margin": tightest_margin,
                "base_inputs": deepcopy(base_design),
                "applied_deltas": dict(sorted(applied_deltas.items())),
                "inputs": design,
                "budget": result,
                "configuration_digest": config["configuration_digest"],
            }
            if not legacy_v1:
                row["attributes"] = attrs
                row["upgrades"] = {axis["id"]: opt["id"] for axis, opt in zip(upgrade_axes, combo)}
            rows.append(row)

    return rows


def compute_pareto(
    candidates: list[dict[str, Any]],
    score_criteria: dict[str, dict[str, Any]],
    *,
    pareto_criteria: list[str] | None = None,
    eligible_ids: set[str] | None = None,
    excluded_map: dict[str, list[str]] | None = None,
    budget_model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute exact Pareto non-dominance strictly over eligible/feasible candidates (F2).

    A candidate ``A`` dominates ``B`` iff ``A`` is at least as good as ``B`` on
    every selected criterion (within ``PARETO_TOL``) and strictly better on at
    least one criterion. Infeasible/excluded candidates never appear on the
    frontier or in the dominated set.
    """
    selected = list(pareto_criteria) if pareto_criteria else sorted(score_criteria.keys())
    for cname in selected:
        require(cname in score_criteria, f"unknown pareto criterion: {cname}")

    directions = {cname: str(score_criteria[cname]["direction"]) for cname in selected}
    units = {cname: _criterion_unit(score_criteria[cname], budget_model) for cname in selected}

    eligible_rows: list[dict[str, Any]] = []
    excluded: dict[str, list[str]] = dict(excluded_map or {})
    for row in sorted(candidates, key=lambda r: r["id"]):
        cid = str(row["id"])
        if eligible_ids is not None and cid not in eligible_ids:
            excluded.setdefault(cid, list(row["issues"]) or ["excluded by profile constraints"])
            continue
        if not row.get("feasible", not row.get("issues")):
            excluded.setdefault(cid, list(row["issues"]) or ["infeasible"])
            continue
        if any(row["values"].get(k) is None for k in selected):
            excluded.setdefault(cid, ["missing Pareto criterion value"])
            continue
        eligible_rows.append(row)

    def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
        strictly_better = False
        for k in selected:
            va = float(a["values"][k])
            vb = float(b["values"][k])
            if directions[k] == "min":
                if va > vb + PARETO_TOL:
                    return False
                if va < vb - PARETO_TOL:
                    strictly_better = True
            else:
                if va < vb - PARETO_TOL:
                    return False
                if va > vb + PARETO_TOL:
                    strictly_better = True
        return strictly_better

    frontier: list[dict[str, Any]] = []
    dominated: list[dict[str, Any]] = []
    for row in eligible_rows:
        dominators = sorted(
            str(other["id"])
            for other in eligible_rows
            if other["id"] != row["id"] and _dominates(other, row)
        )
        entry = {
            "id": row["id"],
            "key": row["key"],
            "product": row["product"],
            "values": {k: row["values"][k] for k in selected},
        }
        if dominators:
            dominated.append({**entry, "dominated_by": dominators})
        else:
            frontier.append(entry)

    return {
        "criteria": selected,
        "directions": directions,
        "units": units,
        "dominance_rule": (
            "Candidate A dominates B iff A is at least as good as B on every selected criterion "
            f"(tolerance {PARETO_TOL:g}) and strictly better on at least one criterion. "
            "Only feasible, eligible candidates are evaluated."
        ),
        "frontier": frontier,
        "frontier_ids": [f["id"] for f in frontier],
        "dominated": dominated,
        "excluded": dict(sorted(excluded.items())),
    }


def _rank_profile(
    rows: list[dict[str, Any]],
    profile: dict[str, Any],
    score_criteria: dict[str, dict[str, Any]],
    known_providers: set[str],
    *,
    legacy_v1: bool,
    pareto_criteria: list[str] | None = None,
    budget_model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    weights = profile["weights"]
    require(
        set(weights) == set(score_criteria)
        and all(number(v) and v <= 100 for v in weights.values())
        and sum(weights.values()) > 0,
        "invalid preference weights",
    )
    required = profile.get("required_providers", [])
    require(isinstance(required, list) and set(required) <= known_providers, "unknown required provider")

    ceilings = profile.get("ceilings", {})
    floors = profile.get("floors", {})
    for cname, cap in ceilings.items():
        require(cname in score_criteria, f"unknown ceiling criterion: {cname}")
        require(cap is None or number(cap), f"invalid ceiling for {cname}")
    for cname, flr in floors.items():
        require(cname in score_criteria, f"unknown floor criterion: {cname}")
        require(flr is None or number(flr), f"invalid floor for {cname}")

    eligible: dict[str, Any] = {}
    eligible_rows_map: dict[str, dict[str, Any]] = {}
    excluded: dict[str, list[str]] = {}
    exclusion_details: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        reasons = list(row["issues"])
        details = [dict(d) for d in row.get("exclusion_reasons", [])]
        if not set(required) <= set(row["providers"]):
            reasons.append("missing required provider")
            details.append(
                {
                    "code": "TRADE-MISSING-PROVIDER",
                    "category": "profile_constraint",
                    "scope": "profile",
                    "message": f"Missing required provider(s): {', '.join(sorted(set(required) - set(row['providers'])))}.",
                    "source_ids": sorted(set(required) - set(row["providers"])),
                }
            )
        for cname, cap in sorted(ceilings.items()):
            val = row["values"].get(cname)
            if cap is not None and val is not None and val > cap:
                msg = "above cost ceiling" if (legacy_v1 and cname == "cost") else f"above {cname} ceiling"
                reasons.append(msg)
                details.append(
                    {
                        "code": "TRADE-CEILING",
                        "category": "profile_constraint",
                        "scope": f"ceiling:{cname}",
                        "message": f"{cname} ({val}) exceeds ceiling ({cap}).",
                        "source_ids": [cname],
                    }
                )
        for cname, flr in sorted(floors.items()):
            val = row["values"].get(cname)
            if flr is not None and val is not None and val < flr:
                msg = f"below {cname} floor"
                reasons.append(msg)
                details.append(
                    {
                        "code": "TRADE-FLOOR",
                        "category": "profile_constraint",
                        "scope": f"floor:{cname}",
                        "message": f"{cname} ({val}) is below floor ({flr}).",
                        "source_ids": [cname],
                    }
                )
        if reasons:
            excluded[row["id"]] = reasons
            exclusion_details[row["id"]] = details
        else:
            eligible[row["id"]] = {"scores": {k: {"value": v} for k, v in row["scores"].items()}}
            eligible_rows_map[row["id"]] = row

    profile_pareto = compute_pareto(
        rows,
        score_criteria,
        pareto_criteria=pareto_criteria,
        eligible_ids=set(eligible.keys()),
        excluded_map=excluded,
        budget_model=budget_model,
    )

    if not eligible:
        return {
            "status": "no_feasible_option",
            "eligible_count": 0,
            "excluded_count": len(excluded),
            "tie_detected": False,
            "excluded": excluded,
            "exclusion_details": exclusion_details,
            "leading_candidates": [],
            "rankings": [],
            "criterion_breakdowns": {},
            "pareto": profile_pareto,
            "sensitivity": [],
        }

    total = sum(Decimal(str(v)) for v in weights.values())
    normalized = {k: Decimal(str(v)) / total for k, v in weights.items()}
    result = specifications.weighted_ranking(normalized, eligible)
    # Guarantee deterministic tie ordering on leading_candidates & rankings
    leaders = sorted(str(x) for x in result.get("leading_candidates", []))
    rankings_list = sorted(
        result.get("rankings", []),
        key=lambda r: (-float(r["score"]), str(r["alternative_id"])),
    )

    breakdowns: dict[str, dict[str, Any]] = {}
    for cid, row in sorted(eligible_rows_map.items()):
        c_map: dict[str, Any] = {}
        for cname, cdef in sorted(score_criteria.items()):
            norm_w = float(normalized[cname])
            n_score = float(row["scores"][cname])
            c_map[cname] = {
                "value": row["values"][cname],
                "unit": _criterion_unit(cdef, budget_model),
                "direction": cdef["direction"],
                "bounds": list(cdef["bounds"]),
                "normalized_score": n_score,
                "weight": float(weights[cname]),
                "normalized_weight": round(norm_w, 10),
                "weighted_contribution": round(n_score * norm_w, 10),
            }
        breakdowns[cid] = c_map

    return {
        "status": "draft",
        "eligible_count": len(eligible),
        "excluded_count": len(excluded),
        "tie_detected": len(leaders) > 1,
        "excluded": excluded,
        "exclusion_details": exclusion_details,
        **result,
        "leading_candidates": leaders,
        "rankings": rankings_list,
        "criterion_breakdowns": breakdowns,
        "pareto": profile_pareto,
    }


def _adapt_v1(spec: dict[str, Any], family: dict[str, Any]) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any] | None,
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    require(
        spec["enhanced_pct"] is None or (number(spec["enhanced_pct"]) and spec["enhanced_pct"] <= 100),
        "invalid listening mix",
    )
    require(set(spec["unit_cost"]) == {p["id"] for p in family["products"]}, "unknown or missing products")
    for cost in spec["unit_cost"].values():
        require(cost is None or number(cost), "invalid unit cost")
    require(set(spec["bounds"]) == set(KEYS), "missing score ranges")
    for bounds in spec["bounds"].values():
        require(len(bounds) == 2 and all(number(v) for v in bounds) and bounds[0] < bounds[1], "invalid score range")
    for key in ("energy_options", "ram_options"):
        options = spec[key]
        require(bool(options) and len({o["id"] for o in options}) == len(options), "missing or duplicate options")
        for o in options:
            require(
                isinstance(o["id"], str)
                and bool(o["id"].strip())
                and "/" not in o["id"]
                and number(o["cost"])
                and number(o["add"]),
                "invalid upgrade",
            )
    require(bool(spec["profiles"]), "no priority profiles")

    base_attributes = {pid: {"cost": cost} for pid, cost in spec["unit_cost"].items()}
    mode_mix = {"base_mode": "Everyday", "enhanced_pct": spec["enhanced_pct"]}
    upgrade_axes = [
        {
            "id": "energy",
            "label": "Energy",
            "options": [
                {"id": o["id"], "deltas": {"fields.usable_mwh": o["add"], "attributes.cost": o["cost"]}}
                for o in spec["energy_options"]
            ],
        },
        {
            "id": "ram",
            "label": "RAM",
            "options": [
                {"id": o["id"], "deltas": {"limits.ram_kib": o["add"], "attributes.cost": o["cost"]}}
                for o in spec["ram_options"]
            ],
        },
    ]
    score_criteria = {
        "cost": {"source": "attribute:cost", "direction": "min", "bounds": spec["bounds"]["cost"]},
        "runtime_h": {"source": "metric:runtime_h", "direction": "max", "bounds": spec["bounds"]["runtime_h"]},
        "ram_kib": {"source": "metric:ram_kib", "direction": "min", "bounds": spec["bounds"]["ram_kib"]},
        "latency_ms": {"source": "metric:latency_ms", "direction": "min", "bounds": spec["bounds"]["latency_ms"]},
        "providers": {"source": "product:provider_count", "direction": "max", "bounds": spec["bounds"]["providers"]},
    }
    profiles = {}
    for pname, prof in spec["profiles"].items():
        profiles[pname] = {
            "weights": prof["weights"],
            "required_providers": prof["required"],
            "ceilings": {"cost": prof["cost_cap"]} if prof["cost_cap"] is not None else {},
            "floors": {},
        }
    return base_attributes, mode_mix, upgrade_axes, score_criteria, profiles


def _validate_v2(spec: dict[str, Any], family: dict[str, Any]) -> tuple[
    dict[str, dict[str, Any]],
    Any,
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    errors = evidence.schema_errors(spec, "trade-options")
    require(not errors, "; ".join(errors))

    product_ids = {p["id"] for p in family["products"]}
    base_attributes = spec.get("base_attributes", {})
    if base_attributes:
        require(set(base_attributes) == product_ids, "base_attributes must match product IDs")
        for attrs in base_attributes.values():
            for val in attrs.values():
                require(val is None or number(val), "invalid base attribute value")

    upgrade_axes = spec.get("upgrade_axes", [])
    seen_axes: set[str] = set()
    for axis in upgrade_axes:
        aid = axis["id"]
        require(aid not in seen_axes and bool(aid.strip()), "duplicate or empty upgrade axis")
        seen_axes.add(aid)
        opts = axis["options"]
        require(len({o["id"] for o in opts}) == len(opts), f"duplicate option in axis {aid}")
        for o in opts:
            require(bool(o["id"].strip()) and "/" not in o["id"], f"invalid option id in axis {aid}")
            for val in o["deltas"].values():
                require(type(val) in (int, float) and math.isfinite(val), f"invalid delta in axis {aid}")
            for bad_p in o.get("incompatible_products") or ():
                require(bad_p in product_ids, f"unknown incompatible_products entry '{bad_p}' in axis {aid}")

    score_criteria = spec["score_criteria"]
    for cname, cdef in score_criteria.items():
        bounds = cdef["bounds"]
        require(
            len(bounds) == 2 and all(number(v) for v in bounds) and bounds[0] < bounds[1],
            f"invalid score range for {cname}",
        )

    return base_attributes, spec.get("mode_mix"), upgrade_axes, score_criteria, spec["profiles"]


def _sample_grid(start: float, stop: float, step: float) -> list[float]:
    require(
        all(type(v) in (int, float) and math.isfinite(v) for v in (start, stop, step)),
        "sweep start, stop, and step must be finite numbers",
    )
    require(step > 0 and stop >= start, "sweep requires step > 0 and stop >= start")
    d_start = Decimal(str(start))
    d_stop = Decimal(str(stop))
    d_step = Decimal(str(step))
    vals: list[float] = []
    cur = d_start
    while cur <= d_stop + Decimal("1e-12"):
        vals.append(float(cur))
        require(len(vals) <= SWEEP_MAX_STEPS, f"sweep exceeds maximum {SWEEP_MAX_STEPS} sample steps")
        cur += d_step
    return vals


def run_sensitivity_sweep(
    spec: dict[str, Any],
    family: dict[str, Any],
    report: dict[str, Any],
    sweep_spec: dict[str, Any],
    *,
    federated_report: dict[str, Any] | None = None,
    external_validation: dict[str, Any] | None = None,
    require_external_validation: bool = False,
) -> dict[str, Any]:
    """Run one deterministic, bounded one-at-a-time sensitivity sweep (F3).

    Supported ``kind`` values:
    - ``"mode_share"``: sweeps ``mode`` share while conserving ``weight_total`` against ``base_mode``.
    - ``"mode_field"``: sweeps ``field`` inside ``mode`` (e.g. ``latency_ms``, ``scratch_kib``).
    - ``"product_field"``: sweeps a product-level field (e.g. ``usable_mwh``, ``resident_kib``).
    """
    sweep_id = str(sweep_spec.get("id") or "").strip()
    require(bool(sweep_id), "sweep requires non-empty id")
    kind = str(sweep_spec.get("kind") or "")
    require(kind in ("mode_share", "mode_field", "product_field"), f"unsupported sweep kind: {kind}")

    grid = _sample_grid(float(sweep_spec["start"]), float(sweep_spec["stop"]), float(sweep_spec["step"]))
    target_products = set(sweep_spec.get("products") or [p["id"] for p in family["products"]])
    unknown_p = target_products - {p["id"] for p in family["products"]}
    require(not unknown_p, f"unknown sweep target products: {', '.join(sorted(unknown_p))}")

    profile_name = str(sweep_spec.get("profile") or sorted(spec["profiles"].keys())[0])
    require(profile_name in spec["profiles"], f"unknown sweep profile: {profile_name}")

    budget_model = report.get("model")
    active_model = budgets.HEARING_AID_V1_MODEL if budget_model is None else budget_model
    weight_field = active_model.get("weight_field")
    weight_total = float(active_model.get("weight_total", 100))
    legacy_v1 = spec.get("schema_version") == 1
    req_map = dict(spec.get("metric_requirements") or {})

    samples: list[dict[str, Any]] = []
    first_infeasible: dict[str, dict[str, Any]] = {}
    first_feasible: dict[str, dict[str, Any]] = {}
    prev_feasible: dict[str, tuple[bool, float]] = {}
    winner_changes: list[dict[str, Any]] = []
    prev_leaders: list[str] | None = None

    for val in grid:
        mod_budget_inputs = deepcopy(report["inputs"])
        mod_trade_spec = deepcopy(spec)
        # Strip nested sweeps when evaluating individual sweep points to prevent recursion
        mod_trade_spec.pop("sweeps", None)

        if kind == "mode_share":
            require(weight_field is not None, "mode_share sweep requires a budget model with weight_field")
            mode_name = str(sweep_spec.get("mode") or "")
            base_mode = str(sweep_spec.get("base_mode") or "Everyday")
            require(bool(mode_name) and base_mode != mode_name, "mode_share sweep requires distinct mode and base_mode")
            require(0.0 <= val <= weight_total, f"mode_share sample {val} out of range [0, {weight_total:g}]")
            # Clear fixed trade mode_mix so per-product swept shares take effect cleanly
            if legacy_v1:
                mod_trade_spec["enhanced_pct"] = None
            else:
                mod_trade_spec["mode_mix"] = None
            for pid in sorted(target_products):
                p_modes = mod_budget_inputs["products"][pid]["modes"]
                if mode_name in p_modes and base_mode in p_modes:
                    for mk, mdata in p_modes.items():
                        mdata[weight_field] = (
                            val if mk == mode_name else (weight_total - val if mk == base_mode else 0.0)
                        )
        elif kind == "mode_field":
            mode_name = str(sweep_spec.get("mode") or "")
            field_name = str(sweep_spec.get("field") or "")
            require(bool(mode_name) and bool(field_name), "mode_field sweep requires mode and field")
            for pid in sorted(target_products):
                p_modes = mod_budget_inputs["products"][pid]["modes"]
                if mode_name in p_modes:
                    require(field_name in p_modes[mode_name], f"unknown mode field '{field_name}' for {pid}/{mode_name}")
                    p_modes[mode_name][field_name] = val
        elif kind == "product_field":
            field_name = str(sweep_spec.get("field") or "")
            require(bool(field_name), "product_field sweep requires field")
            for pid in sorted(target_products):
                p_entry = mod_budget_inputs["products"][pid]
                if legacy_v1:
                    require(field_name in p_entry, f"unknown product field '{field_name}' for {pid}")
                    p_entry[field_name] = val
                else:
                    require(field_name in p_entry.get("fields", {}), f"unknown product field '{field_name}' for {pid}")
                    p_entry["fields"][field_name] = val

        sample_budget = budgets.evaluate(mod_budget_inputs, family)
        mod_trade_spec["budget_digest"] = sample_budget["study_digest"]
        sample_trade = evaluate(
            mod_trade_spec,
            family,
            sample_budget,
            federated_report=federated_report,
            external_validation=external_validation,
            require_external_validation=require_external_validation,
        )
        prof_res = sample_trade["profiles"][profile_name]
        leaders = list(prof_res["leading_candidates"])

        if prev_leaders is not None and leaders != prev_leaders:
            winner_changes.append(
                {
                    "at_value": val,
                    "unit": str(sweep_spec.get("unit") or ""),
                    "threshold_kind": "sampled",
                    "previous_leaders": prev_leaders,
                    "new_leaders": leaders,
                }
            )
        prev_leaders = leaders

        cand_summaries: dict[str, dict[str, Any]] = {}
        sample_reqs: set[str] = set()
        for row in sample_trade["candidates"]:
            cid = str(row["id"])
            is_excl = cid in prof_res["excluded"]
            is_feas = not is_excl
            reasons = list(prof_res["excluded"].get(cid, []))
            affected_reqs: set[str] = set()
            for rdet in prof_res["exclusion_details"].get(cid, []):
                for sid in rdet.get("source_ids") or ():
                    if sid in req_map:
                        affected_reqs.update(req_map[sid])
                    elif str(sid).startswith("REQ-"):
                        affected_reqs.add(str(sid))
            sample_reqs.update(affected_reqs)
            cand_summaries[cid] = {
                "product": row["product"],
                "eligible": is_feas,
                "values": dict(row["values"]),
                "reasons": reasons,
                "affected_requirements": sorted(affected_reqs),
            }
            if cid in prev_feasible:
                was_feas, prev_val = prev_feasible[cid]
                if was_feas and not is_feas and cid not in first_infeasible:
                    first_infeasible[cid] = {
                        "sample_value": val,
                        "last_feasible_value": prev_val,
                        "unit": str(sweep_spec.get("unit") or ""),
                        "threshold_kind": "sampled",
                        "reasons": reasons,
                        "affected_requirements": sorted(affected_reqs),
                    }
                elif not was_feas and is_feas and cid not in first_feasible:
                    first_feasible[cid] = {
                        "sample_value": val,
                        "last_infeasible_value": prev_val,
                        "unit": str(sweep_spec.get("unit") or ""),
                        "threshold_kind": "sampled",
                    }
            prev_feasible[cid] = (is_feas, val)

        samples.append(
            {
                "sample_value": val,
                "unit": str(sweep_spec.get("unit") or ""),
                "eligible_count": prof_res["eligible_count"],
                "leading_candidates": leaders,
                "affected_requirements": sorted(sample_reqs),
                "candidates": cand_summaries,
            }
        )

    return {
        "id": sweep_id,
        "label": str(sweep_spec.get("label") or sweep_id),
        "kind": kind,
        "mode": sweep_spec.get("mode"),
        "base_mode": sweep_spec.get("base_mode"),
        "field": sweep_spec.get("field"),
        "products": sorted(target_products),
        "profile": profile_name,
        "range": {"start": float(sweep_spec["start"]), "stop": float(sweep_spec["stop"]), "step": float(sweep_spec["step"])},
        "unit": str(sweep_spec.get("unit") or ""),
        "source": str(sweep_spec.get("source") or "synthetic_sweep_definition"),
        "threshold_kind": "sampled",
        "samples": samples,
        "first_infeasible_points": dict(sorted(first_infeasible.items())),
        "first_feasible_points": dict(sorted(first_feasible.items())),
        "winner_changes": winner_changes,
    }


def _canonical_replay_payload(
    *,
    family_digest: str,
    budget_digest: str,
    rows: list[dict[str, Any]],
    score_criteria: dict[str, dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    pareto_criteria: list[str],
    evidence_meta: dict[str, Any],
    sweep_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build an order-invariant canonical payload for ``replay_digest`` (F3b)."""
    return {
        "schema_version": 2,
        "family_digest": family_digest,
        "budget_digest": budget_digest,
        "candidates": [
            {
                "key": r["key"],
                "product": r["product"],
                "configuration_digest": r["configuration_digest"],
                "applied_deltas": r["applied_deltas"],
                "inputs": r["inputs"],
                "values": r["values"],
            }
            for r in sorted(rows, key=lambda x: x["key"])
        ],
        "score_criteria": dict(sorted(score_criteria.items())),
        "profiles": dict(sorted(profiles.items())),
        "pareto_criteria": list(pareto_criteria),
        "evidence_meta": evidence_meta,
        "sweeps": sorted(sweep_specs, key=lambda s: str(s.get("id") or "")),
    }


def evaluate(
    spec: dict[str, Any],
    family: dict[str, Any],
    report: dict[str, Any],
    *,
    federated_report: dict[str, Any] | None = None,
    external_validation: dict[str, Any] | None = None,
    require_external_validation: bool = False,
    sweeps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate a v1 (legacy Hearing Aid) or v2 (domain-agnostic parametric) constraint-aware trade study."""
    version = spec.get("schema_version")
    require(version in (1, 2), "unsupported trade study schema_version")
    require(spec.get("budget_digest") == report["study_digest"], "stale budget revision")
    require(isinstance(spec.get("basis"), str) and bool(spec["basis"].strip()), "describe assumptions")

    legacy_v1 = version == 1
    if legacy_v1:
        base_attributes, mode_mix, upgrade_axes, score_criteria, profiles = _adapt_v1(spec, family)
    else:
        base_attributes, mode_mix, upgrade_axes, score_criteria, profiles = _validate_v2(spec, family)

    budget_model = report.get("model")
    pareto_criteria = list(spec.get("pareto_criteria") or sorted(score_criteria.keys()))
    metric_requirements = dict(spec.get("metric_requirements") or {})
    scoped_blocks, evidence_meta = _derive_scoped_evidence_blocks(
        family,
        federated_report,
        external_validation,
        require_external_validation=require_external_validation,
    )

    rows = _generate_candidates(
        family,
        report,
        base_attributes,
        mode_mix,
        upgrade_axes,
        score_criteria,
        legacy_v1=legacy_v1,
        scoped_blocks=scoped_blocks,
        metric_requirements=metric_requirements,
    )
    known_providers = set(family.get("providers", {}).keys())
    ranked = {
        name: _rank_profile(
            rows,
            prof,
            score_criteria,
            known_providers,
            legacy_v1=legacy_v1,
            pareto_criteria=pareto_criteria,
            budget_model=budget_model,
        )
        for name, prof in sorted(profiles.items())
    }
    global_pareto = compute_pareto(
        rows,
        score_criteria,
        pareto_criteria=pareto_criteria,
        budget_model=budget_model,
    )
    global_pareto["profile_weighted_winners"] = {
        pname: {
            "leading_candidates": list(pdata["leading_candidates"]),
            "on_profile_pareto_frontier": all(
                c in pdata["pareto"]["frontier_ids"] for c in pdata["leading_candidates"]
            ),
            "on_pareto_frontier": all(c in global_pareto["frontier_ids"] for c in pdata["leading_candidates"]),
        }
        for pname, pdata in ranked.items()
    }

    all_sweep_specs = list(spec.get("sweeps") or []) + list(sweeps or [])
    sweep_results = [
        run_sensitivity_sweep(
            spec,
            family,
            report,
            sw,
            federated_report=federated_report,
            external_validation=external_validation,
            require_external_validation=require_external_validation,
        )
        for sw in all_sweep_specs
    ]

    replay_digest = evidence.digest(
        _canonical_replay_payload(
            family_digest=str(report["inputs"]["family_digest"]),
            budget_digest=str(report["study_digest"]),
            rows=rows,
            score_criteria=score_criteria,
            profiles=profiles,
            pareto_criteria=pareto_criteria,
            evidence_meta=evidence_meta,
            sweep_specs=all_sweep_specs,
        )
    )

    method = (
        "Exclude failed or unknown limits and missing costs. Normalize preferences linearly within fixed bounds. "
        "Lower cost, RAM use and latency are better. Higher runtime and provider count are better."
        if legacy_v1
        else "Exclude candidates with exceeded or unknown budget limits, missing criterion values, violated hard "
        "profile constraints, or scoped federated/external evidence blocks BEFORE scoring and Pareto evaluation. "
        "Normalize preferences linearly in [0, 100] within declared bounds respecting each criterion direction."
    )
    return {
        "inputs": spec,
        "study_digest": evidence.digest(spec),
        "replay_digest": replay_digest,
        "family_digest": report["inputs"]["family_digest"],
        "budget_digest": report["study_digest"],
        "evidence_status": evidence_meta,
        "candidates": rows,
        "profiles": ranked,
        "pareto": global_pareto,
        "sensitivity_sweeps": sweep_results,
        "approved_for_decision": False,
        "decision_updated": False,
        "method": method,
    }


def format_markdown(trade_report: dict[str, Any]) -> str:
    """Render a readable Markdown decision-support summary from a trade study result (F3)."""
    lines: list[str] = [
        "# Constraint-Aware Variant Trade Study",
        "",
        f"- **Basis:** {trade_report['inputs']['basis']}",
        f"- **Replay digest:** `{trade_report.get('replay_digest', '')}`",
        f"- **Budget digest:** `{trade_report.get('budget_digest', '')}`",
        f"- **Federated status:** `{trade_report.get('evidence_status', {}).get('federated_status', 'not_provided')}`",
        f"- **External validation:** `{trade_report.get('evidence_status', {}).get('external_validation_status', 'not_run')}`",
        "- **Decision approval:** `pending` (draft only; no automatic baseline promotion)",
        "",
        "## Profile Recommendations (Hard-Constraint Filtered)",
        "",
        "| Profile | Status | Eligible | Leading Candidates | On Pareto Frontier |",
        "| :--- | :--- | ---: | :--- | :---: |",
    ]
    pw = (trade_report.get("pareto") or {}).get("profile_weighted_winners") or {}
    for pname, pdata in trade_report.get("profiles", {}).items():
        leaders = ", ".join(pdata.get("leading_candidates") or []) or "None (no feasible option)"
        on_pf = "Yes" if (pdata.get("leading_candidates") and pw.get(pname, {}).get("on_pareto_frontier")) else "—"
        lines.append(
            f"| {pname} | `{pdata['status']}` | {pdata.get('eligible_count', 0)}/{len(trade_report.get('candidates', []))} "
            f"| {leaders} | {on_pf} |"
        )

    pareto = trade_report.get("pareto") or {}
    lines.extend(["", "## Pareto Frontier (Eligible Candidates Only)", ""])
    crit = pareto.get("criteria") or []
    if pareto.get("frontier"):
        header = "| Candidate | " + " | ".join(f"{c} ({pareto['directions'][c]})" for c in crit) + " |"
        sep = "| :--- | " + " | ".join("---:" for _ in crit) + " |"
        lines.extend([header, sep])
        for row in pareto["frontier"]:
            vals = " | ".join(f"{row['values'][c]:.4g}" for c in crit)
            lines.append(f"| {row['id']} | {vals} |")
    else:
        lines.append("_No feasible candidates on the Pareto frontier._")

    if pareto.get("excluded"):
        lines.extend(["", "## Excluded Candidates & Reasons", ""])
        for cid, reasons in sorted(pareto["excluded"].items()):
            lines.append(f"- **{cid}:** {'; '.join(reasons)}")

    sweeps = trade_report.get("sensitivity_sweeps") or []
    if sweeps:
        lines.extend(["", "## Deterministic Sensitivity Sweeps", ""])
        for sw in sweeps:
            lines.append(
                f"### {sw['label']} (`{sw['kind']}`, {sw['range']['start']}..{sw['range']['stop']} step {sw['range']['step']} {sw['unit']}, `{sw['threshold_kind']}`)"
            )
            if sw.get("first_infeasible_points"):
                for cid, info in sw["first_infeasible_points"].items():
                    lines.append(
                        f"- **First infeasible ({cid}):** at `{info['sample_value']} {info['unit']}` "
                        f"(last feasible `{info['last_feasible_value']} {info['unit']}`, `{info['threshold_kind']}`) — {'; '.join(info['reasons'])}"
                    )
            if sw.get("winner_changes"):
                for wc in sw["winner_changes"]:
                    lines.append(
                        f"- **Winner change at `{wc['at_value']} {wc['unit']}`:** "
                        f"{', '.join(wc['previous_leaders']) or 'None'} -> {', '.join(wc['new_leaders']) or 'None'}"
                    )
            lines.append("")

    return "\n".join(lines) + "\n"
