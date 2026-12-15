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
