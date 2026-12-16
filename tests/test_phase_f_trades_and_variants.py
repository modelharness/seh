"""Comprehensive Phase F regression tests (F1a, F1b, F2a, F2b, F2c, F3a, F3b).

Runs 100% standalone inside the core repository with zero dependency on the
companion repo, external downloads, or paid AI. Covers:
- F1a: 3 products x 2 battery cells x 2 RAM tiers -> 12 stable candidates
- F1b: Invalid shares, missing active modes, non-finite deltas, missing values
- F2a: Exact arithmetic controls (Neural 14.55 h -> 18.18 h; Flex 864 KiB -> 160 KiB margin)
- F2b: Ties (stable sorting) and zero-feasible profiles
- F2c: High-scoring infeasible candidate excluded across all profiles, Pareto, and Explorer
- Scoped federated regressions, single-product reconciliation disagreement, stale evidence, recovery
- F3a: Deterministic sensitivity sweeps (Neural 50% DNN share 16 h boundary + both sides, latency, energy)
- F3b: Row-order invariance, replay_digest stability, Markdown & CLI `seh variant-trade`, Explorer JS/DOM check
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import pytest

from seh import budgets, cli, evidence, trades
from seh.inspection import InspectionError

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_hearing_aid_family_and_studies() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build self-contained 3-product x 2-cell x 2-RAM v2 fixture matching Phase F controls."""
    family_digest = "fam-phase-f-control-digest"
    model_digest = "mdl-phase-f-control-digest"

    def _prod(pid: str, providers: list[str], default: str, modes: list[str]) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": pid,
            "family_digest": family_digest,
            "model_digest": model_digest,
            "evidence_digest": "ev-phase-f",
            "providers": providers,
            "default": default,
            "modes": {m: [] for m in modes},
            "capabilities": [],
            "exchanges": [],
            "excluded": [],
            "traces": [],
            "criteria": [],
        }
        entry["configuration_digest"] = evidence.digest(entry)
        return entry

    family: dict[str, Any] = {
        "schema_version": 1,
        "providers": {"MVDR": {}, "DNN": {}},
        "common": [],
        "products": [
            _prod("Essential", ["MVDR"], "MVDR", ["Everyday", "MVDR"]),
            _prod("Neural", ["DNN"], "DNN", ["Everyday", "DNN"]),
            _prod("Flex", ["MVDR", "DNN"], "DNN", ["Everyday", "MVDR", "DNN"]),
        ],
    }

    budget_spec: dict[str, Any] = {
        "schema_version": 2,
        "family_digest": family_digest,
        "basis": "Illustrative Phase F parametric v2 hearing-aid control study.",
        "model": deepcopy(budgets.HEARING_AID_V1_MODEL),
        "products": {
            "Essential": {
                "fields": {"resident_kib": 224.0, "usable_mwh": 64.0},
                "limits": {
                    "compute_mmac_s": 80.0,
                    "latency_ms": 10.0,
                    "power_mw": 4.0,
                    "ram_kib": 384.0,
                    "runtime_h": 16.0,
                },
                "modes": {
                    "Everyday": {"compute_mmac_s": 22.0, "latency_ms": 3.0, "power_mw": 2.0, "scratch_kib": 32.0, "share_pct": 40},
                    "MVDR": {"compute_mmac_s": 68.0, "latency_ms": 5.0, "power_mw": 3.2, "scratch_kib": 96.0, "share_pct": 60},
                },
            },
            "Neural": {
                "fields": {"resident_kib": 512.0, "usable_mwh": 64.0},
                "limits": {
                    "compute_mmac_s": 220.0,
                    "latency_ms": 10.0,
                    "power_mw": 7.0,
                    "ram_kib": 768.0,
                    "runtime_h": 16.0,
                },
                "modes": {
                    "Everyday": {"compute_mmac_s": 22.0, "latency_ms": 3.0, "power_mw": 2.0, "scratch_kib": 32.0, "share_pct": 40},
                    "DNN": {"compute_mmac_s": 190.0, "latency_ms": 8.0, "power_mw": 6.0, "scratch_kib": 256.0, "share_pct": 60},
                },
            },
            "Flex": {
                "fields": {"resident_kib": 608.0, "usable_mwh": 64.0},
                "limits": {
                    "compute_mmac_s": 220.0,
                    "latency_ms": 10.0,
                    "power_mw": 7.0,
                    "ram_kib": 768.0,
                    "runtime_h": 16.0,
                },
                "modes": {
                    "Everyday": {"compute_mmac_s": 22.0, "latency_ms": 3.0, "power_mw": 2.0, "scratch_kib": 32.0, "share_pct": 40},
                    "MVDR": {"compute_mmac_s": 68.0, "latency_ms": 5.0, "power_mw": 3.2, "scratch_kib": 96.0, "share_pct": 30},
                    "DNN": {"compute_mmac_s": 190.0, "latency_ms": 8.0, "power_mw": 6.0, "scratch_kib": 256.0, "share_pct": 30},
                },
            },
        },
    }

    budget_report = budgets.evaluate(budget_spec, family)
    trade_spec: dict[str, Any] = {
        "schema_version": 2,
        "budget_digest": budget_report["study_digest"],
        "basis": "Illustrative 12-candidate Phase F trade study (3 products x 2 cells x 2 RAM tiers).",
        "base_attributes": {
            "Essential": {"cost": 45.0},
            "Neural": {"cost": 65.0},
            "Flex": {"cost": 75.0},
        },
        "mode_mix": {"base_mode": "Everyday", "enhanced_pct": 60},
        "metric_requirements": {
            "latency_ms": ["REQ-TIME-01"],
            "ram_kib": ["REQ-RES-01"],
            "runtime_h": ["REQ-ENERGY-01"],
        },
        "upgrade_axes": [
            {
                "id": "energy",
                "label": "Battery cell",
                "options": [
                    {"id": "Base cell", "deltas": {}},
                    {"id": "Larger cell", "deltas": {"attributes.cost": 9.0, "fields.usable_mwh": 16.0}},
                ],
            },
            {
                "id": "ram",
                "label": "SRAM tier",
                "options": [
                    {"id": "Base RAM", "deltas": {}},
                    {"id": "Extra RAM", "deltas": {"attributes.cost": 5.0, "limits.ram_kib": 256.0}},
                ],
            },
        ],
        "score_criteria": {
            "cost": {"label": "Unit cost", "unit": "pts", "source": "attribute:cost", "direction": "min", "bounds": [40, 100]},
            "latency_ms": {"label": "Latency", "unit": "ms", "source": "metric:latency_ms", "direction": "min", "bounds": [3, 10]},
            "providers": {"label": "Providers", "source": "product:provider_count", "direction": "max", "bounds": [1, 2]},
            "ram_kib": {"label": "RAM", "unit": "KiB", "source": "metric:ram_kib", "direction": "min", "bounds": [256, 1024]},
            "runtime_h": {"label": "Runtime", "unit": "h", "source": "metric:runtime_h", "direction": "max", "bounds": [16, 30]},
        },
        "profiles": {
            "Affordability": {
                "weights": {"cost": 55, "latency_ms": 15, "providers": 5, "ram_kib": 10, "runtime_h": 15},
                "required_providers": [],
                "ceilings": {},
                "floors": {},
            },
            "Long listening": {
                "weights": {"cost": 10, "latency_ms": 15, "providers": 5, "ram_kib": 5, "runtime_h": 65},
                "required_providers": [],
                "ceilings": {},
                "floors": {},
            },
            "Neural access": {
                "weights": {"cost": 35, "latency_ms": 20, "providers": 5, "ram_kib": 15, "runtime_h": 25},
                "required_providers": ["DNN"],
                "ceilings": {},
                "floors": {},
            },
            "Provider choice": {
                "weights": {"cost": 15, "latency_ms": 5, "providers": 60, "ram_kib": 5, "runtime_h": 15},
                "required_providers": [],
                "ceilings": {},
                "floors": {},
            },
        },
    }
    return family, budget_report, trade_spec


# ---------------------------------------------------------------------------
# F1a, F2a, F2c: 12 Candidates, Exact Arithmetic Controls, Feasibility-First Pareto
# ---------------------------------------------------------------------------


def test_f1a_f2a_f2c_twelve_candidates_arithmetic_controls_and_pareto() -> None:
    """F1a/F2a/F2c: 12 stable candidates, exact Neural/Flex controls, infeasible excluded from rankings & Pareto."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()
    res = trades.evaluate(trade_spec, family, budget_report)

    assert len(res["candidates"]) == 12
    keys = [c["key"] for c in res["candidates"]]
    assert len(keys) == len(set(keys)) == 12
    by_id = {c["id"]: c for c in res["candidates"]}

    # F2a arithmetic control 1: Neural base runtime 64 / 4.4 = 14.5455 h (< 16 h -> infeasible!), RAM 768 == 768 (margin 0)
    n_base = by_id["Neural / Base cell / Base RAM"]
    assert n_base["values"]["runtime_h"] == pytest.approx(64.0 / 4.4)
    assert n_base["values"]["ram_kib"] == pytest.approx(768.0)
    assert n_base["binding_margins"]["ram_kib"]["margin"] == pytest.approx(0.0)
    assert n_base["feasible"] is False
    assert n_base["eligibility_status"] == "infeasible"

    # F2a arithmetic control 2: Neural + Larger cell -> 80 / 4.4 = 18.1818 h (>= 16 h -> FEASIBLE!)
    n_large = by_id["Neural / Larger cell / Base RAM"]
    assert n_large["values"]["runtime_h"] == pytest.approx(80.0 / 4.4)
    assert n_large["values"]["ram_kib"] == pytest.approx(768.0)
    assert n_large["feasible"] is True
    assert n_large["applied_deltas"] == {"attributes.cost": 9.0, "fields.usable_mwh": 16.0}

    # F2a arithmetic control 3: Flex base RAM 864 KiB > 768 KiB; Larger cell alone CANNOT fix Flex RAM!
    f_base = by_id["Flex / Base cell / Base RAM"]
    f_cell_only = by_id["Flex / Larger cell / Base RAM"]
    f_both = by_id["Flex / Larger cell / Extra RAM"]
    assert f_base["values"]["ram_kib"] == pytest.approx(864.0)
    assert f_base["feasible"] is False
    assert f_cell_only["feasible"] is False
    assert any("ram_kib" in r for r in f_cell_only["issues"])
    assert f_both["values"]["ram_kib"] == pytest.approx(864.0)
    assert f_both["binding_margins"]["ram_kib"]["margin"] == pytest.approx(160.0)
    assert f_both["values"]["runtime_h"] == pytest.approx(80.0 / 4.4)
    assert f_both["feasible"] is True

    # F2c: High-scoring infeasible candidates (Neural/Base, Flex/Base, Flex/Larger/Base) MUST be excluded everywhere
    infeasible_ids = {c["id"] for c in res["candidates"] if not c["feasible"]}
    assert {"Neural / Base cell / Base RAM", "Flex / Base cell / Base RAM", "Flex / Larger cell / Base RAM"} <= infeasible_ids
    for pname, prof in res["profiles"].items():
        ranked_ids = {r["alternative_id"] for r in prof["rankings"]}
        assert not (ranked_ids & infeasible_ids), f"Infeasible leaked into {pname}"
        assert not (set(prof["pareto"]["frontier_ids"]) & infeasible_ids)
        assert not ({d["id"] for d in prof["pareto"]["dominated"]} & infeasible_ids)
    assert not (set(res["pareto"]["frontier_ids"]) & infeasible_ids)
    assert not ({d["id"] for d in res["pareto"]["dominated"]} & infeasible_ids)

    # Worse expensive alternative (`Essential / Base cell / Extra RAM`: higher cost, identical metrics) MUST be dominated!
    dom_by = {d["id"]: d["dominated_by"] for d in res["pareto"]["dominated"]}
    assert "Essential / Base cell / Extra RAM" in dom_by
    assert "Essential / Base cell / Base RAM" in dom_by["Essential / Base cell / Extra RAM"]
    assert "Neural / Larger cell / Extra RAM" in dom_by
    assert "Neural / Larger cell / Base RAM" in dom_by["Neural / Larger cell / Extra RAM"]

    # Every weighted winner is on its profile's Pareto frontier, while Neural access's winner is dominated
    # globally by Essential when DNN is not required (explicitly distinguishing Pareto vs constrained winner!)
    for pname, pw in res["pareto"]["profile_weighted_winners"].items():
        assert pw["on_profile_pareto_frontier"] is True, f"{pname} winner not on profile Pareto frontier"
    assert res["pareto"]["profile_weighted_winners"]["Affordability"]["on_pareto_frontier"] is True
    assert res["pareto"]["profile_weighted_winners"]["Neural access"]["on_pareto_frontier"] is False


# ---------------------------------------------------------------------------
# F1b: Invalid Shares, Missing Active Modes, Non-Finite / Missing Data
# ---------------------------------------------------------------------------


def test_f1b_invalid_shares_missing_data_and_bad_inputs_rejected() -> None:
    """F1b: Out-of-range shares, missing active modes, non-finite deltas, and missing values produce no invented scores."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()

    # 1. Shares summing to 95% rejected in budgets.evaluate
    bad_shares = deepcopy(budget_report["inputs"])
    bad_shares["products"]["Neural"]["modes"]["DNN"]["share_pct"] = 55
    with pytest.raises(InspectionError, match="must total"):
        budgets.evaluate(bad_shares, family)

    # 2. All-zero shares (no active modes) rejected
    zero_shares = deepcopy(budget_report["inputs"])
    zero_shares["products"]["Neural"]["modes"]["DNN"]["share_pct"] = 0
    zero_shares["products"]["Neural"]["modes"]["Everyday"]["share_pct"] = 0
    with pytest.raises(InspectionError, match="active mode"):
        budgets.evaluate(zero_shares, family)

    # 3. Out-of-range trade mode_mix rejected
    bad_mix = deepcopy(trade_spec)
    bad_mix["mode_mix"]["enhanced_pct"] = 120
    with pytest.raises(InspectionError):
        trades.evaluate(bad_mix, family, budget_report)

    # 4. Non-finite delta rejected
    bad_delta = deepcopy(trade_spec)
    bad_delta["upgrade_axes"][0]["options"][1]["deltas"]["fields.usable_mwh"] = float("nan")
    with pytest.raises(InspectionError):
        trades.evaluate(bad_delta, family, budget_report)

    # 5. Missing (None) power produces unknown runtime -> excluded (indeterminate), NO invented runtime or score!
    missing_pwr = deepcopy(budget_report["inputs"])
    missing_pwr["products"]["Neural"]["modes"]["DNN"]["power_mw"] = None
    miss_budget = budgets.evaluate(missing_pwr, family)
    miss_trade = deepcopy(trade_spec)
    miss_trade["budget_digest"] = miss_budget["study_digest"]
    res_miss = trades.evaluate(miss_trade, family, miss_budget)
    for row in res_miss["candidates"]:
        if row["product"] == "Neural":
            assert row["values"]["runtime_h"] is None
            assert row["scores"]["runtime_h"] is None
            assert row["feasible"] is False
            assert row["eligibility_status"] == "indeterminate"


# ---------------------------------------------------------------------------
# F2b: Ties & Zero-Feasible Profiles
# ---------------------------------------------------------------------------


def test_f2b_ties_and_no_feasible_option() -> None:
    """F2b: Equal winners are sorted deterministically with tie_detected=True; impossible ceilings return empty ranking."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()

    # Force zero feasible options via impossible cost ceiling
    strict_spec = deepcopy(trade_spec)
    strict_spec["profiles"]["Affordability"]["ceilings"] = {"cost": 10.0}
    res_empty = trades.evaluate(strict_spec, family, budget_report)
    aff = res_empty["profiles"]["Affordability"]
    assert aff["status"] == "no_feasible_option"
    assert aff["leading_candidates"] == []
    assert aff["rankings"] == []
    assert aff["pareto"]["frontier"] == []
    assert aff["excluded_count"] == 12

    # Force exact tie between two Essential configurations by giving Extra RAM 0 cost delta
    tie_spec = deepcopy(trade_spec)
    tie_spec["upgrade_axes"][1]["options"][1]["deltas"]["attributes.cost"] = 0.0
    res_tie = trades.evaluate(tie_spec, family, budget_report)
    aff_tie = res_tie["profiles"]["Affordability"]
    assert aff_tie["tie_detected"] is True
    assert aff_tie["leading_candidates"] == [
        "Essential / Base cell / Base RAM",
        "Essential / Base cell / Extra RAM",
    ]


# ---------------------------------------------------------------------------
# Scoped Federated Regressions, Single-Product Disagreement, Stale Evidence & Recovery
# ---------------------------------------------------------------------------


def test_f1_f2_scoped_federated_regression_disagreement_stale_and_recovery() -> None:
    """Scoped exclusions isolate DNN failure to Neural+Flex, disagreement to Flex only, and block stale receipts."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()
    mdl_dig = family["products"][0]["model_digest"]

    # 1. DNN regression (10.5 ms missed): excludes Neural & Flex, leaves Essential eligible!
    fed_dnn_fail = {
        "status": "failed",
        "model_digest": mdl_dig,
        "analysis_digest": "an-dnn-fail",
        "quarantined_bindings": [],
        "indeterminate_findings": [],
        "constraint_violations": [],
        "excluded_from_recommendation": [],
        "reconciliation": [
            {"product": "Neural", "mode": "DNN", "chain": "DNN-SPEECH-FRAME", "status": "disagreement"},
            {"product": "Flex", "mode": "DNN", "chain": "DNN-SPEECH-FRAME", "status": "disagreement"},
        ],
        "codesign": {
            "chains": {
                "DNN-SPEECH-FRAME": {"status": "missed", "total_ms": 10.5, "deadline_ms": 10.0, "requirement_ids": ["REQ-TIME-01"]},
                "MVDR-SPEECH-FRAME": {"status": "met", "total_ms": 5.0, "deadline_ms": 10.0},
            }
        },
    }
    res_fail = trades.evaluate(trade_spec, family, budget_report, federated_report=fed_dnn_fail)
    assert res_fail["profiles"]["Neural access"]["status"] == "no_feasible_option"
    assert res_fail["profiles"]["Affordability"]["leading_candidates"] == ["Essential / Base cell / Base RAM"]
    assert all(c["feasible"] is False for c in res_fail["candidates"] if c["product"] in ("Neural", "Flex"))

    # 2. Single-product reconciliation disagreement (Flex / DNN 111 ms vs 8 ms): excludes ONLY Flex!
    fed_flex_dis = {
        "status": "passed",
        "model_digest": mdl_dig,
        "analysis_digest": "an-flex-dis",
        "quarantined_bindings": [],
        "indeterminate_findings": [],
        "constraint_violations": [],
        "excluded_from_recommendation": [
            {"product": "Flex", "mode": "DNN", "chain": "DNN-SPEECH-FRAME", "parametric_ms": 111.0, "federated_graph_ms": 8.0}
        ],
        "reconciliation": [],
        "codesign": {"chains": {"DNN-SPEECH-FRAME": {"status": "met", "total_ms": 8.0, "deadline_ms": 10.0}}},
    }
    res_dis = trades.evaluate(trade_spec, family, budget_report, federated_report=fed_flex_dis)
    assert all(c["feasible"] is False for c in res_dis["candidates"] if c["product"] == "Flex")
    assert res_dis["profiles"]["Neural access"]["leading_candidates"] == ["Neural / Larger cell / Base RAM"]
    assert res_dis["profiles"]["Affordability"]["leading_candidates"] == ["Essential / Base cell / Base RAM"]

    # 3. Stale federated digest blocks ALL candidates
    fed_stale = {**fed_flex_dis, "model_digest": "stale-digest-0000"}
    res_stale = trades.evaluate(trade_spec, family, budget_report, federated_report=fed_stale)
    assert all(p["status"] == "no_feasible_option" for p in res_stale["profiles"].values())
    assert all(c["eligibility_status"] == "blocked" for c in res_stale["candidates"])

    # 4. Required external validation missing blocks ALL candidates; passing unblocks
    res_no_ext = trades.evaluate(trade_spec, family, budget_report, require_external_validation=True)
    assert all(p["status"] == "no_feasible_option" for p in res_no_ext["profiles"].values())
    res_ok_ext = trades.evaluate(
        trade_spec,
        family,
        budget_report,
        external_validation={"status": "passed", "model_digest": mdl_dig},
        require_external_validation=True,
    )
    assert res_ok_ext["profiles"]["Neural access"]["leading_candidates"] == ["Neural / Larger cell / Base RAM"]


# ---------------------------------------------------------------------------
# F3a: Deterministic Sensitivity Sweeps (Neural 50% DNN Share 16 h Boundary)
# ---------------------------------------------------------------------------


def test_f3a_neural_fifty_percent_dnn_share_and_latency_sweeps() -> None:
    """F3a: Neural with 64 mWh cell (6 mW DNN, 2 mW Everyday) meets 16 h at exactly 50% DNN share; fails at 55%."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()

    share_sweep = {
        "id": "neural-dnn-share",
        "label": "Neural DNN duty share sweep",
        "kind": "mode_share",
        "mode": "DNN",
        "base_mode": "Everyday",
        "products": ["Neural"],
        "profile": "Neural access",
        "start": 40,
        "stop": 60,
        "step": 5,
        "unit": "%",
        "source": "Deterministic Phase F control sweep",
    }
    latency_sweep = {
        "id": "dnn-latency",
        "label": "DNN latency sweep",
        "kind": "mode_field",
        "mode": "DNN",
        "field": "latency_ms",
        "products": ["Neural", "Flex"],
        "profile": "Neural access",
        "start": 8.0,
        "stop": 11.0,
        "step": 0.5,
        "unit": "ms",
        "source": "Deterministic latency margin sweep",
    }

    res = trades.evaluate(trade_spec, family, budget_report, sweeps=[share_sweep, latency_sweep])
    assert len(res["sensitivity_sweeps"]) == 2
    sw_share = res["sensitivity_sweeps"][0]
    by_pct = {s["sample_value"]: s for s in sw_share["samples"]}

    # 45% DNN: mean power = 0.45*6 + 0.55*2 = 3.8 mW -> 64/3.8 = 16.842 h -> ELIGIBLE
    n_45 = by_pct[45.0]["candidates"]["Neural / Base cell / Base RAM"]
    assert n_45["eligible"] is True
    assert n_45["values"]["runtime_h"] == pytest.approx(64.0 / 3.8)

    # 50% DNN: mean power = 0.50*6 + 0.50*2 = 4.0 mW -> 64/4.0 = 16.0 h exact -> ELIGIBLE
    n_50 = by_pct[50.0]["candidates"]["Neural / Base cell / Base RAM"]
    assert n_50["eligible"] is True
    assert n_50["values"]["runtime_h"] == pytest.approx(16.0)

    # 55% DNN: mean power = 0.55*6 + 0.45*2 = 4.2 mW -> 64/4.2 = 15.238 h -> INFEASIBLE
    n_55 = by_pct[55.0]["candidates"]["Neural / Base cell / Base RAM"]
    assert n_55["eligible"] is False
    assert n_55["values"]["runtime_h"] == pytest.approx(64.0 / 4.2)
    assert "REQ-ENERGY-01" in n_55["affected_requirements"]

    fi = sw_share["first_infeasible_points"]["Neural / Base cell / Base RAM"]
    assert fi["sample_value"] == pytest.approx(55.0)
    assert fi["last_feasible_value"] == pytest.approx(50.0)
    assert fi["threshold_kind"] == "sampled"

    # Latency sweep: 10.0 ms passes, 10.5 ms is first infeasible with REQ-TIME-01
    sw_lat = res["sensitivity_sweeps"][1]
    lat_fi = sw_lat["first_infeasible_points"]["Neural / Larger cell / Base RAM"]
    assert lat_fi["sample_value"] == pytest.approx(10.5)
    assert lat_fi["last_feasible_value"] == pytest.approx(10.0)
    assert "REQ-TIME-01" in lat_fi["affected_requirements"]


# ---------------------------------------------------------------------------
# F3b: Row-Order Invariance, Replay Digest, CLI `variant-trade`, & Explorer UI
# ---------------------------------------------------------------------------


def test_f3b_row_order_invariance_replay_digest_cli_and_explorer_ui(tmp_path: Path) -> None:
    """F3b: Reordering products/options preserves replay_digest, rankings, Pareto, CLI reports, and Explorer JS/DOM."""
    family, budget_report, trade_spec = _make_hearing_aid_family_and_studies()
    base = trades.evaluate(trade_spec, family, budget_report)

    # Reverse product order AND reverse option order inside both upgrade axes
    fam_rev = deepcopy(family)
    fam_rev["products"].reverse()
    spec_rev = deepcopy(trade_spec)
    for ax in spec_rev["upgrade_axes"]:
        ax["options"].reverse()
    rev = trades.evaluate(spec_rev, fam_rev, budget_report)

    assert rev["replay_digest"] == base["replay_digest"]
    assert rev["pareto"]["frontier_ids"] == base["pareto"]["frontier_ids"]
    for pname in base["profiles"]:
        assert rev["profiles"][pname]["leading_candidates"] == base["profiles"][pname]["leading_candidates"]
        assert rev["profiles"][pname]["rankings"] == base["profiles"][pname]["rankings"]

    # Readable Markdown generated from the same results
    md = trades.format_markdown(base)
    assert "# Constraint-Aware Variant Trade Study" in md
    assert base["replay_digest"] in md
    assert "Pareto Frontier" in md
    assert "Excluded Candidates" in md

    # CLI `seh variant-trade` on an isolated copy of Generic System (standalone v2 budget + trade)
    proj = tmp_path / "vt_proj"
    shutil.copytree(REPO_ROOT / "model/Generic System", proj / "model/Generic System")
    shutil.copytree(REPO_ROOT / "config", proj / "config")
    shutil.copytree(REPO_ROOT / "needs", proj / "needs")

    standalone_budget = deepcopy(budget_report["inputs"])
    standalone_budget["products"] = {
        k: v for k, v in standalone_budget["products"].items()
    }
    b_path = proj / "decisions/phase-f-budget.json"
    b_path.parent.mkdir(parents=True, exist_ok=True)
    b_path.write_text(json.dumps(standalone_budget, indent=2), encoding="utf-8")

    # Compute standalone budget digest so trade_spec matches cleanly
    s_fam = budgets.standalone_family(standalone_budget, "m", "e")
    s_brep = budgets.evaluate(standalone_budget, s_fam)
    s_trade = deepcopy(trade_spec)
    s_trade["budget_digest"] = s_brep["study_digest"]
    # Standalone family has no providers map; adjust required_providers & score_criteria cleanly
    for p in s_trade["profiles"].values():
        p["required_providers"] = []
    t_path = proj / "decisions/phase-f-trade.json"
    t_path.write_text(json.dumps(s_trade, indent=2), encoding="utf-8")

    rc = cli.main(
        [
            "variant-trade",
            "--project-root",
            str(proj),
            "--budgets",
            "decisions/phase-f-budget.json",
            "--trade-offs",
            "decisions/phase-f-trade.json",
            "--output",
            "reports/phase-f-out",
            "--json",
        ]
    )
    assert rc == 0
    assert (proj / "reports/phase-f-out/trade-report.json").is_file()
    assert (proj / "reports/phase-f-out/trade-report.md").is_file()

    # Explorer build with --budgets + --trade-offs renders Pareto & sortable table with valid JS
    rc_exp = cli.main(
        [
            "explore",
            "--project-root",
            str(proj),
            "--records",
            "needs/generic-system.json",
            "--budgets",
            "decisions/phase-f-budget.json",
            "--trade-offs",
            "decisions/phase-f-trade.json",
            "--output",
            "reports/phase-f-explorer",
            "--json",
        ]
    )
    assert rc_exp == 0
    html_path = proj / "reports/phase-f-explorer/index.html"
    assert html_path.is_file()
    assert (proj / "reports/phase-f-explorer/trade-report.md").is_file()
    html_text = html_path.read_text(encoding="utf-8")
    assert "renderParetoSection(" in html_text
    assert "renderSweepsSection(" in html_text

    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script(?![^>]*type=)[^>]*>(.*?)</script>", html_text, flags=re.DOTALL)
        assert scripts
        js_file = tmp_path / "phase_f_explorer_check.mjs"
        js_file.write_text(max(scripts, key=len), encoding="utf-8")
        chk = subprocess.run([node, "--check", str(js_file)], check=False, capture_output=True, text=True)
        assert chk.returncode == 0, f"Explorer JS syntax error: {chk.stderr}"

    # Headless browser check when Chromium/Edge is installed
    browser = next(
        (
            c
            for c in (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                shutil.which("chromium"),
                shutil.which("google-chrome"),
            )
            if c and Path(c).is_file()
        ),
        None,
    )
    if browser:
        ud = tmp_path / "edge-phase-f"
        ud.mkdir()
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={ud}"]
        if sys.platform.startswith("linux"):
            cmd.append("--no-sandbox")
        cmd.extend(["--dump-dom", html_path.resolve().as_uri() + "#Trade%20study"])
        out = subprocess.run(cmd, check=False, capture_output=True, timeout=30)
        assert out.returncode == 0
        dom = out.stdout.decode("utf-8")
        assert "Pareto frontier" in dom
        assert "Pareto status" in dom
        assert "Excluded designs" in dom
        # Verify Pareto SVG renders numeric X and Y axis tick labels
        assert "pareto-tick-x" in dom
        assert "pareto-tick-y" in dom

        # Verify interactive latency ceiling, latency weight slider, and Pareto axis switching via real DOM events
        probe_script = """
<script>
window.addEventListener("load", () => {
  const res = {};
  res.xTicks = [...document.querySelectorAll("#tradeResult svg text.pareto-tick-x")].map(n => n.textContent);
  res.yTicks = [...document.querySelectorAll("#tradeResult svg text.pareto-tick-y")].map(n => n.textContent);
  res.initialCount = document.querySelector(".tradelead small")?.textContent;
  const latW = document.querySelector('input[data-weight="latency_ms"]');
  latW.value = "100";
  latW.dispatchEvent(new Event("input", {bubbles: true}));
  res.wtLatAfter = document.querySelector("#wt-latency_ms")?.textContent;
  res.wtCostAfter = document.querySelector("#wt-cost")?.textContent;
  const latCap = document.querySelector('input[data-ceiling="latency_ms"]');
  latCap.value = "7";
  latCap.dispatchEvent(new Event("input", {bubbles: true}));
  res.afterCap7Count = document.querySelector(".tradelead small")?.textContent;
  res.filterBanner = [...document.querySelectorAll("#tradeResult p.line")].map(n => n.textContent).join(" | ");
  const selX = document.querySelector('select[data-pareto-axis="x"]');
  selX.value = "latency_ms";
  selX.dispatchEvent(new Event("change", {bubbles: true}));
  res.xTicksLatency = [...document.querySelectorAll("#tradeResult svg text.pareto-tick-x")].map(n => n.textContent);
  const pre = document.createElement("pre");
  pre.id = "TRADE_UI_PROBE";
  pre.textContent = JSON.stringify(res);
  document.body.appendChild(pre);
});
</script>
"""
        probe_html = tmp_path / "phase_f_probe.html"
        probe_html.write_text(html_text.replace("</body>", probe_script + "</body>"), encoding="utf-8")
        ud2 = tmp_path / "edge-phase-f-probe"
        ud2.mkdir()
        cmd2 = [browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={ud2}"]
        if sys.platform.startswith("linux"):
            cmd2.append("--no-sandbox")
        cmd2.extend(["--dump-dom", probe_html.resolve().as_uri() + "#Trade%20study"])
        out2 = subprocess.run(cmd2, check=False, capture_output=True, timeout=30)
        assert out2.returncode == 0
        m_probe = re.search(r'<pre id="TRADE_UI_PROBE">(.*?)</pre>', out2.stdout.decode("utf-8"), flags=re.DOTALL)
        assert m_probe, "Interactive trade UI probe output missing"
        import html as _html

        ui = json.loads(_html.unescape(m_probe.group(1)))
        assert len(ui["xTicks"]) >= 3 and all(any(ch.isdigit() for ch in t) for t in ui["xTicks"])
        assert len(ui["yTicks"]) >= 3 and all(any(ch.isdigit() for ch in t) for t in ui["yTicks"])
        assert "8 OF 12 ELIGIBLE" in ui["initialCount"]
        assert "100 (" in ui["wtLatAfter"] and "%" in ui["wtLatAfter"]
        assert "%" in ui["wtCostAfter"]
        assert "4 OF 12 ELIGIBLE" in ui["afterCap7Count"]
        assert "Max Latency" in ui["filterBanner"]
        assert "4 additional candidates excluded" in ui["filterBanner"]
        assert len(ui["xTicksLatency"]) >= 3 and any("5" in t for t in ui["xTicksLatency"])
