"""Unit tests for Explorer v2 parametric UI (domain-agnostic budgets + trade studies)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace

from seh import budgets, explorer, trades

REPO = Path(__file__).resolve().parents[2]


def _satellite_v2_budget_study(family_digest: str) -> dict:
    return {
        "schema_version": 2,
        "family_digest": family_digest,
        "basis": "Synthetic CubeSat power/data parametric study.",
        "model": {
            "name": "cubesat_power_data_v2",
            "weight_field": "duty_pct",
            "weight_total": 100,
            "product_fields": {
                "bus_mass_kg": {"label": "Bus dry mass", "unit": "kg", "positive": True},
                "battery_wh": {"label": "Battery capacity", "unit": "Wh", "positive": True},
            },
            "mode_fields": {
                "duty_pct": {"label": "Orbit duty", "unit": "%", "positive": False, "required": True},
                "power_w": {"label": "Power draw", "unit": "W", "positive": True, "required": False},
                "data_mbps": {"label": "Data rate", "unit": "Mbps", "positive": False, "required": False},
            },
            "metrics": {
                "peak_power_w": {
                    "label": "Peak power",
                    "unit": "W",
                    "direction": "min",
                    "positive_limit": True,
                    "formula": {"kind": "mode_max", "mode_field": "power_w"},
                },
                "avg_power_w": {
                    "label": "Orbit average power",
                    "unit": "W",
                    "direction": "min",
                    "positive_limit": True,
                    "formula": {"kind": "mode_weighted_mean", "mode_field": "power_w"},
                },
                "endurance_h": {
                    "label": "Eclipse endurance",
                    "unit": "h",
                    "direction": "max",
                    "positive_limit": True,
                    "formula": {
                        "kind": "ratio_product_to_weighted_mean",
                        "product_field": "battery_wh",
                        "mode_field": "power_w",
                    },
                },
                "bus_mass_kg": {
                    "label": "Bus mass",
                    "unit": "kg",
                    "direction": "min",
                    "positive_limit": True,
                    "formula": {"kind": "product_field", "product_field": "bus_mass_kg"},
                },
            },
        },
        "products": {
            "ProdA": {
                "fields": {"bus_mass_kg": 4.2, "battery_wh": 40.0},
                "limits": {"peak_power_w": 15.0, "avg_power_w": 8.0, "endurance_h": 6.0, "bus_mass_kg": 5.0},
                "modes": {
                    "Everyday": {"duty_pct": 70, "power_w": 4.0, "data_mbps": 1.0},
                    "Beam": {"duty_pct": 30, "power_w": 10.0, "data_mbps": 12.0},
                },
            },
            "ProdB": {
                "fields": {"bus_mass_kg": 4.8, "battery_wh": 55.0},
                "limits": {"peak_power_w": 15.0, "avg_power_w": 8.0, "endurance_h": 6.0, "bus_mass_kg": 5.0},
                "modes": {
                    "Everyday": {"duty_pct": 60, "power_w": 4.5, "data_mbps": 1.0},
                    "Beam": {"duty_pct": 25, "power_w": 11.0, "data_mbps": 12.0},
                    "DNN": {"duty_pct": 15, "power_w": 14.0, "data_mbps": 20.0},
                },
            },
        },
    }


def _satellite_v2_trade_options(budget_digest: str) -> dict:
    return {
        "schema_version": 2,
        "budget_digest": budget_digest,
        "basis": "Synthetic CubeSat bus trade study.",
        "base_attributes": {
            "ProdA": {"cost_kusd": 120.0},
            "ProdB": {"cost_kusd": 165.0},
        },
        "upgrade_axes": [
            {
                "id": "battery_pack",
                "options": [
                    {"id": "std_batt", "deltas": {}},
                    {"id": "ext_batt", "deltas": {"fields.battery_wh": 20.0, "fields.bus_mass_kg": 0.4, "attributes.cost_kusd": 18.0}},
                ],
            }
        ],
        "score_criteria": {
            "cost_kusd": {"label": "Unit cost (kUSD)", "source": "attribute:cost_kusd", "direction": "min", "bounds": [100, 220]},
            "endurance_h": {"label": "Endurance (h)", "source": "metric:endurance_h", "direction": "max", "bounds": [5, 14]},
            "bus_mass_kg": {"label": "Bus mass (kg)", "source": "metric:bus_mass_kg", "direction": "min", "bounds": [3.5, 6.0]},
            "providers": {"label": "Payload modes", "source": "product:provider_count", "direction": "max", "bounds": [1, 2]},
        },
        "profiles": {
            "EnduranceFirst": {
                "weights": {"cost_kusd": 20, "endurance_h": 50, "bus_mass_kg": 20, "providers": 10},
                "required_providers": [],
                "ceilings": {"cost_kusd": 200.0},
                "floors": {"endurance_h": 7.0},
            },
            "LowCost": {
                "weights": {"cost_kusd": 60, "endurance_h": 20, "bus_mass_kg": 15, "providers": 5},
                "required_providers": ["Beam"],
                "ceilings": {"cost_kusd": 160.0},
                "floors": {},
            },
        },
    }


def test_explorer_v2_parametric_bundle_and_js_parity(tmp_path: Path) -> None:
    # Test pure Python + Explorer HTML rendering with a v2 parametric CubeSat model.
    fake_family = {
        "providers": {
            "Beam": {"component": "c1", "function": "f1", "requires": ["REQ-1"]},
            "DNN": {"component": "c2", "function": "f2", "requires": ["REQ-2"]},
        },
        "common": ["f0", "f3"],
        "dispatch": "fd",
        "products": [
            {
                "id": "ProdA",
                "family_digest": "a" * 64,
                "configuration_digest": "b" * 64,
                "providers": ["Beam"],
                "default": "Beam",
                "modes": {"Everyday": ["f0", "f3"], "Beam": ["f0", "f1", "f3"]},
                "capabilities": ["REQ-1"],
                "exchanges": [],
                "excluded": [],
                "traces": [],
                "criteria": [],
            },
            {
                "id": "ProdB",
                "family_digest": "a" * 64,
                "configuration_digest": "c" * 64,
                "providers": ["Beam", "DNN"],
                "default": "DNN",
                "modes": {"Everyday": ["f0", "f3"], "Beam": ["f0", "f1", "f3"], "DNN": ["f0", "f2", "f3"]},
                "capabilities": ["REQ-1", "REQ-2"],
                "exchanges": [],
                "excluded": [],
                "traces": [],
                "criteria": [],
            },
        ],
    }

    study_spec = _satellite_v2_budget_study("a" * 64)
    budget_report = budgets.evaluate(study_spec, fake_family)
    assert budget_report["within_limits"] is True
    assert budget_report["model"]["name"] == "cubesat_power_data_v2"

    trade_spec = _satellite_v2_trade_options(budget_report["study_digest"])
    trade_report = trades.evaluate(trade_spec, fake_family, budget_report)
    assert trade_report["profiles"]["EnduranceFirst"]["status"] == "draft"
    assert len(trade_report["profiles"]["EnduranceFirst"]["leading_candidates"]) >= 1

    # Verify v2 template emitted cleanly with model.
    v2_tmpl = budgets.template(fake_family, model=budget_report["model"])
    assert v2_tmpl["schema_version"] == 2
    assert v2_tmpl["model"]["name"] == "cubesat_power_data_v2"
    assert set(v2_tmpl["products"]["ProdA"]["fields"]) == {"bus_mass_kg", "battery_wh"}

    # Verify explorer.html embeds valid JS syntax and evaluates v2 formulas identically to Python.
    html = (REPO / "src/seh/explorer.html").read_text(encoding="utf-8")
    assert "HEARING_AID_V1_MODEL" in html
    assert "evalFormula" in html
    assert "data-ceiling" in html
    assert "data-floor" in html

    # If node is installed, validate full JS syntax and execute evalFormula on the v2 model!
    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.DOTALL)
        main_js = max(scripts, key=len)
        check_js = tmp_path / "check_syntax.mjs"
        check_js.write_text(main_js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(check_js)], capture_output=True, text=True)
        assert proc.returncode == 0, f"explorer.html JS syntax error: {proc.stderr}"

        # Also extract and run evalFormula against Python budgets.evaluate results!
        m = re.search(r"function evalFormula\b.*?\n\}", main_js, flags=re.DOTALL)
        assert m is not None
        harness = (
            m.group(0)
            + "\nconst study = "
            + json.dumps(study_spec)
            + ";\n"
            + """
const out = {};
for (const [pid, prod] of Object.entries(study.products)) {
  const modes = Object.values(prod.modes);
  const wmeans = {};
  out[pid] = {};
  for (const [mk, mdef] of Object.entries(study.model.metrics)) {
    out[pid][mk] = evalFormula(mdef.formula, prod.fields, modes, study.model.weight_field, study.model.weight_total, wmeans);
  }
}
console.log(JSON.stringify(out));
"""
        )
        run_proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True)
        js_vals = json.loads(run_proc.stdout)
        for pid in ("ProdA", "ProdB"):
            for mk, check in budget_report["products"][pid]["checks"].items():
                assert abs(js_vals[pid][mk] - check["value"]) < 1e-9


def test_explorer_generate_with_v2_study_on_hearing_fixture(tmp_path: Path, monkeypatch) -> None:
    """Exercise explorer.generate end-to-end with a v2 parametric study and trade-offs."""
    # Use the existing hearing-demo fixtures via an isolated copy, swapping in v2 budgets & trades.
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text(
        '[reference_model]\nname = "HearingAid"\nentrypoint = "model/HearingAid/HearingAid.aird"\n\n[workspace]\nwork_directory = "work"\n',
        encoding="utf-8",
    )
    # Build minimal valid model using reporting-seed so model_context works cleanly.
    src_seed = REPO / "tests/fixtures/reporting-seed"
    model_dir = root / "model/HearingAid"
    model_dir.mkdir(parents=True)
    (model_dir / ".project").write_text("<projectDescription><name>HearingAid</name></projectDescription>", encoding="utf-8")
    (model_dir / "HearingAid.aird").write_text("<DAnalysis/>", encoding="utf-8")
    capella_files = list(src_seed.rglob("*.capella"))
    if capella_files:
        shutil.copyfile(capella_files[0], model_dir / "HearingAid.capella")
    else:
        (model_dir / "HearingAid.capella").write_text('<root id="root-1" name="HearingAid"/>', encoding="utf-8")

    from seh import lifecycle
    from seh.inspection import hashes
    lifecycle.publish(root, "wc", model_dir, "HearingAid.aird", hashes(model_dir), "test")

    records = {
        "schema_version": 1,
        "sources": [{"id": "S1", "status": "draft", "kind": "user_statement", "locator": "t", "excerpt": "e"}],
        "assumptions": [],
        "needs": [{"id": "N1", "status": "draft", "statement": "n", "source_ids": ["S1"], "assumption_ids": []}],
        "requirements": [{"id": "R1", "status": "draft", "statement": "r", "need_ids": ["N1"], "source_ids": ["S1"], "assumption_ids": [], "acceptance_criteria": ["c1"]}],
        "decisions": [],
        "links": [],
    }
    (root / "records.json").write_text(json.dumps(records), encoding="utf-8")

    fake_family = {
        "providers": {"Beam": {"component": "c1", "function": "f1", "requires": ["R1"]}, "DNN": {"component": "c2", "function": "f2", "requires": ["R1"]}},
        "common": ["f0"],
        "dispatch": "fd",
        "products": [
            {"id": "ProdA", "family_digest": "a" * 64, "configuration_digest": "b" * 64, "providers": ["Beam"], "default": "Beam", "modes": {"Everyday": ["f0"], "Beam": ["f0", "f1"]}, "capabilities": ["R1"], "exchanges": [], "excluded": [], "traces": [], "criteria": []},
            {"id": "ProdB", "family_digest": "a" * 64, "configuration_digest": "c" * 64, "providers": ["Beam", "DNN"], "default": "DNN", "modes": {"Everyday": ["f0"], "Beam": ["f0", "f1"], "DNN": ["f0", "f2"]}, "capabilities": ["R1"], "exchanges": [], "excluded": [], "traces": [], "criteria": []},
        ],
    }
    import seh.variants as variants_mod
    monkeypatch.setattr(variants_mod, "compile_family", lambda spec, data: fake_family)

    (root / "family.json").write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    b_spec = _satellite_v2_budget_study("a" * 64)
    (root / "budgets-v2.json").write_text(json.dumps(b_spec), encoding="utf-8")
    b_rep = budgets.evaluate(b_spec, fake_family)
    t_spec = _satellite_v2_trade_options(b_rep["study_digest"])
    (root / "trade-v2.json").write_text(json.dumps(t_spec), encoding="utf-8")

    args = SimpleNamespace(
        output=Path("reports/v2-explorer"),
        records=Path("records.json"),
        workcopy="wc",
        strict=False,
        results=[],
        require_verified=False,
        variants=Path("family.json"),
        budgets=Path("budgets-v2.json"),
        trade_offs=Path("trade-v2.json"),
        deployment=False,
        require_within_budget=True,
        native_report=None,
    )
    summary = explorer.generate(root, args)
    assert summary["passed"] is True
    assert summary["budget_status"] == {"ProdA": "within", "ProdB": "within"}
    assert "EnduranceFirst" in summary["trade_leaders"]
    tmpl = json.loads((root / "reports/v2-explorer/budget-template.json").read_text(encoding="utf-8"))
    assert tmpl["schema_version"] == 2
    assert tmpl["model"]["name"] == "cubesat_power_data_v2"
    html_out = (root / "reports/v2-explorer/index.html").read_text(encoding="utf-8")
    assert "cubesat_power_data_v2" in html_out
