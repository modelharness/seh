"""Schema-driven parametric variant trade-off evaluation.

Supports domain-agnostic ``schema_version: 2`` studies (validated against
``schemas/trade-options.schema.json``) with arbitrary upgrade axes, scoring
criteria, mode mixes, and ceiling/floor constraints, as well as backward-
compatible ``schema_version: 1`` Hearing-Aid studies compiled through the same
parametric engine.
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


def _apply_mode_mix(
    design: dict[str, Any],
    config: dict[str, Any],
    mode_mix: Any,
    weight_field: str | None,
    weight_total: float,
) -> None:
    if mode_mix is None or weight_field is None:
        return
    if "base_mode" in mode_mix and "enhanced_pct" in mode_mix:
        enhanced = mode_mix["enhanced_pct"]
        if enhanced is None:
            return
        base_mode = mode_mix["base_mode"]
        default_mode = config.get("default")
        for key, mode in design["modes"].items():
            mode[weight_field] = (
                weight_total - enhanced
                if key == base_mode
                else enhanced
                if key == default_mode
                else 0
            )
    else:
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


def _generate_candidates(
    family: dict[str, Any],
    report: dict[str, Any],
    base_attributes: dict[str, dict[str, Any]],
    mode_mix: Any,
    upgrade_axes: list[dict[str, Any]],
    score_criteria: dict[str, dict[str, Any]],
    *,
    legacy_v1: bool,
) -> list[dict[str, Any]]:
    budget_model = report.get("model")
    weight_field = (
        budgets.HEARING_AID_V1_MODEL["weight_field"]
        if budget_model is None
        else budget_model.get("weight_field")
    )
    weight_total = float(
        budgets.HEARING_AID_V1_MODEL["weight_total"]
        if budget_model is None
        else budget_model.get("weight_total", 100)
    )
    option_lists = [axis["options"] for axis in upgrade_axes]
    combos = list(product(*option_lists)) if option_lists else [()]

    rows: list[dict[str, Any]] = []
    for config in family["products"]:
        pid = config["id"]
        base_design = report["inputs"]["products"][pid]
        base_attrs = base_attributes.get(pid, {})
        for combo in combos:
            design = deepcopy(base_design)
            attrs = deepcopy(base_attrs)
            _apply_mode_mix(design, config, mode_mix, weight_field, weight_total)
            for option in combo:
                _apply_deltas(design, attrs, option["deltas"], legacy_v1=legacy_v1)

            result = budgets.compare(config, design, model=budget_model)
            issues = [k + " " + c["status"] for k, c in result["checks"].items() if c["status"] != "within"]

            values: dict[str, Any] = {}
            scores: dict[str, float | None] = {}
            for cname, cdef in score_criteria.items():
                val = _extract_value(cdef["source"], result, design, attrs, config, legacy_v1=legacy_v1)
                values[cname] = val
                if val is None:
                    scores[cname] = None
                    if not cdef["source"].startswith("metric:"):
                        issues.append(f"{cname} unknown")
                else:
                    scores[cname] = _score(float(val), cdef["bounds"], cdef["direction"])

            cand_id = " / ".join([pid, *(opt["id"] for opt in combo)])
            row: dict[str, Any] = {
                "id": cand_id,
                "product": pid,
                "providers": config.get("providers", []),
                "default": config.get("default"),
                "values": values,
                "scores": scores,
                "issues": issues,
                "inputs": design,
                "budget": result,
                "configuration_digest": config["configuration_digest"],
            }
            if not legacy_v1:
                row["attributes"] = attrs
                row["upgrades"] = {axis["id"]: opt["id"] for axis, opt in zip(upgrade_axes, combo)}
            rows.append(row)
    return rows


def _rank_profile(
    rows: list[dict[str, Any]],
    profile: dict[str, Any],
    score_criteria: dict[str, dict[str, Any]],
    known_providers: set[str],
    *,
    legacy_v1: bool,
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
    excluded: dict[str, list[str]] = {}
    for row in rows:
        reasons = list(row["issues"])
        if not set(required) <= set(row["providers"]):
            reasons.append("missing required provider")
        for cname, cap in ceilings.items():
            val = row["values"].get(cname)
            if cap is not None and val is not None and val > cap:
                reasons.append("above cost ceiling" if (legacy_v1 and cname == "cost") else f"above {cname} ceiling")
        for cname, flr in floors.items():
            val = row["values"].get(cname)
            if flr is not None and val is not None and val < flr:
                reasons.append(f"below {cname} floor")
        if reasons:
            excluded[row["id"]] = reasons
        else:
            eligible[row["id"]] = {"scores": {k: {"value": v} for k, v in row["scores"].items()}}

    if not eligible:
        return {
            "status": "no_feasible_option",
            "excluded": excluded,
            "leading_candidates": [],
            "rankings": [],
            "sensitivity": [],
        }
    total = sum(Decimal(str(v)) for v in weights.values())
    normalized = {k: Decimal(str(v)) / total for k, v in weights.items()}
    result = specifications.weighted_ranking(normalized, eligible)
    return {"status": "draft", "excluded": excluded, **result}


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

    score_criteria = spec["score_criteria"]
    for cname, cdef in score_criteria.items():
        bounds = cdef["bounds"]
        require(
            len(bounds) == 2 and all(number(v) for v in bounds) and bounds[0] < bounds[1],
            f"invalid score range for {cname}",
        )

    return base_attributes, spec.get("mode_mix"), upgrade_axes, score_criteria, spec["profiles"]


def evaluate(spec: dict[str, Any], family: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a v1 (legacy Hearing Aid) or v2 (domain-agnostic parametric) trade study."""
    version = spec.get("schema_version")
    require(version in (1, 2), "unsupported trade study schema_version")
    require(spec.get("budget_digest") == report["study_digest"], "stale budget revision")
    require(isinstance(spec.get("basis"), str) and bool(spec["basis"].strip()), "describe assumptions")

    legacy_v1 = version == 1
    if legacy_v1:
        base_attributes, mode_mix, upgrade_axes, score_criteria, profiles = _adapt_v1(spec, family)
    else:
        base_attributes, mode_mix, upgrade_axes, score_criteria, profiles = _validate_v2(spec, family)

    rows = _generate_candidates(
        family,
        report,
        base_attributes,
        mode_mix,
        upgrade_axes,
        score_criteria,
        legacy_v1=legacy_v1,
    )
    known_providers = set(family.get("providers", {}).keys())
    ranked = {
        name: _rank_profile(rows, prof, score_criteria, known_providers, legacy_v1=legacy_v1)
        for name, prof in profiles.items()
    }
    method = (
        "Exclude failed or unknown limits and missing costs. Normalize preferences linearly within fixed bounds. "
        "Lower cost, RAM use and latency are better. Higher runtime and provider count are better."
        if legacy_v1
        else "Exclude candidates with exceeded or unknown budget limits, missing criterion values, or violated profile "
        "constraints. Normalize preferences linearly in [0, 100] within declared bounds respecting each criterion direction."
    )
    return {
        "inputs": spec,
        "study_digest": evidence.digest(spec),
        "family_digest": report["inputs"]["family_digest"],
        "candidates": rows,
        "profiles": ranked,
        "approved_for_decision": False,
        "decision_updated": False,
        "method": method,
    }
