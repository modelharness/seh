"""Standalone core tests for SYS-11 (core fixture), SYS-12 (cross-boundary budgets), and SYS-13 (impact & set_attribute).

All tests run cleanly on a bare core checkout without ``work/seh-examples`` by
staging ``model/Generic System/`` alongside synthetic SysML v2 subsystems in ``tmp_path``.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from seh import cli, federation_budgets, federation_impact
from seh.backends.sysmlv2 import writer as sysml_writer
from seh.inspection import InspectionError

REPO_ROOT = Path(__file__).resolve().parents[1]

# Real Generic System PA UUIDs
NODE_1 = "53d77a6d-752f-54a2-8e05-36be25721b1f"
NODE_2 = "590216ea-5688-55f8-b65b-dda6e108defd"
NODE_3 = "86b5ddda-e240-5f01-83b5-a1ada796434c"
FN_1 = "4769d9ec-54d1-5f86-9c6c-50748ca9439a"
FN_2 = "355ca376-8b2e-59f3-8120-a89f406357b9"
FN_3 = "6976674c-61ab-53a4-95d6-113d44aeeb11"
LINK_1 = "6379b7df-aa4c-51ae-b649-b72fd4199804"
LINK_2 = "695b9e66-c9a5-5768-94d8-da0606984952"
FN2_IN_PORT = "f1e987fd-198e-5f34-b385-f0fee48faff9"  # Exchange Item 1
FN2_OUT_PORT = "814aaa41-e6c6-5f63-a2f1-ceeec6a3d646"  # Exchange Item 3


def _stage_core_federated_project(
    tmp_path: Path,
    *,
    step2_us: int | None = 2300,
    step2_unit: str = "us",
    compute_mmacs: float = 140.0,
    sram_resident_kib: float = 256.0,
    sram_scratch_kib: float = 128.0,
    incompatible_item: bool = False,
) -> Path:
    """Create an isolated Generic System + SysML v2 subsystem project inside tmp_path."""
    proj = tmp_path / "fed_core"
    shutil.copytree(REPO_ROOT / "model" / "Generic System", proj / "model" / "Generic System")
    shutil.copytree(REPO_ROOT / "config", proj / "config")
    shutil.copytree(REPO_ROOT / "needs", proj / "needs")

    item_in = "WrongPacket" if incompatible_item else "Exchange Item 1"
    step2_attr = (
        f"            attribute execution_time = {step2_us} [{step2_unit}];\n"
        if step2_us is not None
        else "            // execution_time intentionally omitted for missing-metric test\n"
    )
    sysml_dir = proj / "subsystems" / "compute_core"
    sysml_dir.mkdir(parents=True)
    (sysml_dir / "compute_core.sysml").write_text(
        f"""package ComputeCore {{
    item def '{item_in}';
    item def 'Exchange Item 3';

    port def InPortDef {{
        in item data : '{item_in}';
    }}
    port def OutPortDef {{
        out item result : 'Exchange Item 3';
    }}

    part computeNode {{
        @seh::id {{ value = "sub-node-2"; }}
        // Preserve this manual review comment across set_attribute edits
        port dataIn : InPortDef {{
            @seh::id {{ value = "sub-port-in"; }}
        }}
        port dataOut : OutPortDef {{
            @seh::id {{ value = "sub-port-out"; }}
        }}

        action step1_preprocess {{
            @seh::id {{ value = "sub-act-step1"; }}
            attribute execution_time = 1200 [us];
        }}
        action step2_infer {{
            @seh::id {{ value = "sub-act-step2"; }}
{step2_attr}            attribute compute_load = {compute_mmacs} [MMAC/s];
            attribute resident_sram = {sram_resident_kib} [KiB];
            attribute active_scratch = {sram_scratch_kib} [KiB];
        }}
        action step3_postprocess {{
            @seh::id {{ value = "sub-act-step3"; }}
            attribute execution_time = 500 [us];
        }}
    }}

    requirement <'SUB-REQ-1'> latencyLimit {{
        @seh::id {{ value = "sub-req-time"; }}
        doc /* Subsystem latency allocation */
    }}
}}
""",
        encoding="utf-8",
    )

    contract = {
        "schema_version": 1,
        "bindings": [
            {
                "id": "bind-refine-node2",
                "kind": "refines_component",
                "subsystem_model_id": "subsys:compute_core",
                "system_element_id": NODE_2,
                "subsystem_element_id": "sub-node-2",
            },
            {
                "id": "bind-in-port",
                "kind": "interface_flow",
                "subsystem_model_id": "subsys:compute_core",
                "system_element_id": FN2_IN_PORT,
                "subsystem_element_id": "sub-port-in",
                "expected_item_type": "Exchange Item 1",
                "expected_direction": "in",
                "system_endpoint_kind": "port",
            },
            {
                "id": "bind-out-port",
                "kind": "interface_flow",
                "subsystem_model_id": "subsys:compute_core",
                "system_element_id": FN2_OUT_PORT,
                "subsystem_element_id": "sub-port-out",
                "expected_item_type": "Exchange Item 3",
                "expected_direction": "out",
                "system_endpoint_kind": "port",
            },
            {
                "id": "bind-req-time",
                "kind": "requirement_flowdown",
                "subsystem_model_id": "subsys:compute_core",
                "system_element_id": "REQ-002",
                "subsystem_element_id": "sub-req-time",
                "system_endpoint_kind": "evidence_requirement",
            },
        ],
    }
    (proj / "config" / "boundary.json").write_text(json.dumps(contract, indent=2), encoding="utf-8")

    # Mount the SysML v2 subsystem in config/model.toml
    toml_path = proj / "config" / "model.toml"
    toml_path.write_text(
        toml_path.read_text(encoding="utf-8")
        + '\n[[subsystems]]\nid = "compute_core"\nbackend = "sysmlv2"\n'
        + 'entrypoint = "subsystems/compute_core/compute_core.sysml"\n'
        + 'boundary_contract = "config/boundary.json"\n',
        encoding="utf-8",
    )

    # Resource study bound to real Generic System PA UUIDs
    study = {
        "schema_version": 1,
        "basis": "Core synthetic federated benchmark",
        "default_reserve_pct": 15,
        "resources": {
            "compute": {"label": "Compute", "unit": "MMAC/s"},
            "sram": {"label": "SRAM", "unit": "KiB"},
        },
        "node_capacities": {
            NODE_1: {"reserve_pct": 15, "capacity": {"compute": 100.0, "sram": 256.0}},
            NODE_2: {"reserve_pct": 15, "capacity": {"compute": 180.0, "sram": 512.0}},
            NODE_3: {"reserve_pct": 15, "capacity": {"compute": 100.0, "sram": 256.0}},
        },
        "link_properties": {
            LINK_1: {"bandwidth_kbps": 2000.0, "latency_ms": 0.4},
            LINK_2: {"bandwidth_kbps": 2000.0, "latency_ms": 0.4},
        },
        "exchange_item_rates_kbps": {
            "91723068-bc7f-5836-a1db-2efce044f4b0": 512.0,
            "f00d8671-9371-5412-88f7-acb65ce2dab1": 512.0,
        },
        "function_demands": {
            FN_1: {"wcet_ms": 1.6, "demand": {"compute": 20.0, "sram": 64.0}},
            FN_2: {"wcet_ms": 4.0, "demand": {"compute": 140.0, "sram": 384.0}},
            FN_3: {"wcet_ms": 1.6, "demand": {"compute": 20.0, "sram": 64.0}},
        },
        "latency_chains": {
            "DNN-CHAIN": {
                "label": "Core End-to-End Chain",
                "functions": [FN_1, FN_2, FN_3],
                "deadline_ms": 10.0,
                "requirement_ids": ["REQ-002"],
            },
            "BYPASS-CHAIN": {
                "label": "Everyday Bypass Chain",
                "functions": [FN_1],
                "deadline_ms": 5.0,
                "requirement_ids": ["REQ-001"],
            },
        },
    }
    (proj / "config" / "study.json").write_text(json.dumps(study, indent=2), encoding="utf-8")

    # Cross-boundary mapping replacing FN_2's 4.0 ms estimate, compute, and SRAM (resident + scratch)
    mapping = {
        "schema_version": 1,
        "mappings": [
            {
                "id": "map-fn2-latency",
                "system_element_id": FN_2,
                "metric": "wcet_ms",
                "target_unit": "ms",
                "mode": "DNN",
                "scope": "active",
                "aggregation": "replace_sequential_sum",
                "contributions": [
                    {"model_id": "subsys:compute_core", "element_id": "sub-act-step1", "field": "execution_time"},
                    {"model_id": "subsys:compute_core", "element_id": "sub-act-step2", "field": "execution_time"},
                    {"model_id": "subsys:compute_core", "element_id": "sub-act-step3", "field": "execution_time"},
                ],
            },
            {
                "id": "map-fn2-compute",
                "system_element_id": FN_2,
                "metric": "compute",
                "target_unit": "MMAC/s",
                "mode": "DNN",
                "scope": "active",
                "aggregation": "replace_sum",
                "contributions": [
                    {"model_id": "subsys:compute_core", "element_id": "sub-act-step2", "field": "compute_load"},
                ],
            },
            {
                "id": "map-fn2-sram",
                "system_element_id": FN_2,
                "metric": "sram",
                "target_unit": "KiB",
                "mode": "DNN",
                "scope": "resident_plus_active",
                "aggregation": "replace_sum",
                "contributions": [
                    {
                        "model_id": "subsys:compute_core",
                        "element_id": "sub-act-step2",
                        "field": "resident_sram",
                        "scope": "resident",
                    },
                    {
                        "model_id": "subsys:compute_core",
                        "element_id": "sub-act-step2",
                        "field": "active_scratch",
                        "scope": "active_scratch",
                    },
                ],
            },
        ],
    }
    (proj / "config" / "mapping.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")

    # Minimal variants manifest distinguishing DNN-affected vs unaffected products
    variants = {
        "schema_version": 1,
        "products": [
            {"id": "Essential", "name": "Essential", "providers": ["MVDR"]},
            {"id": "Neural", "name": "Neural", "providers": ["DNN"]},
            {"id": "Flex", "name": "Flex", "providers": ["MVDR", "DNN"]},
        ],
    }
    (proj / "config" / "variants.json").write_text(json.dumps(variants, indent=2), encoding="utf-8")

    # Reuse the real validated needs/generic-system.json shipped with Generic System!
    return proj


def test_sys11_and_sys12_baseline_replace_and_unit_conversion(tmp_path: Path) -> None:
    """SYS-11 + SYS-12: Replace 4.0 ms estimate via us->ms sum without double-counting links or parent."""
    proj = _stage_core_federated_project(tmp_path)
    rep = federation_budgets.evaluate_federated_project(
        proj,
        Path("config/study.json"),
        Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    assert rep["passed"] is True
    assert rep["status"] == "passed"
    assert rep["quarantined_bindings"] == []

    # 1.6 (FN_1) + 0.4 (LINK_1) + 4.0 (1200+2300+500 us) + 0.4 (LINK_2) + 1.6 (FN_3) = 8.0 ms!
    dnn = rep["codesign"]["chains"]["DNN-CHAIN"]
    assert dnn["total_ms"] == pytest.approx(8.0)
    assert dnn["slack_ms"] == pytest.approx(2.0)
    assert dnn["status"] == "met"

    # Resident vs active scratch memory are tracked separately under mode_capacity
    assert rep["mode_capacity"]["DNN"]["resident"]["sram"] == pytest.approx(256.0)
    assert rep["mode_capacity"]["DNN"]["active_scratch"]["sram"] == pytest.approx(128.0)

    # Every contribution reports model_id, element_id, field, raw value, unit, converted value, and source digest
    lat_map = next(m for m in rep["contributions"] if m["id"] == "map-fn2-latency")
    assert lat_map["rolled_up_value"] == pytest.approx(4.0)
    assert len(lat_map["contributions"]) == 3
    for c in lat_map["contributions"]:
        assert c["model_id"] == "subsys:compute_core"
        assert c["unit"] == "us"
        assert c["target_unit"] == "ms"
        assert len(c["source_digest"]) == 64


def test_sys11_incompatible_contract_stops_dependent_calculations(tmp_path: Path) -> None:
    """SYS-11 + SYS-12: FED-002 incompatible item quarantines binding and blocks budget evaluation."""
    proj = _stage_core_federated_project(tmp_path, incompatible_item=True)
    rep = federation_budgets.evaluate_federated_project(
        proj,
        Path("config/study.json"),
        Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
    )
    assert rep["passed"] is False
    assert rep["status"] == "blocked_by_boundary_contract"
    assert rep["codesign"] is None
    assert any(q["code"] == "FED-002" and q["binding_id"] == "bind-in-port" for q in rep["quarantined_bindings"])
    assert any(f["code"] == "FB-001" for f in rep["indeterminate_findings"])


def test_sys12_capacity_under_at_and_above_usable_limit(tmp_path: Path) -> None:
    """SYS-12: Verify under, exactly at usable (153.0), above usable/reserve (160.0), and over total (185.0)."""
    under = _stage_core_federated_project(tmp_path / "u", compute_mmacs=140.0)
    at_lim = _stage_core_federated_project(tmp_path / "a", compute_mmacs=153.0)
    in_res = _stage_core_federated_project(tmp_path / "r", compute_mmacs=160.0)
    over = _stage_core_federated_project(tmp_path / "o", compute_mmacs=185.0)

    r_under = federation_budgets.evaluate_federated_project(
        under, Path("config/study.json"), Path("config/mapping.json"), fail_on="warning"
    )
    r_at = federation_budgets.evaluate_federated_project(
        at_lim, Path("config/study.json"), Path("config/mapping.json"), fail_on="warning"
    )
    r_res = federation_budgets.evaluate_federated_project(
        in_res, Path("config/study.json"), Path("config/mapping.json"), fail_on="warning"
    )
    r_over = federation_budgets.evaluate_federated_project(
        over, Path("config/study.json"), Path("config/mapping.json"), fail_on="error"
    )

    assert r_under["passed"] is True
    assert r_under["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "within"

    # Exactly at usable capacity (153.0 / 153.0) passes even fail_on="warning"
    assert r_at["passed"] is True
    assert r_at["codesign"]["nodes"][NODE_2]["resources"]["compute"]["load"] == pytest.approx(153.0)
    assert r_at["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "within"

    # Above usable capacity (160.0 > 153.0) enters reserve -> fails fail_on="warning"
    assert r_res["passed"] is False
    assert r_res["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "reserve"

    # Above total capacity (185.0 > 180.0) -> "over" error -> fails fail_on="error"
    assert r_over["passed"] is False
    assert r_over["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "over"


def test_sys12_negative_controls_dimensions_missing_zero_conflict_parallel(tmp_path: Path) -> None:
    """SYS-12 negative controls: incompatible unit, missing value, known zero, conflicting owner, parallel timing."""
    # 1. Incompatible dimension: KiB mapped into ms
    p_dim = _stage_core_federated_project(tmp_path / "dim", step2_us=2300, step2_unit="KiB")
    r_dim = federation_budgets.evaluate_federated_project(p_dim, Path("config/study.json"), Path("config/mapping.json"))
    assert r_dim["passed"] is False
    assert r_dim["indeterminate"] is True
    assert any(f["code"] == "FB-003" for f in r_dim["indeterminate_findings"])
    assert r_dim["codesign"]["chains"]["DNN-CHAIN"]["status"] == "unknown"

    # 2. Missing value -> explicit unknown/indeterminate (no zero substitution!)
    p_miss = _stage_core_federated_project(tmp_path / "miss", step2_us=None)
    r_miss = federation_budgets.evaluate_federated_project(p_miss, Path("config/study.json"), Path("config/mapping.json"))
    assert r_miss["passed"] is False
    assert r_miss["indeterminate"] is True
    assert r_miss["codesign"]["chains"]["DNN-CHAIN"]["status"] == "unknown"
    assert r_miss["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] is None

    # 3. Known zero value -> preserved as 0.0 (1.2 + 0.0 + 0.5 = 1.7 ms; chain = 5.7 ms)
    p_zero = _stage_core_federated_project(tmp_path / "zero", step2_us=0)
    r_zero = federation_budgets.evaluate_federated_project(p_zero, Path("config/study.json"), Path("config/mapping.json"))
    assert r_zero["passed"] is True
    assert r_zero["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] == pytest.approx(5.7)

    # 4. Conflicting owner (FB-004) & unsupported parallel aggregation (FB-005)
    p_bad = _stage_core_federated_project(tmp_path / "bad")
    bad_map = json.loads((p_bad / "config" / "mapping.json").read_text(encoding="utf-8"))
    bad_map["mappings"].append(dict(bad_map["mappings"][0], id="map-duplicate-owner"))
    bad_map["mappings"][1]["aggregation"] = "parallel_max_unsupported"
    (p_bad / "config" / "bad-mapping.json").write_text(json.dumps(bad_map), encoding="utf-8")
    r_bad = federation_budgets.evaluate_federated_project(p_bad, Path("config/study.json"), Path("config/bad-mapping.json"))
    assert r_bad["passed"] is False
    codes = {f["code"] for f in r_bad["indeterminate_findings"]}
    assert "FB-004" in codes
    assert "FB-005" in codes


def test_sys13_narrow_set_attribute_and_restore(tmp_path: Path) -> None:
    """SYS-13: Narrow SysML v2 set_attribute verifies prior value & unit, preserves comments, reloads & restores."""
    proj = tmp_path / "sysml_only"
    (proj / "model").mkdir(parents=True)
    (proj / "config").mkdir(parents=True)
    src_file = proj / "model" / "npu.sysml"
    src_file.write_text(
        """package NpuModel {
    action runNet {
        @seh::id { value = "npu-act-net"; }
        // Keep manual review comment intact
        attribute execution_time = 2300 [us];
    }
}
""",
        encoding="utf-8",
    )
    from seh.backends.sysmlv2.backend import hashes
    from seh.evidence import digest

    h = hashes(proj / "model")
    (proj / "config" / "manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in sorted(h.items())]}, indent=2),
        encoding="utf-8",
    )
    (proj / "config" / "model.toml").write_text(
        '[reference_model]\nname = "NpuModel"\nbackend = "sysmlv2"\nentrypoint = "model/npu.sysml"\nmanifest = "config/manifest.json"\n\n[workspace]\nwork_directory = "work"\nreports_directory = "reports"\n',
        encoding="utf-8",
    )

    base_digest = digest(h)

    # Wrong expected_prior_value MUST fail!
    bad_prior = {
        "schema_version": 1,
        "id": "PROP-BAD-PRIOR",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {
                "id": "OP-1",
                "action": "set_attribute",
                "target_id": "npu-act-net",
                "attribute": "execution_time",
                "expected_prior_value": 9999,
                "expected_unit": "us",
                "new_value": 4800,
                "unit": "us",
            }
        ],
    }
    with pytest.raises(InspectionError, match="Prior value mismatch"):
        sysml_writer.apply_sysmlv2_proposal(proj, None, bad_prior, "bad-prior", allow_draft=True, standalone=True)

    # Wrong expected_unit MUST fail!
    bad_unit = json.loads(json.dumps(bad_prior))
    bad_unit["id"] = "PROP-BAD-UNIT"
    bad_unit["operations"][0]["expected_prior_value"] = 2300
    bad_unit["operations"][0]["expected_unit"] = "ms"
    with pytest.raises(InspectionError, match="Prior unit mismatch"):
        sysml_writer.apply_sysmlv2_proposal(proj, None, bad_unit, "bad-unit", allow_draft=True, standalone=True)

    # Valid edit 2300 [us] -> 4800 [us]
    good = json.loads(json.dumps(bad_prior))
    good["id"] = "PROP-SLOWER"
    good["operations"][0]["expected_prior_value"] = 2300
    receipt = sysml_writer.apply_sysmlv2_proposal(proj, None, good, "slower", allow_draft=True, standalone=True)
    assert receipt["after_digest"] != receipt["base_digest"]
    edited_text = (proj / "work" / "slower" / "project" / "npu.sysml").read_text(encoding="utf-8")
    assert "// Keep manual review comment intact" in edited_text
    assert "attribute execution_time = 4800 [us];" in edited_text

    # Restore 4800 [us] -> 2300 [us] on top of slower workcopy
    restore_prop = {
        "schema_version": 1,
        "id": "PROP-RESTORE",
        "status": "draft",
        "base_digest": receipt["after_digest"],
        "operations": [
            {
                "id": "OP-1",
                "action": "set_attribute",
                "target_id": "npu-act-net",
                "attribute": "execution_time",
                "expected_prior_value": 4800,
                "expected_unit": "us",
                "new_value": 2300,
                "unit": "us",
            }
        ],
    }
    restored = sysml_writer.apply_sysmlv2_proposal(
        proj, None, restore_prop, "restored", source_workcopy="slower", allow_draft=True, standalone=True
    )
    assert restored["after_digest"] == base_digest
    # Source reference file stayed 100% untouched
    assert "2300 [us]" in src_file.read_text(encoding="utf-8")


def test_sys13_bidirectional_impact_cli_and_explorer_accessible_table(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """SYS-13: Fault injection (6.5 ms -> 10.5 ms / -0.5 ms), witness paths, variants, CLI & Explorer HTML check."""
    # Step 2 = 4800 us -> 1.2 + 4.8 + 0.5 = 6.5 ms -> total chain = 10.5 ms (-0.5 ms violation!)
    proj = _stage_core_federated_project(tmp_path, step2_us=4800)

    imp = federation_impact.analyze_federated_impact(
        proj,
        "sub-act-step2",
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    assert imp["changed_element_id"] == "sub-act-step2"
    assert imp["changed_model_id"] == "subsys:compute_core"
    assert "REQ-002" in imp["violated_requirements"]
    assert "DNN" in imp["impacted_modes"]
    assert imp["witness_paths"], "Expected ordered witness path from SysML action to Capella PA function"
    assert imp["witness_paths"][0]["target_id"] == FN_2
    assert {v["variant_id"] for v in imp["affected_variants"]} == {"Neural", "Flex"}
    assert {v["variant_id"] for v in imp["unaffected_variants"]} == {"Essential"}
    flex_row = next(v for v in imp["affected_variants"] if v["variant_id"] == "Flex")
    assert "MVDR" in flex_row["retained_unaffected_modes"]

    # Reverse direction: Capella PA function -> SysML v2 subsystem action!
    rev = federation_impact.analyze_federated_impact(
        proj,
        FN_2,
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
    )
    assert any(n["element_id"] == "sub-act-step2" for n in rev["potentially_affected_neighbors"])

    # Real CLI regressions: codesign --mapping & federated-impact
    rc_cd = cli.main(
        [
            "codesign",
            "--project-root",
            str(proj),
            "--study",
            "config/study.json",
            "--mapping",
            "config/mapping.json",
            "--json",
        ]
    )
    assert rc_cd == 1  # Expected failure because 10.5 ms > 10.0 ms deadline!
    cd_out = json.loads(capsys.readouterr().out)
    assert cd_out["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] == pytest.approx(10.5)
    assert cd_out["codesign"]["chains"]["DNN-CHAIN"]["slack_ms"] == pytest.approx(-0.5)

    rc_fi = cli.main(
        [
            "federated-impact",
            "sub-act-step2",
            "--project-root",
            str(proj),
            "--study",
            "config/study.json",
            "--mapping",
            "config/mapping.json",
            "--records",
            "needs/generic-system.json",
            "--variants",
            "config/variants.json",
            "--json",
        ]
    )
    assert rc_fi == 0
    fi_out = json.loads(capsys.readouterr().out)
    assert "REQ-002" in fi_out["violated_requirements"]

    # Explorer generation with Federation tab + accessible tables + JS syntax verification
    rc_exp = cli.main(
        [
            "explore",
            "--project-root",
            str(proj),
            "--records",
            "needs/generic-system.json",
            "--resources",
            "config/study.json",
            "--mapping",
            "config/mapping.json",
            "--impact-element",
            "sub-act-step2",
            "--output",
            "reports/fed-explorer",
            "--json",
        ]
    )
    assert rc_exp == 0
    exp_out = json.loads(capsys.readouterr().out)
    assert exp_out["federation_digest"] == imp["federation_digest"]
    fed_json = proj / "reports" / "fed-explorer" / "federation-report.json"
    assert fed_json.exists()
    html_text = (proj / "reports" / "fed-explorer" / "index.html").read_text(encoding="utf-8")
    assert "federationView()" in html_text
    assert '<th scope="col">' in html_text
    assert imp["federation_digest"] in html_text

    # Verify Explorer inline JavaScript parses cleanly when Node.js is available
    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script(?![^>]*type=)[^>]*>(.*?)</script>", html_text, flags=re.S)
        assert scripts
        js_file = tmp_path / "explorer_fed_check.mjs"
        js_file.write_text(max(scripts, key=len), encoding="utf-8")
        chk = subprocess.run([node, "--check", str(js_file)], check=False, capture_output=True, text=True)
        assert chk.returncode == 0, f"Explorer JS syntax error: {chk.stderr}"
    else:
        assert sys.version_info >= (3, 13)


def _find_headless_browser() -> str | None:
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        shutil.which("chromium"),
        shutil.which("google-chrome"),
        shutil.which("msedge"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def _render_dom_headless(browser: str, html_path: Path, fragment: str, tmp_path: Path) -> str:
    ud = tmp_path / f"browser-profile-{fragment.lower()}"
    ud.mkdir(parents=True, exist_ok=True)
    uri = html_path.resolve().as_uri() + f"#{fragment}"
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={ud}"]
    if sys.platform.startswith("linux"):
        cmd.append("--no-sandbox")
    cmd.extend(["--dump-dom", uri])
    res = subprocess.run(cmd, check=False, capture_output=True, timeout=30)
    stderr_text = res.stderr.decode("utf-8", errors="replace") if res.stderr else ""
    assert res.returncode == 0, f"Headless browser render failed (rc={res.returncode}): {stderr_text}"
    assert res.stdout is not None and len(res.stdout) > 0, f"Empty browser stdout; stderr={stderr_text}"
    return res.stdout.decode("utf-8")


def test_r1_unit_invariance_mode_isolation_order_invariance_and_required_coverage(tmp_path: Path) -> None:
    """R1: Equivalent units (s/ms/us) preserve decisions; undeclared mode & order reversal & dropped steps cannot false-pass."""
    import copy

    from seh.backends import load_federated_bundle

    proj = _stage_core_federated_project(tmp_path, step2_us=4800)  # 6.5 ms -> 10.5 ms (-0.5 ms failure!)
    study = json.loads((proj / "config/study.json").read_text(encoding="utf-8"))
    mapping = json.loads((proj / "config/mapping.json").read_text(encoding="utf-8"))
    variants = json.loads((proj / "config/variants.json").read_text(encoding="utf-8"))
    records = json.loads((proj / "needs/generic-system.json").read_text(encoding="utf-8"))
    bundle = load_federated_bundle(proj, records=records)

    # 1. Unit invariance: target_unit in ("ms", "s", "us") MUST all store 6.5 ms -> 10.5 ms failure!
    results_by_unit = {}
    for unit in ("ms", "s", "us"):
        m = copy.deepcopy(mapping)
        m["mappings"][0]["target_unit"] = unit
        r = federation_budgets.evaluate_federated_codesign(bundle, study, m, variants_spec=variants)
        results_by_unit[unit] = r
        assert r["passed"] is False
        assert r["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] == pytest.approx(10.5)
        assert r["codesign"]["chains"]["DNN-CHAIN"]["slack_ms"] == pytest.approx(-0.5)
        assert r["codesign"]["chains"]["DNN-CHAIN"]["status"] == "missed"
        lat_entry = next(x for x in r["contributions"] if x["id"] == "map-fn2-latency")
        assert lat_entry["canonical_value"] == pytest.approx(6.5)
        assert lat_entry["canonical_unit"] == "ms"

    # 2. Mapping order invariance (reversing mappings + contributions yields identical results!)
    m_rev = copy.deepcopy(mapping)
    m_rev["mappings"].reverse()
    for entry in m_rev["mappings"]:
        entry["contributions"].reverse()
    r_fwd = results_by_unit["ms"]
    r_rev = federation_budgets.evaluate_federated_codesign(bundle, study, m_rev, variants_spec=variants)
    assert r_rev["passed"] == r_fwd["passed"]
    assert r_rev["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] == pytest.approx(
        r_fwd["codesign"]["chains"]["DNN-CHAIN"]["total_ms"]
    )
    assert r_rev["mode_node_loads"] == r_fwd["mode_node_loads"]

    # 3. Undeclared mode ('OFF') MUST be rejected identically in forward AND reversed order!
    m_off = copy.deepcopy(mapping)
    extra = copy.deepcopy(m_off["mappings"][0])
    extra.update(id="map-extra-off", mode="OFF", contributions=extra["contributions"][:1])
    m_off["mappings"].append(extra)
    m_off_rev = copy.deepcopy(m_off)
    m_off_rev["mappings"].reverse()
    r_off = federation_budgets.evaluate_federated_codesign(bundle, study, m_off, variants_spec=variants)
    r_off_rev = federation_budgets.evaluate_federated_codesign(bundle, study, m_off_rev, variants_spec=variants)
    for res in (r_off, r_off_rev):
        assert res["passed"] is False
        assert res["indeterminate"] is True
        assert any(f["code"] == "FB-008" for f in res["indeterminate_findings"])
        assert res["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] is None

    # 4. Dropping one contributor (without-net) or dropping whole timing mapping (without-map) -> indeterminate!
    m_no_step2 = copy.deepcopy(mapping)
    m_no_step2["mappings"][0]["contributions"] = [
        c for c in m_no_step2["mappings"][0]["contributions"] if c["element_id"] != "sub-act-step2"
    ]
    r_no_step2 = federation_budgets.evaluate_federated_codesign(bundle, study, m_no_step2, variants_spec=variants)
    assert r_no_step2["passed"] is False
    assert r_no_step2["indeterminate"] is True
    assert any(f["code"] == "FB-009" for f in r_no_step2["indeterminate_findings"])
    assert r_no_step2["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] is None

    m_no_lat = copy.deepcopy(mapping)
    m_no_lat["mappings"] = [x for x in m_no_lat["mappings"] if x["id"] != "map-fn2-latency"]
    r_no_lat = federation_budgets.evaluate_federated_codesign(bundle, study, m_no_lat, variants_spec=variants)
    assert r_no_lat["passed"] is False
    assert r_no_lat["indeterminate"] is True
    assert r_no_lat["codesign"]["chains"]["DNN-CHAIN"]["total_ms"] is None

    # 5. Intentional partial study allowed ONLY with coverage_mode='partial', labeling unrefined baselines explicitly!
    r_partial = federation_budgets.evaluate_federated_codesign(
        bundle, study, m_no_lat, variants_spec=variants, coverage_mode="partial"
    )
    assert r_partial["partial_coverage"] is True
    assert r_partial["function_sources"][FN_2] == "baseline_estimate_unrefined"


def test_r2_binding_federation_digest_and_multi_product_reconciliation(tmp_path: Path) -> None:
    """R2: Federated proposals require binding federation_digest (unless root_only_scope); analysis_digest binds budget & checks all products."""
    import copy

    from seh import changes, evidence, workflow
    from seh.backends import load_federated_bundle

    proj = _stage_core_federated_project(tmp_path)
    records = json.loads((proj / "needs/generic-system.json").read_text(encoding="utf-8"))
    bundle = load_federated_bundle(proj, records=records)

    base_proposal = {
        "schema_version": 1,
        "id": "PROP-R2-CHECK",
        "status": "draft",
        "review_required": True,
        "base_digest": bundle.model_digest,
        "evidence_digest": evidence.digest(records),
        "requirement_ids": ["REQ-002"],
        "operation_requirements": {"OP-1": ["REQ-002"]},
        "affected_ids": [FN_2],
        "rationale": "Test R2 federation digest enforcement",
        "expected_checks": ["Check rename"],
        "operations": [
            {
                "id": "OP-1",
                "action": "rename_function",
                "function_id": FN_2,
                "expected_name": "Physical Function 2",
                "name": "Physical Function 2 Renamed",
            }
        ],
    }

    # Proposal schema MUST accept federation_digest and root_only_scope!
    assert evidence.schema_errors({**base_proposal, "federation_digest": bundle.federation_digest}, "proposal") == []
    assert evidence.schema_errors({**base_proposal, "root_only_scope": True}, "proposal") == []

    # 1. Omitting federation_digest on federated project MUST fail workflow.run & changes.apply_change!
    r_omit = workflow.run(proj, "r2-omit", "omit digest", records, base_proposal)
    assert r_omit["passed"] is False
    assert r_omit["status"] == "failed"
    with pytest.raises(InspectionError, match="federation_digest"):
        changes.apply_change(proj, records, base_proposal, "r2-omit-direct", allow_draft=True)

    # 2. Mismatched federation_digest MUST fail!
    p_bad = {**base_proposal, "id": "PROP-R2-BAD", "federation_digest": "0" * 64}
    r_bad = workflow.run(proj, "r2-bad", "wrong digest", records, p_bad)
    assert r_bad["passed"] is False

    # 3. Matching federation_digest MUST succeed!
    p_ok = {**base_proposal, "id": "PROP-R2-OK", "federation_digest": bundle.federation_digest}
    r_ok = workflow.run(proj, "r2-ok", "valid digest", records, p_ok, destination="r2-ok-wc", allow_draft=True)
    assert r_ok["passed"] is True
    assert r_ok["status"] == "experiment_applied"

    # 4. Dependency changed AFTER review MUST reject the previously valid proposal!
    sysml_file = proj / "subsystems/compute_core/compute_core.sysml"
    sysml_file.write_text(sysml_file.read_text(encoding="utf-8").replace("2300 [us]", "2400 [us]"), encoding="utf-8")
    r_stale = workflow.run(proj, "r2-stale", "after dep drift", records, p_ok, destination="r2-stale-wc", allow_draft=True)
    assert r_stale["passed"] is False
    assert not (proj / "work/r2-stale-wc").exists()

    # 5. Explicit root_only_scope=True allows intentional root-only work even after subsystem change
    p_root = {**base_proposal, "id": "PROP-R2-ROOT", "root_only_scope": True}
    r_root = workflow.run(proj, "r2-root", "root only", records, p_root)
    assert r_root["passed"] is True
    assert r_root["root_only_scope"] is True

    # 6. Multi-product & non-hearing-aid chain reconciliation + analysis_digest sensitivity to budget-only edits!
    study = json.loads((proj / "config/study.json").read_text(encoding="utf-8"))
    study["latency_chains"]["CRUISE-CTRL-CHAIN"] = {
        "label": "Automotive Cruise Control",
        "functions": [FN_1, FN_2, FN_3],
        "deadline_ms": 10.0,
        "requirement_ids": ["REQ-002"],
    }
    mapping = json.loads((proj / "config/mapping.json").read_text(encoding="utf-8"))
    mapping["declared_modes"] = ["Cruise"]
    mapping["mode_chains"] = {"Cruise": "CRUISE-CTRL-CHAIN"}
    for entry in mapping["mappings"]:
        entry["mode"] = "Cruise"
    budget_a = {
        "schema_version": 2,
        "products": {
            "TrimA": {"modes": {"Cruise": {"latency_ms": 8.1}}},
            "TrimB": {"modes": {"Cruise": {"latency_ms": 8.1}}},
        },
    }
    budget_b = copy.deepcopy(budget_a)
    budget_b["products"]["TrimB"]["modes"]["Cruise"]["latency_ms"] = 99.0
    fresh_bundle = load_federated_bundle(proj, records=records)
    rep_a = federation_budgets.evaluate_federated_codesign(fresh_bundle, study, mapping, budget_spec=budget_a)
    rep_b = federation_budgets.evaluate_federated_codesign(fresh_bundle, study, mapping, budget_spec=budget_b)
    assert rep_a["analysis_digest"] != rep_b["analysis_digest"]
    by_prod = {row["product"]: row for row in rep_b["reconciliation"]}
    assert by_prod["TrimA"]["status"] == "reconciled"
    assert by_prod["TrimB"]["status"] == "disagreement"
    assert by_prod["TrimB"]["chain"] == "CRUISE-CTRL-CHAIN"


def test_r3_r5_r7_explorer_blocked_strict_impact_separation_and_real_browser_render(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R3 + R5 + R7: Explorer --strict fails on blocked contracts, R5 separates unknown vs violated & full reverse paths, real headless Edge renders DOM."""
    # 1. R3: Incompatible contract under `seh explore --strict` MUST exit 1, passed=False, worst_slack_ms=None, rendered=True!
    proj_blk = _stage_core_federated_project(tmp_path / "blk", incompatible_item=True)
    rc_blk = cli.main(
        [
            "explore",
            "--project-root",
            str(proj_blk),
            "--records",
            "needs/generic-system.json",
            "--resources",
            "config/study.json",
            "--mapping",
            "config/mapping.json",
            "--strict",
            "--output",
            "reports/blocked-exp",
            "--json",
        ]
    )
    assert rc_blk == 1
    blk_out = json.loads(capsys.readouterr().out)
    assert blk_out["passed"] is False
    assert blk_out["rendered"] is True
    assert blk_out["engineering_assessment"] == "blocked"
    assert blk_out["federation_status"] == "blocked"
    assert blk_out["codesign_errors"] >= 1
    assert blk_out["codesign_worst_slack_ms"] is None
    assert blk_out["quality_score"] < 100
    arch_blk = json.loads((proj_blk / "reports/blocked-exp/architecture.json").read_text(encoding="utf-8"))
    assert arch_blk["codesign"]["blocked"] is True
    assert arch_blk["codesign"]["chains"] == {}

    # 2. R5: Missing timing puts arbitrary requirement ID into indeterminate_requirements (NOT violated!) with partial_result=True
    proj_miss = _stage_core_federated_project(tmp_path / "miss", step2_us=None)
    imp_miss = federation_impact.analyze_federated_impact(
        proj_miss,
        "sub-act-step2",
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    assert imp_miss["violated_requirements"] == {}
    assert "REQ-002" in imp_miss["indeterminate_requirements"]
    assert imp_miss["partial_result"] is True

    # 3. R5: Forward AND reverse complete witness paths + common function affecting all modes
    proj_slow = _stage_core_federated_project(tmp_path / "slow", step2_us=4800)
    imp_fwd = federation_impact.analyze_federated_impact(
        proj_slow,
        "sub-act-step2",
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    fwd_kinds = {w["target_kind"] for w in imp_fwd["witness_paths"]}
    assert {"system_function", "latency_chain", "requirement", "acceptance_criterion", "product_variant"} <= fwd_kinds

    imp_rev = federation_impact.analyze_federated_impact(
        proj_slow,
        FN_2,
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    rev_kinds = {w["target_kind"] for w in imp_rev["witness_paths"]}
    assert {"subsystem_contributor", "latency_chain", "requirement", "acceptance_criterion", "product_variant"} <= rev_kinds

    # Common function affects EVERY product and EVERY enabled mode!
    var_common = json.loads((proj_slow / "config/variants.json").read_text(encoding="utf-8"))
    var_common["common"] = [FN_1]
    (proj_slow / "config/variants-common.json").write_text(json.dumps(var_common), encoding="utf-8")
    imp_common = federation_impact.analyze_federated_impact(
        proj_slow,
        FN_1,
        study_path=Path("config/study.json"),
        mapping_path=Path("config/mapping.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants-common.json"),
    )
    assert {v["variant_id"] for v in imp_common["affected_variants"]} == {"Essential", "Neural", "Flex"}
    assert all(v["retained_unaffected_modes"] == [] for v in imp_common["affected_variants"])


def test_r7_headless_browser_rendered_dom_utf8(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Item 3 & R7: Real headless browser DOM render decoded explicitly as UTF-8 (safe under cp1252 / PYTHONUTF8=0); explicit skip if missing."""
    browser = _find_headless_browser()
    if not browser:
        pytest.skip("No headless Chromium/Edge browser available on this host")
    proj_blk = _stage_core_federated_project(tmp_path / "blk", incompatible_item=True)
    rc = cli.main(
        [
            "explore",
            "--project-root",
            str(proj_blk),
            "--records",
            "needs/generic-system.json",
            "--resources",
            "config/study.json",
            "--mapping",
            "config/mapping.json",
            "--strict",
            "--output",
            "reports/blocked-exp",
            "--json",
        ]
    )
    assert rc == 1
    capsys.readouterr()
    dom_blk = _render_dom_headless(browser, proj_blk / "reports/blocked-exp/index.html", "Federation", tmp_path)
    assert "ENGINEERING ASSESSMENT: BLOCKED" in dom_blk
    assert "Quarantined boundary contracts" in dom_blk
    assert '<th scope="col">' in dom_blk


def test_multimode_capacity_overload_mutually_exclusive_feasibility_and_consumers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Item 1 (review-48defd8): Multi-mode overload cannot be masked by a second mapping; mutually exclusive modes don't double-sum; CLI/impact/Explorer agree."""
    import copy

    from seh.backends import load_federated_bundle

    proj = _stage_core_federated_project(tmp_path)
    study = json.loads((proj / "config/study.json").read_text(encoding="utf-8"))
    mapping = json.loads((proj / "config/mapping.json").read_text(encoding="utf-8"))
    variants = json.loads((proj / "config/variants.json").read_text(encoding="utf-8"))
    records = json.loads((proj / "needs/generic-system.json").read_text(encoding="utf-8"))
    bundle = load_federated_bundle(proj, records=records)

    # Set Node 2 capacity to 120 MMAC/s (102 usable) and old Capella estimate to 70 MMAC/s; SysML DNN demand is 140!
    study_ov = copy.deepcopy(study)
    study_ov["node_capacities"][NODE_2]["capacity"]["compute"] = 120.0
    study_ov["function_demands"][FN_2]["demand"]["compute"] = 70.0

    # 1. Single overloaded mode (DNN=140 > 120; MVDR=0, Everyday=0) MUST fail!
    r_one = federation_budgets.evaluate_federated_codesign(bundle, study_ov, mapping, variants_spec=variants, fail_on="error")
    assert r_one["passed"] is False
    assert r_one["graph_feasible"] is False
    assert r_one["codesign"]["nodes"][NODE_2]["resources"]["compute"]["load"] == pytest.approx(140.0)
    assert r_one["codesign"]["nodes"][NODE_2]["resources"]["compute"]["margin"] == pytest.approx(-38.0)
    assert r_one["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "over"
    assert r_one["codesign"]["nodes"][NODE_2]["resources"]["compute"]["governing_mode"] == "DNN"
    # Resident SRAM (256 KiB) retained in inactive modes; active compute is 0.0 in inactive modes!
    assert r_one["mode_node_loads"]["MVDR"][NODE_2]["compute"] == pytest.approx(0.0)
    assert r_one["mode_node_loads"]["MVDR"][NODE_2]["sram"] == pytest.approx(256.0)
    assert r_one["mode_node_loads"]["DNN"][NODE_2]["sram"] == pytest.approx(384.0)

    # 2. Two overloaded modes (copy compute mapping to MVDR with distinct ID) MUST STILL FAIL — NEVER fall back to 70!
    m_two = copy.deepcopy(mapping)
    m_two["declared_modes"] = ["Everyday", "MVDR", "DNN"]
    extra = copy.deepcopy(next(m for m in m_two["mappings"] if m["id"] == "map-fn2-compute"))
    extra.update(id="map-fn2-compute-mvdr", mode="MVDR")
    m_two["mappings"].append(extra)
    r_two = federation_budgets.evaluate_federated_codesign(bundle, study_ov, m_two, variants_spec=variants, fail_on="error")
    assert r_two["passed"] is False
    assert r_two["codesign"]["nodes"][NODE_2]["resources"]["compute"]["load"] == pytest.approx(140.0)
    assert r_two["codesign"]["nodes"][NODE_2]["resources"]["compute"]["margin"] == pytest.approx(-38.0)
    assert r_two["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "over"
    cd001_modes = {f["mode"] for f in r_two["codesign"]["findings"] if f["code"] == "CD-001"}
    assert cd001_modes == {"DNN", "MVDR"}

    # 3. Order independence on two overloaded modes
    m_two_rev = copy.deepcopy(m_two)
    m_two_rev["mappings"].reverse()
    r_two_rev = federation_budgets.evaluate_federated_codesign(bundle, study_ov, m_two_rev, variants_spec=variants, fail_on="error")
    assert r_two_rev["passed"] == r_two["passed"] is False
    assert r_two_rev["codesign"]["nodes"][NODE_2]["resources"]["compute"]["margin"] == pytest.approx(-38.0)

    # 4. Two independently feasible mutually exclusive modes whose sum exceeds capacity (60 + 60 = 120 > 100, usable=85) MUST PASS!
    proj_excl = _stage_core_federated_project(tmp_path / "excl", compute_mmacs=60.0)
    study_excl = json.loads((proj_excl / "config/study.json").read_text(encoding="utf-8"))
    study_excl["node_capacities"][NODE_2]["capacity"]["compute"] = 100.0  # usable = 85.0
    m_excl = json.loads((proj_excl / "config/mapping.json").read_text(encoding="utf-8"))
    extra_excl = copy.deepcopy(next(m for m in m_excl["mappings"] if m["id"] == "map-fn2-compute"))
    extra_excl.update(id="map-fn2-compute-mvdr", mode="MVDR")
    m_excl["mappings"].append(extra_excl)
    b_excl = load_federated_bundle(proj_excl, records=records)
    r_excl = federation_budgets.evaluate_federated_codesign(b_excl, study_excl, m_excl, variants_spec=variants, fail_on="error")
    assert r_excl["passed"] is True
    assert r_excl["codesign"]["nodes"][NODE_2]["resources"]["compute"]["load"] == pytest.approx(60.0)
    assert r_excl["codesign"]["nodes"][NODE_2]["resources"]["compute"]["margin"] == pytest.approx(25.0)
    assert r_excl["codesign"]["nodes"][NODE_2]["resources"]["compute"]["status"] == "within"

    # 5. CLI, Impact, and Explorer consumers all agree on the two-mode overload failure!
    (proj / "config/study-ov.json").write_text(json.dumps(study_ov), encoding="utf-8")
    (proj / "config/mapping-two.json").write_text(json.dumps(m_two), encoding="utf-8")
    rc_cli = cli.main(
        [
            "codesign",
            "--project-root",
            str(proj),
            "--study",
            "config/study-ov.json",
            "--mapping",
            "config/mapping-two.json",
            "--variants",
            "config/variants.json",
            "--json",
        ]
    )
    assert rc_cli == 1
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["passed"] is False

    imp = federation_impact.analyze_federated_impact(
        proj,
        "sub-act-step2",
        study_path=Path("config/study-ov.json"),
        mapping_path=Path("config/mapping-two.json"),
        records_path=Path("needs/generic-system.json"),
        variants_path=Path("config/variants.json"),
    )
    assert "REQ-002" in imp["violated_requirements"]
    assert any("DNN" in msg and "MVDR" in msg for msg in imp["violated_requirements"]["REQ-002"])

    rc_exp = cli.main(
        [
            "explore",
            "--project-root",
            str(proj),
            "--records",
            "needs/generic-system.json",
            "--resources",
            "config/study-ov.json",
            "--mapping",
            "config/mapping-two.json",
            "--strict",
            "--output",
            "reports/ov-exp",
            "--json",
        ]
    )
    assert rc_exp == 1
    exp_out = json.loads(capsys.readouterr().out)
    assert exp_out["passed"] is False
    assert exp_out["engineering_assessment"] == "failed"


def test_reconciliation_strict_disagreement_vs_advisory_with_passing_graph(tmp_path: Path) -> None:
    """Item 2 (review-48defd8): Keep graph feasibility separate from cross-model agreement; exclude strict disagreements, allow advisory."""
    import copy

    from seh.backends import load_federated_bundle

    proj = _stage_core_federated_project(tmp_path)  # Baseline 8.0 ms <= 10.0 ms -> passing graph!
    study = json.loads((proj / "config/study.json").read_text(encoding="utf-8"))
    mapping = json.loads((proj / "config/mapping.json").read_text(encoding="utf-8"))
    mapping["declared_modes"] = ["Everyday", "DNN"]
    mapping["mode_chains"] = {"Everyday": "BYPASS-CHAIN", "DNN": "DNN-CHAIN"}
    records = json.loads((proj / "needs/generic-system.json").read_text(encoding="utf-8"))
    bundle = load_federated_bundle(proj, records=records)

    budget_disagree = {
        "schema_version": 2,
        "products": {
            "Neural": {"modes": {"DNN": {"latency_ms": 8.0}}},
            "Flex": {"modes": {"DNN": {"latency_ms": 111.0}}},
        },
    }

    # 1. Strict equivalent (default): graph_feasible=True, reconciliation_status='disagreement', Flex/DNN excluded from recommendation!
    r_strict = federation_budgets.evaluate_federated_codesign(
        bundle, study, copy.deepcopy(mapping), budget_spec=budget_disagree
    )
    assert r_strict["graph_feasible"] is True
    assert r_strict["passed"] is True
    assert r_strict["reconciliation_status"] == "disagreement"
    assert r_strict["recommendation_eligible"] is False
    assert len(r_strict["excluded_from_recommendation"]) == 1
    assert r_strict["excluded_from_recommendation"][0]["product"] == "Flex"
    assert r_strict["excluded_from_recommendation"][0]["mode"] == "DNN"

    # 2. Advisory comparison (estimates intentionally differ): graph_feasible=True, reconciliation_status='advisory_difference', NOT excluded!
    m_adv = copy.deepcopy(mapping)
    m_adv["reconciliation_policy"] = "advisory"
    m_adv["reconciliation_note"] = "Parametric placeholder intentionally differs during early trade exploration."
    r_adv = federation_budgets.evaluate_federated_codesign(bundle, study, m_adv, budget_spec=budget_disagree)
    assert r_adv["graph_feasible"] is True
    assert r_adv["reconciliation_status"] == "advisory_difference"
    assert r_adv["recommendation_eligible"] is True
    assert r_adv["excluded_from_recommendation"] == []
    assert r_adv["analysis_digest"] != r_strict["analysis_digest"]
    flex_row = next(r for r in r_adv["reconciliation"] if r["product"] == "Flex")
    assert flex_row["advisory"] is True
    assert flex_row["note"] == m_adv["reconciliation_note"]

