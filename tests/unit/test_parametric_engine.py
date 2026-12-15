"""Cross-domain unit tests for the schema-driven parametric budget & trade engine (v2)."""
from __future__ import annotations

import copy
import pytest

from seh import budgets, trades
from seh.inspection import InspectionError


def satellite_model() -> dict:
    return {
        "name": "leo_smallsat_v2",
        "weight_field": "duty_pct",
        "weight_total": 100,
        "product_fields": {
            "dry_mass_kg": {"label": "Dry mass", "unit": "kg", "positive": True},
            "battery_wh": {"label": "Usable battery", "unit": "Wh", "positive": True},
        },
        "mode_fields": {
            "duty_pct": {"label": "Orbit duty", "unit": "%", "positive": False, "required": True},
            "payload_mass_kg": {"label": "Payload mass", "unit": "kg", "positive": False},
            "power_w": {"label": "Power draw", "unit": "W", "positive": True},
            "link_mbps": {"label": "Downlink", "unit": "Mbps", "positive": False},
        },
        "metrics": {
            "total_mass_kg": {
                "label": "Total mass",
                "unit": "kg",
                "direction": "min",
                "formula": {
                    "kind": "product_plus_mode_max",
                    "product_field": "dry_mass_kg",
                    "mode_field": "payload_mass_kg",
                },
            },
            "peak_power_w": {
                "label": "Peak power",
                "unit": "W",
                "direction": "min",
                "formula": {"kind": "mode_max", "mode_field": "power_w"},
            },
            "mean_power_w": {
                "label": "Mean power",
                "unit": "W",
                "direction": "min",
                "formula": {"kind": "mode_weighted_mean", "mode_field": "power_w"},
            },
            "endurance_h": {
                "label": "Eclipse endurance",
                "unit": "h",
                "direction": "max",
                "formula": {
                    "kind": "ratio_product_to_weighted_mean",
                    "product_field": "battery_wh",
                    "mode_field": "power_w",
                },
            },
            "worst_case_endurance_h": {
                "label": "Peak-load autonomy",
                "unit": "h",
                "direction": "max",
                "formula": {
                    "kind": "ratio_product_to_mode_max",
                    "product_field": "battery_wh",
                    "mode_field": "power_w",
                },
            },
            "min_link_mbps": {
                "label": "Guaranteed downlink",
                "unit": "Mbps",
                "direction": "max",
                "formula": {"kind": "mode_min", "mode_field": "link_mbps"},
            },
            "dry_mass_check_kg": {
                "label": "Dry mass",
                "unit": "kg",
                "direction": "min",
                "formula": {"kind": "product_field", "product_field": "dry_mass_kg"},
            },
        },
    }


@pytest.fixture
def satellite_study():
    family = {
        "providers": {"Optical": {}, "SAR": {}},
        "products": [
            {
                "id": "SatLight",
                "default": "Nominal",
                "providers": ["Optical"],
                "configuration_digest": "sat-light-rev",
                "family_digest": "sat-family-rev",
                "modes": {"Nominal": [], "Imaging": []},
            },
            {
                "id": "SatDual",
                "default": "Nominal",
                "providers": ["Optical", "SAR"],
                "configuration_digest": "sat-dual-rev",
                "family_digest": "sat-family-rev",
                "modes": {"Nominal": [], "Imaging": []},
            },
        ],
    }
    spec = {
        "schema_version": 2,
        "family_digest": "sat-family-rev",
        "basis": "Illustrative LEO smallsat avionics sizing; synthetic assumptions.",
        "model": satellite_model(),
        "products": {
            "SatLight": {
                "fields": {"dry_mass_kg": 10.0, "battery_wh": 200.0},
                "limits": {
                    "total_mass_kg": 16.0,
                    "peak_power_w": 60.0,
                    "mean_power_w": 40.0,
                    "endurance_h": 5.0,
                    "worst_case_endurance_h": 3.0,
                    "min_link_mbps": 10.0,
                    "dry_mass_check_kg": 12.0,
                },
                "modes": {
                    "Nominal": {"duty_pct": 75, "payload_mass_kg": 4.0, "power_w": 20.0, "link_mbps": 12.0},
                    "Imaging": {"duty_pct": 25, "payload_mass_kg": 4.0, "power_w": 60.0, "link_mbps": 15.0},
                },
            },
            "SatDual": {
                "fields": {"dry_mass_kg": 14.0, "battery_wh": 240.0},
                "limits": {
                    "total_mass_kg": 22.0,
                    "peak_power_w": 85.0,
                    "mean_power_w": 55.0,
                    "endurance_h": 6.0,
                    "worst_case_endurance_h": 3.0,
                    "min_link_mbps": 10.0,
                    "dry_mass_check_kg": 16.0,
                },
                "modes": {
                    "Nominal": {"duty_pct": 75, "payload_mass_kg": 6.0, "power_w": 30.0, "link_mbps": 12.0},
                    "Imaging": {"duty_pct": 25, "payload_mass_kg": 6.0, "power_w": 80.0, "link_mbps": 20.0},
                },
            },
        },
    }
    return spec, family


def test_v2_parametric_budget_evaluation_and_template(satellite_study):
    spec, family = satellite_study
    blank = budgets.template(family, model=spec["model"])
    assert blank["schema_version"] == 2
    assert blank["products"]["SatLight"]["modes"]["Nominal"]["duty_pct"] == 100
    assert blank["products"]["SatLight"]["modes"]["Imaging"]["duty_pct"] == 0
    blank_eval = budgets.evaluate(blank, family)
    assert not blank_eval["within_limits"]
    assert blank_eval["products"]["SatLight"]["status"] == "unknown"

    report = budgets.evaluate(spec, family)
    assert not report["within_limits"]
    light = report["products"]["SatLight"]
    dual = report["products"]["SatDual"]
    # SatLight mean power = 0.75*20 + 0.25*60 = 30 W -> endurance = 200/30 = 6.666... h, worst-case = 200/60 = 3.333... h
    assert light["status"] == "within"
    assert light["checks"]["total_mass_kg"]["value"] == 14.0
    assert light["checks"]["mean_power_w"]["value"] == 30.0
    assert pytest.approx(light["checks"]["endurance_h"]["value"]) == 200.0 / 30.0
    assert pytest.approx(light["checks"]["worst_case_endurance_h"]["value"]) == 200.0 / 60.0
    assert light["checks"]["min_link_mbps"]["value"] == 12.0
    # SatDual mean power = 0.75*30 + 0.25*80 = 42.5 W -> endurance = 240/42.5 = 5.647 h < 6.0 h limit (over!)
    assert dual["status"] == "over"
    assert dual["checks"]["endurance_h"]["status"] == "over"
    assert dual["checks"]["endurance_h"]["margin"] < 0
    summary = budgets.describe_inputs(spec["products"]["SatLight"], report["model"])
    assert "10.0 kg dry mass" in summary and "200.0 Wh usable battery" in summary


def test_v2_mode_sum_without_weights():
    model = {
        "mode_fields": {"step_ms": {"label": "Step duration", "unit": "ms"}},
        "metrics": {
            "cycle_ms": {
                "label": "Total cycle time",
                "unit": "ms",
                "direction": "min",
                "formula": {"kind": "mode_sum", "mode_field": "step_ms"},
            }
        },
    }
    family = {
        "products": [
            {
                "id": "Controller",
                "configuration_digest": "c-rev",
                "family_digest": "f-rev",
                "modes": {"Sense": [], "Plan": [], "Act": []},
            }
        ]
    }
    spec = {
        "schema_version": 2,
        "family_digest": "f-rev",
        "basis": "Deterministic control loop timing check.",
        "model": model,
        "products": {
            "Controller": {
                "fields": {},
                "limits": {"cycle_ms": 10.0},
                "modes": {"Sense": {"step_ms": 2.5}, "Plan": {"step_ms": 4.0}, "Act": {"step_ms": 3.0}},
            }
        },
    }
    report = budgets.evaluate(spec, family)
    assert report["within_limits"]
    assert report["products"]["Controller"]["checks"]["cycle_ms"]["value"] == 9.5
    assert report["products"]["Controller"]["checks"]["cycle_ms"]["margin"] == 0.5


def test_v2_parametric_trade_study_multi_axis_ceilings_and_floors(satellite_study):
    spec, family = satellite_study
    report = budgets.evaluate(spec, family)
    trade_spec = {
        "schema_version": 2,
        "budget_digest": report["study_digest"],
        "basis": "Illustrative smallsat upgrade trade; synthetic unit costs.",
        "base_attributes": {
            "SatLight": {"cost_kusd": 120.0},
            "SatDual": {"cost_kusd": 180.0},
        },
        "mode_mix": {"Nominal": 70, "Imaging": 30},
        "upgrade_axes": [
            {
                "id": "battery",
                "label": "Battery pack",
                "options": [
                    {"id": "StdBatt", "deltas": {"fields.battery_wh": 0, "attributes.cost_kusd": 0}},
                    {"id": "ExtBatt", "deltas": {"fields.battery_wh": 120, "attributes.cost_kusd": 35}},
                ],
            },
            {
                "id": "structure",
                "label": "Lightweight bus",
                "options": [
                    {"id": "AlBus", "deltas": {"fields.dry_mass_kg": 0, "attributes.cost_kusd": 0}},
                    {"id": "CFRP", "deltas": {"fields.dry_mass_kg": -1.5, "attributes.cost_kusd": 25}},
                ],
            },
        ],
        "score_criteria": {
            "cost_kusd": {"source": "attribute:cost_kusd", "direction": "min", "bounds": [100, 260]},
            "endurance_h": {"source": "metric:endurance_h", "direction": "max", "bounds": [5, 12]},
            "total_mass_kg": {"source": "metric:total_mass_kg", "direction": "min", "bounds": [10, 22]},
            "providers": {"source": "product:provider_count", "direction": "max", "bounds": [1, 2]},
        },
        "profiles": {
            "LowCost": {
                "weights": {"cost_kusd": 60, "endurance_h": 20, "total_mass_kg": 15, "providers": 5},
                "required_providers": [],
                "ceilings": {"cost_kusd": 200},
                "floors": {"endurance_h": 6.0},
            },
            "DualSensor": {
                "weights": {"cost_kusd": 10, "endurance_h": 35, "total_mass_kg": 15, "providers": 40},
                "required_providers": ["SAR"],
                "ceilings": {"cost_kusd": 250},
                "floors": {"endurance_h": 7.0},
            },
        },
    }
    result = trades.evaluate(trade_spec, family, report)
    assert len(result["candidates"]) == 8  # 2 products * 2 battery * 2 structure
    assert result["approved_for_decision"] is False
    # Under LowCost, SatLight / StdBatt / AlBus is cheapest (120 kUSD) and has endurance 200/(0.7*20+0.3*60)=6.25h >= 6.0
    assert result["profiles"]["LowCost"]["leading_candidates"] == ["SatLight / StdBatt / AlBus"]
    # Under DualSensor, SAR is required; SatDual with StdBatt fails endurance limit (240/45=5.33h < 6h),
    # while ExtBatt gives 360/45 = 8.0h >= 7.0 floor!
    dual_excluded = result["profiles"]["DualSensor"]["excluded"]
    assert "SatDual / StdBatt / AlBus" in dual_excluded
    assert any("endurance_h over" in r for r in dual_excluded["SatDual / StdBatt / AlBus"])
    assert result["profiles"]["DualSensor"]["leading_candidates"] == ["SatDual / ExtBatt / CFRP"] or (
        result["profiles"]["DualSensor"]["rankings"][0]["alternative_id"].startswith("SatDual / ExtBatt")
    )
    assert len(result["profiles"]["DualSensor"]["sensitivity"]) == 20  # 4 criteria * 5 sweep points


def test_v2_trade_with_zero_upgrade_axes_and_schema_rejections(satellite_study):
    spec, family = satellite_study
    report = budgets.evaluate(spec, family)
    minimal_trade = {
        "schema_version": 2,
        "budget_digest": report["study_digest"],
        "basis": "Compare base configurations without upgrades.",
        "base_attributes": {"SatLight": {"cost": 100}, "SatDual": {"cost": 200}},
        "score_criteria": {
            "cost": {"source": "attribute:cost", "direction": "min", "bounds": [50, 250]},
            "endurance_h": {"source": "metric:endurance_h", "direction": "max", "bounds": [4, 10]},
        },
        "profiles": {"Base": {"weights": {"cost": 50, "endurance_h": 50}}},
    }
    res = trades.evaluate(minimal_trade, family, report)
    assert [c["id"] for c in res["candidates"]] == ["SatLight", "SatDual"]
    assert res["profiles"]["Base"]["leading_candidates"] == ["SatLight"]

    # Invalid formula reference rejected
    bad_budget = copy.deepcopy(spec)
    bad_budget["model"]["metrics"]["total_mass_kg"]["formula"]["mode_field"] = "nonexistent"
    with pytest.raises(InspectionError, match="unknown mode_field"):
        budgets.evaluate(bad_budget, family)

    # Invalid delta target rejected
    bad_trade = copy.deepcopy(minimal_trade)
    bad_trade["upgrade_axes"] = [{"id": "bad", "options": [{"id": "X", "deltas": {"fields.missing": 1}}]}]
    with pytest.raises(InspectionError, match="unknown product field"):
        trades.evaluate(bad_trade, family, report)
