"""Schema-driven parametric engineering budgets. No verification credit.

Supports domain-agnostic ``schema_version: 2`` studies (validated against
``schemas/budget-study.schema.json``) as well as backward-compatible
``schema_version: 1`` Hearing-Aid studies compiled through the same engine.
"""
from __future__ import annotations

import math
from typing import Any

from .evidence import digest, schema_errors
from .inspection import InspectionError

# Legacy v1 constants kept for backward compatibility with existing callers/tests.
METRICS: tuple[str, ...] = ("compute_mmac_s", "ram_kib", "latency_ms", "power_mw", "runtime_h")
FIELDS: set[str] = {"compute_mmac_s", "scratch_kib", "latency_ms", "power_mw", "share_pct"}
WEIGHT_TOTAL_ABS_TOL: float = 1e-8

HEARING_AID_V1_MODEL: dict[str, Any] = {
    "name": "hearing_aid_v1",
    "weight_field": "share_pct",
    "weight_total": 100,
    "product_fields": {
        "resident_kib": {"label": "Resident RAM", "unit": "KiB", "positive": False},
        "usable_mwh": {"label": "Usable energy", "unit": "mWh", "positive": True},
    },
    "mode_fields": {
        "share_pct": {"label": "Listening share", "unit": "%", "positive": False, "required": True},
        "compute_mmac_s": {"label": "Compute", "unit": "MMAC/s", "positive": False, "required": False},
        "scratch_kib": {"label": "Scratch RAM", "unit": "KiB", "positive": False, "required": False},
        "latency_ms": {"label": "Latency", "unit": "ms", "positive": False, "required": False},
        "power_mw": {"label": "Power", "unit": "mW", "positive": True, "required": False},
    },
    "metrics": {
        "compute_mmac_s": {
            "label": "Compute",
            "unit": "MMAC/s",
            "direction": "min",
            "positive_limit": True,
            "formula": {"kind": "mode_max", "mode_field": "compute_mmac_s"},
        },
        "ram_kib": {
            "label": "RAM",
            "unit": "KiB",
            "direction": "min",
            "positive_limit": True,
            "formula": {
                "kind": "product_plus_mode_max",
                "product_field": "resident_kib",
                "mode_field": "scratch_kib",
            },
        },
        "latency_ms": {
            "label": "Latency",
            "unit": "ms",
            "direction": "min",
            "positive_limit": True,
            "formula": {"kind": "mode_max", "mode_field": "latency_ms"},
        },
        "power_mw": {
            "label": "Peak power",
            "unit": "mW",
            "direction": "min",
            "positive_limit": True,
            "formula": {"kind": "mode_max", "mode_field": "power_mw"},
        },
        "runtime_h": {
            "label": "Runtime",
            "unit": "h",
            "direction": "max",
            "positive_limit": True,
            "formula": {
                "kind": "ratio_product_to_weighted_mean",
                "product_field": "usable_mwh",
                "mode_field": "power_mw",
            },
        },
    },
}


def require(valid: bool, reason: str) -> None:
    if not valid:
        raise InspectionError("Budgets: " + reason)


def numeric(value: Any, *, positive: bool = False) -> None:
    if value is not None:
        require(
            type(value) in (float, int)
            and math.isfinite(value)
            and 0 <= value <= 1e12
            and (not positive or value > 0),
            "expected a finite non-negative value, positive for limits, power and energy, or null",
        )


def _aggregate_max(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else max(v for v in values if v is not None)


def _aggregate_min(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else min(v for v in values if v is not None)


def _aggregate_sum(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else math.fsum(v for v in values if v is not None)


def validate_model(model: dict[str, Any]) -> dict[str, Any]:
    """Validate internal cross-references of a parametric budget model definition."""
    require(isinstance(model, dict), "model must be an object")
    mode_fields = model.get("mode_fields")
    metrics = model.get("metrics")
    product_fields = model.get("product_fields", {})
    if not isinstance(mode_fields, dict) or not mode_fields:
        raise InspectionError("Budgets: model requires non-empty mode_fields")
    if not isinstance(metrics, dict) or not metrics:
        raise InspectionError("Budgets: model requires non-empty metrics")
    if not isinstance(product_fields, dict):
        raise InspectionError("Budgets: product_fields must be an object")

    weight_field = model.get("weight_field")
    weight_total = model.get("weight_total", 100)
    if weight_field is not None:
        require(weight_field in mode_fields, f"unknown weight_field: {weight_field}")
        numeric(weight_total, positive=True)

    for metric_id, mdef in metrics.items():
        require(mdef.get("direction") in ("min", "max"), f"invalid direction for metric {metric_id}")
        formula = mdef.get("formula")
        require(isinstance(formula, dict) and "kind" in formula, f"missing formula for metric {metric_id}")
        kind = formula["kind"]
        if kind in ("mode_max", "mode_min", "mode_sum", "mode_weighted_mean"):
            require(formula.get("mode_field") in mode_fields, f"unknown mode_field in {metric_id}")
            if kind == "mode_weighted_mean":
                require(weight_field is not None, f"metric {metric_id} requires weight_field")
        elif kind == "product_field":
            require(formula.get("product_field") in product_fields, f"unknown product_field in {metric_id}")
        elif kind in ("product_plus_mode_max", "ratio_product_to_weighted_mean", "ratio_product_to_mode_max"):
            require(formula.get("product_field") in product_fields, f"unknown product_field in {metric_id}")
            require(formula.get("mode_field") in mode_fields, f"unknown mode_field in {metric_id}")
            if kind == "ratio_product_to_weighted_mean":
                require(weight_field is not None, f"metric {metric_id} requires weight_field")
        else:
            raise InspectionError(f"Budgets: unsupported formula kind {kind}")
    return model


def _weighted_mean(
    modes: list[dict[str, Any]],
    mode_field: str,
    weight_field: str,
    weight_total: float,
) -> float | None:
    active = [m for m in modes if m[weight_field]]
    if not active or any(m[mode_field] is None for m in active):
        return None
    return math.fsum(m[mode_field] * m[weight_field] / weight_total for m in active)


def _compute_metric(
    formula: dict[str, Any],
    product_values: dict[str, Any],
    modes: list[dict[str, Any]],
    weight_field: str | None,
    weight_total: float,
    weighted_means: dict[str, float | None],
) -> float | None:
    kind = formula["kind"]
    if kind == "mode_max":
        return _aggregate_max([m[formula["mode_field"]] for m in modes])
    if kind == "mode_min":
        return _aggregate_min([m[formula["mode_field"]] for m in modes])
    if kind == "mode_sum":
        return _aggregate_sum([m[formula["mode_field"]] for m in modes])
    if kind == "mode_weighted_mean":
        assert weight_field is not None
        mf = formula["mode_field"]
        if mf not in weighted_means:
            weighted_means[mf] = _weighted_mean(modes, mf, weight_field, weight_total)
        return weighted_means[mf]
    if kind == "product_field":
        val = product_values[formula["product_field"]]
        return None if val is None else float(val)
    if kind == "product_plus_mode_max":
        base = product_values[formula["product_field"]]
        peak = _aggregate_max([m[formula["mode_field"]] for m in modes])
        return None if base is None or peak is None else base + peak
    if kind == "ratio_product_to_weighted_mean":
        assert weight_field is not None
        mf = formula["mode_field"]
        if mf not in weighted_means:
            weighted_means[mf] = _weighted_mean(modes, mf, weight_field, weight_total)
        denom = weighted_means[mf]
        numer = product_values[formula["product_field"]]
        if not denom or numer is None:
            return None
        ratio = numer / denom
        require(math.isfinite(ratio), "computed ratio out of range")
        return ratio
    if kind == "ratio_product_to_mode_max":
        peak = _aggregate_max([m[formula["mode_field"]] for m in modes])
        numer = product_values[formula["product_field"]]
        if not peak or numer is None:
            return None
        ratio = numer / peak
        require(math.isfinite(ratio), "computed ratio out of range")
        return ratio
    raise InspectionError(f"Budgets: unsupported formula kind {kind}")


def _evaluate_product_parametric(
    product: dict[str, Any],
    fields: dict[str, Any],
    limits: dict[str, Any],
    modes_map: dict[str, dict[str, Any]],
    model: dict[str, Any],
    *,
    legacy_v1: bool = False,
) -> dict[str, Any]:
    product_defs = model.get("product_fields", {})
    mode_defs = model["mode_fields"]
    metric_defs = model["metrics"]
    weight_field = model.get("weight_field")
    weight_total = float(model.get("weight_total", 100))

    require(set(product["modes"]) == set(modes_map), "modes differ for " + product["id"])
    require(set(fields) == set(product_defs), "unexpected product fields for " + product["id"])
    require(set(limits) == set(metric_defs), "limits must match declared metrics for " + product["id"])

    for fname, fdef in product_defs.items():
        numeric(fields[fname], positive=bool(fdef.get("positive", False)))

    for mname, mdef in metric_defs.items():
        numeric(limits[mname], positive=bool(mdef.get("positive_limit", True)))

    modes = list(modes_map.values())
    require(bool(modes), "at least one mode is required for " + product["id"])
    expected_mode_keys = set(mode_defs)
    for mode in modes:
        require(set(mode) == expected_mode_keys, "unexpected mode fields")
        for k, fdef in mode_defs.items():
            val = mode[k]
            if fdef.get("required") or (weight_field is not None and k == weight_field):
                require(val is not None, f"supply a value for required mode field {k}")
            numeric(val, positive=bool(fdef.get("positive", False)))

    if weight_field is not None:
        for mode in modes:
            w = mode[weight_field]
            require(0 <= w <= weight_total, f"mode weight ({weight_field}) out of range [0, {weight_total:g}]")
        active_modes = [m for m in modes if m[weight_field] > 0]
        require(bool(active_modes), f"at least one active mode with positive {weight_field} is required")
        require(
            math.isclose(
                math.fsum(m[weight_field] for m in modes),
                weight_total,
                abs_tol=WEIGHT_TOTAL_ABS_TOL,
                rel_tol=0,
            ),
            f"mode weights ({weight_field}) must total {weight_total:g} (within {WEIGHT_TOTAL_ABS_TOL:g})",
        )

    weighted_means: dict[str, float | None] = {}
    checks: dict[str, dict[str, Any]] = {}
    for metric_id, mdef in metric_defs.items():
        value = _compute_metric(mdef["formula"], fields, modes, weight_field, weight_total, weighted_means)
        limit = limits[metric_id]
        margin: float | None = None
        if value is not None and limit is not None:
            margin = (value - limit) if mdef["direction"] == "max" else (limit - value)
            if math.isclose(value, limit, rel_tol=1e-12):
                margin = 0
        checks[metric_id] = {
            "value": value,
            "limit": limit,
            "margin": margin,
            "status": "unknown" if margin is None else "over" if margin < 0 else "within",
        }

    states = {c["status"] for c in checks.values()}
    status = "over" if "over" in states else "unknown" if "unknown" in states else "within"

    if legacy_v1:
        return {
            "configuration_digest": product["configuration_digest"],
            "average_mw": weighted_means.get("power_mw"),
            "checks": checks,
            "status": status,
        }
    return {
        "configuration_digest": product["configuration_digest"],
        "weighted_means": weighted_means,
        "checks": checks,
        "status": status,
    }


def compare(
    product: dict[str, Any],
    spec: dict[str, Any],
    model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare one product's mode/field inputs against limits.

    When ``model`` is None, expects the legacy v1 Hearing-Aid product spec
    (``limits``, ``resident_kib``, ``usable_mwh``, ``modes``) and returns the
    v1 output shape. When ``model`` is supplied, evaluates any parametric v2
    product spec (``fields``, ``limits``, ``modes``).
    """
    if model is None:
        require(set(spec) == {"limits", "resident_kib", "usable_mwh", "modes"}, "unexpected product fields")
        fields = {"resident_kib": spec["resident_kib"], "usable_mwh": spec["usable_mwh"]}
        return _evaluate_product_parametric(
            product, fields, spec["limits"], spec["modes"], HEARING_AID_V1_MODEL, legacy_v1=True
        )
    validate_model(model)
    allowed_keys = {"limits", "modes", "fields"}
    require(set(spec) <= allowed_keys and {"limits", "modes"} <= set(spec), "unexpected v2 product fields")
    return _evaluate_product_parametric(
        product, spec.get("fields", {}), spec["limits"], spec["modes"], model, legacy_v1=False
    )


def describe_inputs(product_spec: dict[str, Any], model: dict[str, Any] | None = None) -> str:
    """Format a concise human-readable summary of a product's fields and limits."""
    active_model = HEARING_AID_V1_MODEL if model is None else model
    product_defs = active_model.get("product_fields", {})
    metric_defs = active_model["metrics"]
    fields = (
        {"resident_kib": product_spec["resident_kib"], "usable_mwh": product_spec["usable_mwh"]}
        if model is None and "fields" not in product_spec
        else product_spec.get("fields", {})
    )
    limits = product_spec["limits"]
    parts: list[str] = []
    for fname, fdef in product_defs.items():
        if fname in fields:
            unit = (" " + fdef["unit"]) if fdef.get("unit") else ""
            parts.append(f"{fields[fname]}{unit} {fdef['label'].lower()}")
    for mname, mdef in metric_defs.items():
        if mname in limits:
            unit = (" " + mdef["unit"]) if mdef.get("unit") else ""
            parts.append(f"{limits[mname]}{unit} {mdef['label']} limit")
    return ". ".join(parts) + ("." if parts else "")


def template(family: dict[str, Any], model: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create an editable blank study with unknown values and default-only mode weights."""
    if model is None:
        entries = {}
        for product in family["products"]:
            modes = {mode: dict.fromkeys(sorted(FIELDS)) for mode in product["modes"]}
            for mode in modes:
                modes[mode]["share_pct"] = 100 if mode == product["default"] else 0
            entries[product["id"]] = {
                "limits": dict.fromkeys(METRICS),
                "resident_kib": None,
                "usable_mwh": None,
                "modes": modes,
            }
        return {
            "schema_version": 1,
            "family_digest": family["products"][0]["family_digest"],
            "basis": "Unverified template. Default listening mode assumed for all usage. Unknown quantities are blank.",
            "products": entries,
        }

    validate_model(model)
    product_defs = model.get("product_fields", {})
    mode_defs = model["mode_fields"]
    metric_defs = model["metrics"]
    weight_field = model.get("weight_field")
    weight_total = model.get("weight_total", 100)

    entries = {}
    for product in family["products"]:
        modes = {mode: dict.fromkeys(sorted(mode_defs)) for mode in product["modes"]}
        if weight_field is not None:
            default_mode = product.get("default")
            if default_mode in modes:
                for mode in modes:
                    modes[mode][weight_field] = weight_total if mode == default_mode else 0
            else:
                share = weight_total / len(modes)
                for mode in modes:
                    modes[mode][weight_field] = share
        entries[product["id"]] = {
            "fields": dict.fromkeys(sorted(product_defs)),
            "limits": dict.fromkeys(sorted(metric_defs)),
            "modes": modes,
        }
    return {
        "schema_version": 2,
        "family_digest": family["products"][0]["family_digest"],
        "basis": "Unverified parametric template. Default mode weight assumed where defined. Unknown quantities are blank.",
        "model": model,
        "products": entries,
    }


def standalone_family(
    spec: dict[str, Any],
    model_digest: str,
    evidence_digest: str,
) -> dict[str, Any]:
    """Build a minimal product family view directly from a standalone v2 budget study."""
    require(spec.get("schema_version") == 2, "standalone family requires schema_version 2")
    raw_products = spec.get("products")
    if not isinstance(raw_products, dict) or not raw_products:
        raise InspectionError("Budgets: missing products")
    family_digest = spec.get("family_digest")
    if not isinstance(family_digest, str) or not family_digest:
        raise InspectionError("Budgets: missing family_digest")
    products: list[dict[str, Any]] = []
    for pid, pspec in raw_products.items():
        modes_dict = pspec.get("modes") if isinstance(pspec, dict) else None
        if not isinstance(modes_dict, dict) or not modes_dict:
            raise InspectionError(f"Budgets: missing modes for {pid}")
        default_mode = next(iter(modes_dict))
        entry: dict[str, Any] = {
            "id": pid,
            "family_digest": family_digest,
            "providers": [],
            "default": default_mode,
            "modes": {m: [] for m in modes_dict},
            "capabilities": [],
            "exchanges": [],
            "excluded": [],
            "traces": [],
            "criteria": [],
            "model_digest": model_digest,
            "evidence_digest": evidence_digest,
        }
        entry["configuration_digest"] = digest(entry)
        products.append(entry)
    return {
        "schema_version": 1,
        "standalone": True,
        "providers": {},
        "common": [],
        "products": products,
    }


def evaluate(spec: dict[str, Any], family: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a v1 (legacy Hearing Aid) or v2 (domain-agnostic parametric) budget study."""
    version = spec.get("schema_version")
    require(version in (1, 2), "invalid study schema")

    if version == 1:
        require(set(spec) == {"schema_version", "family_digest", "basis", "products"}, "invalid study schema")
        model: dict[str, Any] | None = None
    else:
        errors = schema_errors(spec, "budget-study")
        require(not errors, "; ".join(errors))
        model = validate_model(spec["model"])

    require(isinstance(spec["basis"], str) and bool(spec["basis"].strip()), "describe input provenance")
    products = family["products"]
    require(all(p["family_digest"] == spec["family_digest"] for p in products), "stale family revision")
    require(set(spec["products"]) == {p["id"] for p in products}, "missing or unknown product")

    results = {p["id"]: compare(p, spec["products"][p["id"]], model=model) for p in products}
    report: dict[str, Any] = {
        "study_digest": digest(spec),
        "inputs": spec,
        "products": results,
        "verification": "not_run",
        "within_limits": all(p["status"] == "within" for p in results.values()),
        "weight_total_abs_tol": WEIGHT_TOTAL_ABS_TOL,
    }
    if model is not None:
        report["model"] = model
    return report
