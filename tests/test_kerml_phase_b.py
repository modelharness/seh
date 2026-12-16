"""Comprehensive tests for KerML Phase B:
- Safe, deterministic, unit-aware KerML expression evaluator (`kerml_expr.py`, zero eval/exec)
- Parser & resolver support for derived attribute expressions, inherited template formulas,
  `calc def` / `calc` usages, `constraint def` / `assert [not] constraint` / `require constraint`
- Deterministic lint rules `SYS-010` (asserted constraint violation) and `SYS-011` (expression/unit error)
- End-to-end federated Capella + SysML v2 budget roll-up consuming KerML formulas directly
  with expression provenance and `FB-011` / asserted-constraint feasibility gating.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from seh.backends import load_federated_bundle
from seh.backends.capella import CapellaBackend
from seh.backends.sysmlv2 import (
    ExprEvalError,
    Quantity,
    SysMLv2Backend,
    evaluate_expression,
    project_to_ir,
    resolve_files,
)
from seh.backends.sysmlv2.linter_rules import lint_sysmlv2
from seh.federation_budgets import evaluate_federated_codesign

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Unit-Aware KerML Expression Evaluator (Positive & Negative)
# ---------------------------------------------------------------------------


def test_kerml_expr_dimensional_arithmetic_and_builtins() -> None:
    """Pure recursive-descent evaluator computes dimensional SI/ISQ expressions accurately."""
    env: dict[str, Quantity | bool | str] = {
        "mode": "DNN",
        "v": Quantity(1.8, "V"),
        "i": Quantity(10.0, "mA"),
    }

    def lookup(name: str) -> Quantity | bool | str:
        if name in env:
            return env[name]
        raise ExprEvalError(f"Unknown variable '{name}'")

    # Mixed compatible units in addition
    r1 = evaluate_expression("1.2 [ms] + 500 [us]", lookup)
    assert isinstance(r1, Quantity)
    assert r1.value == pytest.approx(1.7)
    assert r1.unit == "ms"

    # Dimensional multiplication + unit conversion cast
    r2 = evaluate_expression("v * i", lookup)
    assert isinstance(r2, Quantity)
    assert r2.value == pytest.approx(0.018)
    assert r2.unit == "W"

    r3 = evaluate_expression("(v * i) [mW]", lookup)
    assert isinstance(r3, Quantity)
    assert r3.value == pytest.approx(18.0)
    assert r3.unit == "mW"

    # Energy & bandwidth derived expressions
    r4 = evaluate_expression("(15 [mW] * 2 [h]) [mWh]", lookup)
    assert isinstance(r4, Quantity)
    assert r4.value == pytest.approx(30.0)
    assert r4.unit == "mWh"

    r5 = evaluate_expression("(64 [KiB] / 1 [s]) [kbps]", lookup)
    assert isinstance(r5, Quantity)
    assert r5.value == pytest.approx(524.288)
    assert r5.unit == "kbps"

    # Unit-aware comparisons & KerML ternary conditional
    assert evaluate_expression("2500 [us] <= 3.0 [ms]", lookup) is True
    assert evaluate_expression("4000 [us] <= 3.0 [ms]", lookup) is False
    assert evaluate_expression("1.0 [s] == 1000 [ms]", lookup) is True
    r6 = evaluate_expression('if mode == "DNN" ? 8.0 [ms] else 3.0 [ms]', lookup)
    assert isinstance(r6, Quantity)
    assert r6.value == pytest.approx(8.0)
    assert r6.unit == "ms"

    # Unit-aware built-ins
    r7 = evaluate_expression("sum(1.0 [ms], 500 [us], 0.0005 [s])", lookup)
    assert isinstance(r7, Quantity)
    assert r7.value == pytest.approx(2.0)
    assert r7.unit == "ms"

    r8 = evaluate_expression("max(10 [mW], 0.02 [W])", lookup)
    assert isinstance(r8, Quantity)
    assert r8.value == pytest.approx(20.0)
    assert r8.unit == "mW"

    r9 = evaluate_expression("sqrt(9.0 [m^2])", lookup)
    assert isinstance(r9, Quantity)
    assert r9.value == pytest.approx(3.0)
    assert r9.unit == "m"

    r10 = evaluate_expression("log10(1000)", lookup)
    assert isinstance(r10, Quantity)
    assert r10.value == pytest.approx(3.0)
    assert r10.unit is None


def test_kerml_expr_rejects_mismatched_dimensions_divzero_and_unsafe_code() -> None:
    """Dimension mismatches, div-by-zero, odd sqrt dims, and Python injection all raise ExprEvalError."""
    def empty_lookup(name: str) -> Quantity:
        raise ExprEvalError(f"Unresolved '{name}'")

    with pytest.raises(ExprEvalError, match="Incompatible dimensions"):
        evaluate_expression("1.2 [ms] + 5.0 [mW]", empty_lookup)
    with pytest.raises(ExprEvalError, match="Incompatible dimensions"):
        evaluate_expression("2.0 [ms] <= 3.0 [KiB]", empty_lookup)
    with pytest.raises(ExprEvalError, match="Division by zero"):
        evaluate_expression("10 [ms] / 0", empty_lookup)
    with pytest.raises(ExprEvalError, match="even dimension exponents"):
        evaluate_expression("sqrt(4.0 [m])", empty_lookup)
    with pytest.raises(ExprEvalError, match="Unknown function"):
        evaluate_expression('__import__("os")', empty_lookup)


# ---------------------------------------------------------------------------
# 2. Calc Defs, Inherited Template Expressions, Assert Constraints & SYS-010/011
# ---------------------------------------------------------------------------


def test_kerml_calc_inherited_formula_and_assert_constraints() -> None:
    """Calc defs, inherited parametric formulas, and assert [not] constraints evaluate cleanly."""
    src = """
    package ParametricDsp {
        private import ScalarValues::*;
        private import ISQ::*;
        private import SI::*;

        calc def ActivePower {
            in v : Real;
            in i : Real;
            return p : Real = (v * i) [mW];
        }

        constraint def LatencyLimit {
            in total : Real;
            in deadline : Real;
            total <= deadline
        }

        part def BaseStage {
            attribute active_power = ActivePower(v = supply_v, i = load_i);
        }

        part dsp_stage : BaseStage {
            attribute supply_v = 1.8 [V];
            attribute load_i = 10 [mA];
            perform action step1 {
                attribute wcet = 1.2 [ms];
            }
            perform action step2 {
                attribute wcet = 1500 [us];
            }
        }

        calc total_latency {
            return dsp_stage.step1.wcet + dsp_stage.step2.wcet;
        }

        assert constraint latency_ok : LatencyLimit {
            in total = total_latency;
            in deadline = 5.0 [ms];
        }

        assert not constraint power_not_excessive {
            dsp_stage.active_power > 50.0 [mW]
        }

        // Unasserted advisory constraint: evaluated as failed, does NOT emit SYS-010
        constraint strict_target {
            dsp_stage.active_power <= 10.0 [mW]
        }
    }
    """
    resolved = resolve_files([("parametric.sysml", src)])
    assert not resolved.syntax_diagnostics
    assert not resolved.semantic_diagnostics

    stage = resolved.symbols["ParametricDsp::dsp_stage"]
    assert stage.attributes["active_power"] == pytest.approx(18.0)
    assert stage.units["active_power"] == "mW"
    assert stage.expressions["active_power"] == "ActivePower(v = supply_v, i = load_i)"

    calc_sym = resolved.symbols["ParametricDsp::total_latency"]
    assert calc_sym.attributes["result"] == pytest.approx(2.7)
    assert calc_sym.units["result"] == "ms"
    assert len(resolved.calc_results) == 1
    assert resolved.calc_results[0]["status"] == "evaluated"

    by_cname = {c["name"]: c for c in resolved.constraint_results}
    assert by_cname["latency_ok"]["status"] == "passed"
    assert by_cname["latency_ok"]["asserted"] is True
    assert by_cname["power_not_excessive"]["status"] == "passed"
    assert by_cname["power_not_excessive"]["negated"] is True
    assert by_cname["strict_target"]["status"] == "failed"
    assert by_cname["strict_target"]["asserted"] is False


def test_kerml_constraint_violation_sys010_and_eval_errors_sys011() -> None:
    """Violated assert constraint emits SYS-010; unit mismatch and expression cycles emit SYS-011."""
    src = """
    package FailingModel {
        part host {
            attribute power = 35.0 [mW];
            attribute bad_sum = 1.0 [ms] + 2.0 [mW];
            attribute loop_a = loop_b + 1;
            attribute loop_b = loop_a + 1;
        }

        assert constraint power_budget {
            host.power <= 25.0 [mW]
        }

        assert constraint {
            host.power <= 10.0 [mW]
        }
    }
    """
    resolved = resolve_files([("failing.sysml", src)])
    assert not resolved.syntax_diagnostics
    sys010 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-010"]
    sys011 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-011"]
    assert len(sys010) == 2
    assert any("power_budget" in d.message for d in sys010)
    assert any("Incompatible dimensions" in d.message for d in sys011)
    assert any("Circular expression dependency" in d.message for d in sys011)

    graph = project_to_ir(resolved, model_digest="fail-digest")
    report = lint_sysmlv2(resolved, graph)
    assert report["by_rule"]["SYS-010"] == 2
    assert report["by_rule"]["SYS-011"] >= 2
    assert report["score"] < 100


# ---------------------------------------------------------------------------
# 3. Federated Capella + SysML v2 Roll-Up Driven by KerML Formulas & FB-011
# ---------------------------------------------------------------------------


def _setup_federated_formula_project(
    tmp_path: Path,
    *,
    load_ma: float = 10.0,
    constraint_expr: str = "host.active_power <= 25.0 [mW]",
) -> tuple[Path, str, str]:
    proj = tmp_path / f"fed_expr_{int(load_ma)}_{abs(hash(constraint_expr)) % 10000}"
    shutil.copytree(REPO_ROOT / "model/Generic System", proj / "model/Generic System")
    shutil.copytree(REPO_ROOT / "config", proj / "config")
    shutil.copytree(REPO_ROOT / "needs", proj / "needs")

    sub_dir = proj / "subsystems/formula_dsp"
    sub_dir.mkdir(parents=True)
    (sub_dir / "dsp.sysml").write_text(
        f"""
        package FormulaDsp {{
            private import ScalarValues::*;
            private import SI::*;

            calc def PowerCalc {{
                in v : Real;
                in i : Real;
                return (v * i) [mW];
            }}

            part def BaseDsp {{
                attribute active_power = PowerCalc(v = supply_v, i = load_i);
            }}

            part host : BaseDsp {{
                attribute supply_v = 1.8 [V];
                attribute load_i = {load_ma} [mA];
                perform action step1 {{
                    attribute wcet = 1.2 [ms];
                }}
                perform action step2 {{
                    attribute wcet = 800 [us];
                }}
            }}

            calc total_wcet {{
                return host.step1.wcet + host.step2.wcet;
            }}

            assert constraint power_envelope {{
                {constraint_expr}
            }}
        }}
        """,
        encoding="utf-8",
    )

    cap = CapellaBackend()
    root_graph = cap.project(cap.model_context(proj))
    pa_node_id = sorted(
        eid for eid, el in root_graph.elements.items() if el.get("layer") == "PA" and el.get("nature") == "NODE"
    )[0]
    pa_fn_id = sorted(
        eid for eid, el in root_graph.elements.items() if el.get("layer") == "PA" and el.get("category") == "function"
    )[0]

    (proj / "config/boundary.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bindings": [
                    {
                        "id": "bnd-ref-formula",
                        "kind": "refines_component",
                        "system_model_id": "system",
                        "system_element_id": pa_node_id,
                        "subsystem_model_id": "subsys:formula_dsp",
                        "subsystem_element_id": "FormulaDsp::host",
                        "description": "Refine PA node with formula-driven SysML subsystem",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    model_toml = proj / "config/model.toml"
    model_toml.write_text(
        model_toml.read_text(encoding="utf-8")
        + """
[[subsystems]]
id = "formula_dsp"
backend = "sysmlv2"
entrypoint = "subsystems/formula_dsp/dsp.sysml"
boundary_contract = "config/boundary.json"
""",
        encoding="utf-8",
    )
    return proj, pa_node_id, pa_fn_id


def _build_study_and_mapping(pa_node_id: str, pa_fn_id: str) -> tuple[dict[str, object], dict[str, object]]:
    study: dict[str, object] = {
        "schema_version": 1,
        "basis": "KerML Phase B formula-driven co-design study",
        "default_reserve_pct": 15,
        "resources": {
            "power_mw": {"label": "Active Power", "unit": "mW"},
        },
        "node_capacities": {
            pa_node_id: {"reserve_pct": 15, "capacity": {"power_mw": 50.0}},
        },
        "function_demands": {
            pa_fn_id: {"wcet_ms": 5.0, "demand": {"power_mw": 5.0}},
        },
        "latency_chains": {
            "chain-1": {
                "label": "Audio Processing Chain",
                "functions": [pa_fn_id],
                "deadline_ms": 4.0,
            }
        },
    }
    mapping: dict[str, object] = {
        "schema_version": 1,
        "coverage_mode": "partial",
        "declared_modes": ["Everyday"],
        "mode_chains": {"Everyday": "chain-1"},
        "mappings": [
            {
                "id": "map-calc-wcet",
                "system_element_id": pa_fn_id,
                "metric": "wcet_ms",
                "target_unit": "ms",
                "mode": "Everyday",
                "scope": "active",
                "aggregation": "replace_sequential_sum",
                "contributions": [
                    {
                        "model_id": "subsys:formula_dsp",
                        "element_id": "FormulaDsp::total_wcet",
                        "field": "result",  # 1.2 [ms] + 800 [us] = 2.0 [ms]
                    }
                ],
            },
            {
                "id": "map-formula-power",
                "system_element_id": pa_fn_id,
                "metric": "power_mw",
                "target_unit": "mW",
                "mode": "Everyday",
                "scope": "active",
                "aggregation": "replace_sum",
                "contributions": [
                    {
                        "model_id": "subsys:formula_dsp",
                        "element_id": "FormulaDsp::host",
                        "field": "active_power",  # PowerCalc(1.8 [V], load_i)
                    }
                ],
            },
        ],
    }
    return study, mapping


def test_federated_codesign_consumes_kerml_formulas_and_enforces_constraints(tmp_path: Path) -> None:
    """Federated co-design rolls up KerML calc/formula values, preserves expression provenance, and gates constraints."""
    # Case 1: Nominal passing case (18.0 mW <= 25.0 mW, 2.0 ms <= 4.0 ms)
    proj_ok, pa_node_id, pa_fn_id = _setup_federated_formula_project(tmp_path, load_ma=10.0)
    study, mapping = _build_study_and_mapping(pa_node_id, pa_fn_id)

    # Also verify SysMLv2Backend.inspect surfaces calc_results & constraint_results
    insp = SysMLv2Backend().inspect(proj_ok / "subsystems/formula_dsp")
    assert len(insp["calc_results"]) == 1
    assert insp["calc_results"][0]["value"] == pytest.approx(2.0)
    assert insp["calc_results"][0]["unit"] == "ms"
    assert insp["constraint_results"][0]["status"] == "passed"

    bundle_ok = load_federated_bundle(proj_ok)
    res_ok = evaluate_federated_codesign(bundle_ok, study, mapping)
    assert res_ok["status"] == "passed"
    assert res_ok["passed"] is True
    assert res_ok["codesign"]["chains"]["chain-1"]["total_ms"] == pytest.approx(2.0)
    power_map = next(m for m in res_ok["contributions"] if m["id"] == "map-formula-power")
    assert power_map["canonical_value"] == pytest.approx(18.0)
    assert power_map["contributions"][0]["expression"] == "PowerCalc(v = supply_v, i = load_i)"
    wcet_map = next(m for m in res_ok["contributions"] if m["id"] == "map-calc-wcet")
    assert wcet_map["contributions"][0]["expression"] == "host.step1.wcet + host.step2.wcet"
    assert len(res_ok["subsystem_constraints"]) == 1
    assert res_ok["subsystem_constraints"][0]["status"] == "passed"
    assert not res_ok["constraint_violations"]

    # Case 2: Violated asserted KerML constraint (36.0 mW > 25.0 mW, even though < 50 mW PA node cap!)
    proj_fail, pa_node_2, pa_fn_2 = _setup_federated_formula_project(tmp_path, load_ma=20.0)
    study2, mapping2 = _build_study_and_mapping(pa_node_2, pa_fn_2)
    res_fail = evaluate_federated_codesign(load_federated_bundle(proj_fail), study2, mapping2)
    assert res_fail["status"] == "failed"
    assert res_fail["passed"] is False
    assert res_fail["graph_feasible"] is False
    assert res_fail["recommendation_eligible"] is False
    assert len(res_fail["constraint_violations"]) == 1
    assert res_fail["constraint_violations"][0]["name"] == "power_envelope"

    # Case 3: Dimensional error inside asserted KerML constraint -> indeterminate + FB-011!
    proj_err, pa_node_3, pa_fn_3 = _setup_federated_formula_project(
        tmp_path,
        load_ma=10.0,
        constraint_expr="host.active_power <= 5.0 [ms]",
    )
    study3, mapping3 = _build_study_and_mapping(pa_node_3, pa_fn_3)
    res_err = evaluate_federated_codesign(load_federated_bundle(proj_err), study3, mapping3)
    assert res_err["status"] == "indeterminate"
    assert res_err["passed"] is False
    assert any(f["code"] == "FB-011" for f in res_err["indeterminate_findings"])


# ---------------------------------------------------------------------------
# 4. Mandatory Regression Tests from SEH-KerML-review-c022363
# ---------------------------------------------------------------------------


def test_review_p1_inherited_assertions_per_usage_transitive_and_default_override(tmp_path: Path) -> None:
    """P1.1: Inherited assertions evaluate per usage (opposite outcomes, transitive :>, failing default overridden)."""
    # 4a. Two usages with opposite outcomes + transitive specialization (`SubStage :> Stage`)
    src = """
    package UsageAssertions {
        part def Stage {
            attribute t = 1 [ms];
            assert constraint lim { t <= 2 [ms] }
        }
        part def SubStage :> Stage;

        part p_pass : Stage {
            attribute :>> t = 1.5 [ms];
        }
        part p_fail : Stage {
            attribute :>> t = 8 [ms];
        }
        part p_trans_fail : SubStage {
            attribute :>> t = 5 [ms];
        }
    }
    """
    resolved = resolve_files([("usage.sysml", src)])
    assert not resolved.syntax_diagnostics
    by_usage = {c["usage_id"]: c for c in resolved.constraint_results}
    assert set(by_usage.keys()) == {
        "UsageAssertions::p_pass",
        "UsageAssertions::p_fail",
        "UsageAssertions::p_trans_fail",
    }
    assert by_usage["UsageAssertions::p_pass"]["status"] == "passed"
    assert by_usage["UsageAssertions::p_pass"]["declaration_id"] == "UsageAssertions::Stage::lim"
    assert by_usage["UsageAssertions::p_fail"]["status"] == "failed"
    assert by_usage["UsageAssertions::p_fail"]["declaration_id"] == "UsageAssertions::Stage::lim"
    assert by_usage["UsageAssertions::p_trans_fail"]["status"] == "failed"
    assert by_usage["UsageAssertions::p_trans_fail"]["declaration_id"] == "UsageAssertions::Stage::lim"
    sys010 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-010"]
    assert len(sys010) == 2

    # 4b. Reversed default (failing default t = 8 [ms] on Stage, but every concrete usage overrides to 1 [ms] -> PASS, 0 SYS-010!)
    src_rev = """
    package ReversedDefault {
        part def Stage {
            attribute t = 8 [ms];
            assert constraint lim { t <= 2 [ms] }
        }
        part p_ok_1 : Stage {
            attribute :>> t = 1 [ms];
        }
        part p_ok_2 : Stage {
            attribute :>> t = 1.5 [ms];
        }
    }
    """
    res_rev = resolve_files([("rev.sysml", src_rev)])
    assert not res_rev.syntax_diagnostics
    assert not [d for d in res_rev.semantic_diagnostics if d.code == "SYS-010"]
    assert len(res_rev.constraint_results) == 2
    assert all(c["status"] == "passed" for c in res_rev.constraint_results)

    # 4c. Federation surfaces inherited usage failure with both declaration_id and usage_id
    cond = (
        "true } part def Stage { attribute t = 1 [ms]; assert constraint lim { t <= 2 [ms] } } "
        "part p : Stage { attribute :>> t = 8 [ms];"
    )
    proj, pa_node, pa_fn = _setup_federated_formula_project(tmp_path, constraint_expr=cond)
    study, mapping = _build_study_and_mapping(pa_node, pa_fn)
    fed = evaluate_federated_codesign(load_federated_bundle(proj), study, mapping)
    assert fed["status"] == "failed"
    assert fed["recommendation_eligible"] is False
    viol = next(c for c in fed["constraint_violations"] if c["name"] == "lim")
    assert viol["declaration_id"] == "FormulaDsp::Stage::lim"
    assert viol["usage_id"] == "FormulaDsp::p"


def test_review_p1_missing_unresolved_and_malformed_assertions_block_recommendation(tmp_path: Path) -> None:
    """P1.2: Unresolved assertion type, empty body, and malformed expr become indeterminate + FB-011; advisory empty stays non-blocking."""
    for label, extra in (
        ("missing_type", "true } assert constraint missing : MissingType {"),
        ("empty_body", "true } assert constraint empty_assert {"),
        ("malformed_expr", "true } assert constraint bad_expr { 1 + * 2"),
    ):
        proj, pa_node, pa_fn = _setup_federated_formula_project(tmp_path / label, constraint_expr=extra)
        study, mapping = _build_study_and_mapping(pa_node, pa_fn)
        fed = evaluate_federated_codesign(load_federated_bundle(proj), study, mapping)
        assert fed["status"] == "indeterminate", f"{label} expected indeterminate, got {fed['status']}"
        assert fed["passed"] is False
        assert fed["recommendation_eligible"] is False
        assert any(f["code"] == "FB-011" for f in fed["indeterminate_findings"])

    # Unasserted advisory constraint with empty body must NOT block recommendation
    proj_adv, pa_node_a, pa_fn_a = _setup_federated_formula_project(
        tmp_path / "advisory_empty",
        constraint_expr="true } constraint advisory_empty {",
    )
    study_a, mapping_a = _build_study_and_mapping(pa_node_a, pa_fn_a)
    fed_adv = evaluate_federated_codesign(load_federated_bundle(proj_adv), study_a, mapping_a)
    assert fed_adv["status"] == "passed"
    assert fed_adv["recommendation_eligible"] is True
    adv_row = next(c for c in fed_adv["subsystem_constraints"] if c["name"] == "advisory_empty")
    assert adv_row["asserted"] is False
    assert adv_row["status"] == "unevaluated"


def test_review_p1_full_numerical_precision_and_json_roundtrip(tmp_path: Path) -> None:
    """P1.3: Tiny positive/negative quantities (1e-10 J, -1e-10 J) preserve full precision across IR, JSON, and budgets."""
    src = """
    package TinyEnergy {
        part host {
            attribute E_pos = 1 [mW] * 100 [ns];
            attribute E_neg = -1 [mW] * 100 [ns];
            attribute E_pj = (1 [mW] * 100 [ns]) [pJ];
        }
        assert constraint pos_ok { host.E_pos > 0 [J] }
        assert constraint neg_ok { host.E_neg < 0 [J] }
        assert constraint eq_ok { host.E_pos == 100 [pJ] }
    }
    """
    resolved = resolve_files([("tiny.sysml", src)])
    assert not resolved.syntax_diagnostics
    assert not resolved.semantic_diagnostics
    assert all(c["status"] == "passed" for c in resolved.constraint_results)

    graph = project_to_ir(resolved, model_digest="tiny-digest")
    raw_json = json.dumps(graph.elements["TinyEnergy::host"]["attributes"])
    attrs = json.loads(raw_json)
    assert attrs["E_pos"] > 0.0
    assert attrs["E_pos"] == pytest.approx(1e-10)
    assert attrs["E_neg"] < 0.0
    assert attrs["E_neg"] == pytest.approx(-1e-10)
    assert attrs["E_pj"] == pytest.approx(100.0)
    assert attrs["_units"]["E_pos"] == "J"

    # Also verify downstream federation budget consumer preserves tiny nonzero values
    proj, pa_node, pa_fn = _setup_federated_formula_project(tmp_path / "tiny_fed", load_ma=10.0)
    dsp_file = proj / "subsystems/formula_dsp/dsp.sysml"
    dsp_file.write_text(
        dsp_file.read_text(encoding="utf-8").replace(
            "attribute load_i = 10.0 [mA];",
            "attribute load_i = 10.0 [mA];\n                attribute pulse_energy = 1 [mW] * 100 [ns];",
        ),
        encoding="utf-8",
    )
    study, mapping = _build_study_and_mapping(pa_node, pa_fn)
    study["resources"]["energy_j"] = {"label": "Pulse Energy", "unit": "J"}  # type: ignore[index]
    study["node_capacities"][pa_node]["capacity"]["energy_j"] = 1.0  # type: ignore[index]
    study["function_demands"][pa_fn]["demand"]["energy_j"] = 0.0  # type: ignore[index]
    mapping["mappings"].append(  # type: ignore[attr-defined]
        {
            "id": "map-tiny-energy",
            "system_element_id": pa_fn,
            "metric": "energy_j",
            "target_unit": "J",
            "mode": "Everyday",
            "scope": "active",
            "aggregation": "replace_sum",
            "contributions": [
                {"model_id": "subsys:formula_dsp", "element_id": "FormulaDsp::host", "field": "pulse_energy"}
            ],
        }
    )
    fed = evaluate_federated_codesign(load_federated_bundle(proj), study, mapping)
    assert fed["status"] == "passed"
    e_row = next(m for m in fed["contributions"] if m["id"] == "map-tiny-energy")
    assert e_row["canonical_value"] > 0.0
    assert e_row["canonical_value"] == pytest.approx(1e-10)


def test_review_p2_expression_ref_indexing_and_cross_file_rename(tmp_path: Path) -> None:
    """P2.1: Expression refs & calc calls are indexed; cross-file rename preserves values, IDs, shadowing, and comments."""
    from seh import evidence as ev_mod
    from seh.backends.sysmlv2 import apply_sysmlv2_proposal, resolve_path
    from seh.inspection import hashes as dir_hashes

    ws = tmp_path / "rename_ws"
    (ws / "model").mkdir(parents=True)
    (ws / "config").mkdir(parents=True)

    (ws / "model" / "defs.sysml").write_text(
        """package Defs {
    calc def ScalePower {
        @seh::id { value = "id-scale-power"; }
        in x : Real;
        return x * 2;
    }
    part host {
        @seh::id { value = "id-host"; }
        attribute E = 1 [mW] * 100 [ns];
    }
}
""",
        encoding="utf-8",
    )
    (ws / "model" / "checks.sysml").write_text(
        """package Checks {
    private import Defs::*;
    // Comment mentioning host and ScalePower must remain untouched.
    calc def ShadowTest {
        in host : Real;
        return host + 1;
    }
    part checker {
        attribute doubled = ScalePower(x = host.E);
    }
    assert constraint energy_positive {
        host.E > 0 [J]
    }
}
""",
        encoding="utf-8",
    )
    h = dir_hashes(ws / "model")
    (ws / "config" / "manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in sorted(h.items())]}, indent=2),
        encoding="utf-8",
    )
    (ws / "config" / "model.toml").write_text(
        '[reference_model]\nname = "RenameExpr"\nbackend = "sysmlv2"\n'
        'entrypoint = "model/defs.sysml"\nmanifest = "config/manifest.json"\n\n'
        '[workspace]\nwork_directory = "work"\nreports_directory = "reports"\n',
        encoding="utf-8",
    )

    before = resolve_path(ws / "model")
    assert any(r.target_id == "id-host" and r.file == "checks.sysml" and r.ref_kind == "expr" for r in before.references)
    assert any(
        r.target_id == "id-scale-power" and r.file == "checks.sysml" and r.ref_kind == "expr_calc"
        for r in before.references
    )

    base_digest = ev_mod.digest(h)
    proposal = {
        "schema_version": 1,
        "id": "PROP-RENAME-EXPR-1",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {"id": "OP-1", "action": "rename_element", "target_id": "id-host", "name": "pulseHost"},
            {"id": "OP-2", "action": "rename_element", "target_id": "id-scale-power", "name": "DoubleEnergy"},
        ],
    }
    receipt = apply_sysmlv2_proposal(ws, None, proposal, "renamed-expr", allow_draft=True, standalone=True)
    assert len(receipt["outcomes"]) == 2
    assert receipt["after_digest"] != base_digest

    edited_checks = (ws / "work" / "renamed-expr" / "project" / "checks.sysml").read_text(encoding="utf-8")
    assert "// Comment mentioning host and ScalePower must remain untouched." in edited_checks
    assert "in host : Real;" in edited_checks
    assert "return host + 1;" in edited_checks
    assert "DoubleEnergy(x = pulseHost.E)" in edited_checks
    assert "pulseHost.E > 0 [J]" in edited_checks

    after = resolve_path(ws / "work" / "renamed-expr" / "project")
    assert not after.syntax_diagnostics
    assert not after.semantic_diagnostics
    assert "id-host" in after.symbols and after.symbols["id-host"].name == "pulseHost"
    assert "id-scale-power" in after.symbols and after.symbols["id-scale-power"].name == "DoubleEnergy"
    assert after.symbols["Checks::checker"].attributes["doubled"] == pytest.approx(2e-10)
    assert after.constraint_results[0]["status"] == "passed"


def test_review_p2_non_real_power_emits_sys011_and_indeterminate_federation(tmp_path: Path) -> None:
    """P2.2: Non-real powers (dimensionless and dimensioned) emit SYS-011 instead of TypeError and block federation."""
    src = """
    package NonReal {
        part host {
            attribute c_dimless = (-1) ** 0.5;
            attribute c_dim = (-4.0 [m^2]) ** 0.5;
        }
    }
    """
    resolved = resolve_files([("nonreal.sysml", src)])
    assert not resolved.syntax_diagnostics
    sys011 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-011"]
    assert len(sys011) == 2
    assert all("Non-real power" in d.message for d in sys011)

    proj, pa_node, pa_fn = _setup_federated_formula_project(
        tmp_path / "nonreal_fed",
        constraint_expr="((-1) ** 0.5) > 0",
    )
    study, mapping = _build_study_and_mapping(pa_node, pa_fn)
    fed = evaluate_federated_codesign(load_federated_bundle(proj), study, mapping)
    assert fed["status"] == "indeterminate"
    assert fed["passed"] is False
    assert fed["recommendation_eligible"] is False
    assert any(f["code"] == "FB-011" for f in fed["indeterminate_findings"])
