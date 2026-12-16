"""Comprehensive tests for KerML Phase A:
- SI/ISQ dimensional algebra & OMG standard library catalog (`kerml_units.py`)
- Multi-file `.kerml` + `.sysml` resolution, transitive `:>` / `:>>` inheritance,
  cycle detection (`SYS-009`), and subtype-aware `FED-002` boundary contracts
- Clean-room `.kpar` project archive creation, ZipSlip/checksum security checks,
  federated `[[subsystems]]` mounting on Capella `Generic System`, cross-boundary
  co-design roll-up with inherited attributes & derived SI units, and frozen-bundle
  drift detection.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import zipfile

import pytest

from seh import evidence
from seh.backends import load_federated_bundle, verify_frozen_bundle
from seh.backends.sysmlv2 import (
    SysMLv2Backend,
    convert_unit,
    create_kpar,
    is_standard_library_import,
    is_standard_library_type,
    is_time_unit,
    project_to_ir,
    read_kpar,
    resolve_files,
    resolve_path,
    unit_dimension,
    units_compatible,
    verify_kpar,
)
from seh.backends.sysmlv2.linter_rules import lint_sysmlv2
from seh.federation_budgets import convert_unit as fed_convert_unit, evaluate_federated_codesign
from seh.inspection import InspectionError
from seh.ir import BoundaryBinding, compose

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. SI / ISQ Dimensional Algebra & Standard Library Catalog
# ---------------------------------------------------------------------------


def test_kerml_si_isq_compound_unit_conversions() -> None:
    """Base, prefixed, and compound derived SI/ISQ units convert accurately."""
    assert convert_unit(2.5, "mW*h", "mWh") == pytest.approx(2.5)
    assert convert_unit(1.0, "mWh", "J") == pytest.approx(3.6)
    assert convert_unit(5.0, "W*s", "J") == pytest.approx(5.0)
    assert convert_unit(1.0, "KiB/s", "kbps") == pytest.approx(8.192)
    assert convert_unit(10.0, "mA*V", "mW") == pytest.approx(10.0)
    assert convert_unit(100.0, "mAh*V", "mWh") == pytest.approx(100.0)
    assert convert_unit(48.0, "MHz", "Hz") == pytest.approx(48_000_000.0)
    assert convert_unit(1000.0, "1/s", "kHz") == pytest.approx(1.0)
    assert convert_unit(2.5, "SI::ms", "us") == pytest.approx(2500.0)
    assert convert_unit(0.25, "GMAC/s", "KMAC/s") == pytest.approx(250_000.0)
    assert convert_unit(50.0, "%", "1") == pytest.approx(0.5)
    assert convert_unit(6.0, "dB", "dB") == pytest.approx(6.0)

    # Federation budgets delegates to kerml_units cleanly
    assert fed_convert_unit(12.0, "mA*V", "mW") == pytest.approx(12.0)
    assert fed_convert_unit(1.5, "SI::s", "ms") == pytest.approx(1500.0)

    assert is_time_unit("ms")
    assert is_time_unit("SI::us")
    assert is_time_unit("min")
    assert not is_time_unit("mW")
    assert not is_time_unit("MHz")
    assert unit_dimension("mA*V") == "power"
    assert unit_dimension("mW*h") == "energy"
    assert unit_dimension("KiB/s") == "bandwidth"
    assert units_compatible("mA*V", "W")
    assert units_compatible("KiB/s", "Mbps")
    assert not units_compatible("mW", "ms")


def test_kerml_unit_dimension_mismatch_and_invalid_rejected() -> None:
    """Incompatible physical dimensions, logarithmic mixing, and unknown units raise ValueError."""
    with pytest.raises(ValueError, match="Incompatible unit dimensions"):
        convert_unit(5.0, "mW", "ms")
    with pytest.raises(ValueError, match="Incompatible unit dimensions"):
        convert_unit(64.0, "KiB", "kbps")
    with pytest.raises(ValueError, match="Incompatible unit dimensions"):
        convert_unit(3.0, "dB", "%")
    with pytest.raises(ValueError, match="Unsupported engineering unit conversion"):
        convert_unit(3.0, "dB*s", "s")
    with pytest.raises(ValueError, match="Unsupported engineering unit conversion"):
        convert_unit(1.0, "furlongs", "m")
    with pytest.raises(ValueError, match="finite number"):
        convert_unit(float("nan"), "ms", "s")


def test_kerml_stdlib_imports_resolve_without_false_sys002() -> None:
    """Standard OMG KerML/SysML v2 libraries resolve cleanly while real typos still emit SYS-002."""
    assert is_standard_library_import("ScalarValues::*")
    assert is_standard_library_import("ISQ::*")
    assert is_standard_library_import("SI::ms")
    assert is_standard_library_type("ISQ::DurationValue")
    assert is_standard_library_type("Quantities::ScalarQuantityValue")
    assert not is_standard_library_type("UserMissingType")

    src = """
    package StdlibTest {
        private import ScalarValues::*;
        private import ISQ::*;
        private import SI::*;
        private import Quantities::*;

        part def Sensor {
            attribute sample_period : ISQ::DurationValue = 20 [us];
            attribute peak_power : PowerValue = 1.5 [mW];
            attribute label : ScalarValues::String = "ok";
        }
        part bad_part : TotallyMissingDomainType;
    }
    """
    resolved = resolve_files([("stdlib.sysml", src)])
    assert not resolved.syntax_diagnostics
    sys002 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-002"]
    assert len(sys002) == 1
    assert "TotallyMissingDomainType" in sys002[0].message


# ---------------------------------------------------------------------------
# 2. Multi-file .kerml + .sysml, :> / :>> Inheritance, and SYS-009 Cycles
# ---------------------------------------------------------------------------


def test_kerml_multifile_inheritance_redefinition_and_ports(tmp_path: Path) -> None:
    """Multi-level :> specialization & :>> redefinition propagate attributes, units, ports, and #hardware."""
    (tmp_path / "base.kerml").write_text(
        """
        package KermlBase {
            datatype AudioFrame {
                feature sample_rate : Real = 48 [kHz];
            }
            struct EnhancedAudioFrame specializes AudioFrame {
                feature bit_depth : Integer = 24;
            }
            classifier BaseProcessor {
                feature ram_kib : Real = 64 [KiB];
                feature execution_time : Real = 4.0 [ms];
                feature power_mw : Real = 2.0 [mA*V];
            }
        }
        """,
        encoding="utf-8",
    )
    (tmp_path / "sub.sysml").write_text(
        """
        package AudioSub {
            private import KermlBase::*;

            port def BaseAudioPort {
                in item audio_in : AudioFrame;
            }
            port def EnhancedAudioPort :> BaseAudioPort {
            }

            #hardware part def MidDsp :> BaseProcessor {
                port pcm_in : EnhancedAudioPort;
                attribute :>> ram_kib = 96 [KiB];
            }

            part dsp_unit : MidDsp {
                attribute :>> execution_time = 1.5;
                attribute compute_mmac_s = 120 [MMAC/s];
            }

            part mic {
                out port mic_out : AudioFrame;
            }

            flow audio_link of AudioFrame from mic.mic_out to dsp_unit.pcm_in;
        }
        """,
        encoding="utf-8",
    )

    resolved = resolve_path(tmp_path)
    assert resolved.files == ["base.kerml", "sub.sysml"]
    assert not resolved.syntax_diagnostics
    assert not resolved.semantic_diagnostics

    dsp = resolved.symbols["AudioSub::dsp_unit"]
    # Inherited & redefined attributes
    assert dsp.attributes["execution_time"] == 1.5
    assert dsp.units["execution_time"] == "ms"  # preserved from BaseProcessor when child omitted unit
    assert dsp.attributes["ram_kib"] == 96  # overridden by MidDsp
    assert dsp.units["ram_kib"] == "KiB"
    assert dsp.attributes["power_mw"] == 2.0  # inherited from KermlBase::BaseProcessor
    assert dsp.units["power_mw"] == "mA*V"
    assert "power_mw" in dsp.inherited_attributes
    assert "ram_kib" in dsp.inherited_attributes
    assert "execution_time" not in dsp.inherited_attributes

    # Inherited port metadata & multi-level dotted flow resolution (`dsp_unit.pcm_in`)
    assert len(dsp.inherited_ports) == 1
    assert dsp.inherited_ports[0]["name"] == "pcm_in"
    assert dsp.inherited_ports[0]["item_type"] == "AudioFrame"
    assert dsp.inherited_ports[0]["direction"] == "in"
    assert any(lk["kind"] == "flow" and lk["target"] == "AudioSub::MidDsp::pcm_in" for lk in resolved.links)

    # IR projection carries inherited #hardware nature, supertypes, and units
    graph = project_to_ir(resolved, model_digest="test-digest")
    dsp_el = graph.elements["AudioSub::dsp_unit"]
    assert dsp_el["nature"] == "NODE"
    assert "KermlBase::BaseProcessor" in dsp_el["attributes"]["supertype_qnames"]
    assert dsp_el["attributes"]["_units"]["power_mw"] == "mA*V"


def test_kerml_specialization_cycle_emits_sys009() -> None:
    """Circular specialization hierarchies emit SYS-009 without hanging."""
    src = """
    package Cycles {
        part def Alpha :> Beta {
            attribute latency = 1.0 [ms];
        }
        part def Beta :> Alpha {
            attribute ram = 16 [KiB];
        }
        item def SelfLoop :> SelfLoop;
    }
    """
    resolved = resolve_files([("cycles.sysml", src)])
    assert not resolved.syntax_diagnostics
    sys009 = [d for d in resolved.semantic_diagnostics if d.code == "SYS-009"]
    assert len(sys009) == 2
    assert any("Cycles::Alpha" in d.message and "Cycles::Beta" in d.message for d in sys009)
    assert any("Cycles::SelfLoop" in d.message for d in sys009)

    graph = project_to_ir(resolved, model_digest="cycle-digest")
    report = lint_sysmlv2(resolved, graph)
    assert report["by_rule"].get("SYS-009") == 2
    assert report["score"] < 100


# ---------------------------------------------------------------------------
# 3. Subtype-Aware FED-002 Boundary Contracts
# ---------------------------------------------------------------------------


def test_federated_fed002_accepts_kerml_subtype_and_quarantines_unrelated() -> None:
    """EnhancedAudioFrame :> AudioFrame satisfies expected_item_type='AudioFrame', unrelated type quarantined."""
    root_sysml = """
    package RootSys {
        part system_host {
            out port sys_audio : AudioFrame;
        }
        item def AudioFrame;
    }
    """
    sub_sysml = """
    package SubDsp {
        item def AudioFrame;
        item def EnhancedAudioFrame :> AudioFrame;
        item def LegacyPcmStream;

        part dsp {
            in port sub_good : EnhancedAudioFrame;
            in port sub_bad : LegacyPcmStream;
        }
    }
    """
    root_graph = project_to_ir(resolve_files([("root.sysml", root_sysml)]), model_digest="root-1", model_id="system")
    sub_graph = project_to_ir(
        resolve_files([("sub.sysml", sub_sysml)]), model_digest="sub-1", model_id="subsys:dsp"
    )

    good_binding = BoundaryBinding(
        id="bnd-subtype-ok",
        kind="interface_flow",
        system_model_id="system",
        system_element_id="RootSys::system_host",
        subsystem_model_id="subsys:dsp",
        subsystem_element_id="SubDsp::dsp::sub_good",
        expected_item_type="AudioFrame",
        expected_direction="in",
    )
    bad_binding = BoundaryBinding(
        id="bnd-unrelated-fail",
        kind="interface_flow",
        system_model_id="system",
        system_element_id="RootSys::system_host",
        subsystem_model_id="subsys:dsp",
        subsystem_element_id="SubDsp::dsp::sub_bad",
        expected_item_type="AudioFrame",
        expected_direction="in",
    )

    composed = compose(root_graph, [sub_graph], [good_binding, bad_binding])

    # Subtype binding accepted with explicit audit flag
    accepted = [r for r in composed.relations if r["id"] == "bnd-subtype-ok"]
    assert len(accepted) == 1
    assert accepted[0]["attributes"]["subtype_match"] is True
    assert accepted[0]["attributes"]["item_type"] == "EnhancedAudioFrame"
    assert accepted[0]["attributes"]["expected_item_type"] == "AudioFrame"

    # Unrelated type still quarantined with FED-002
    assert len(composed.quarantined_bindings) == 1
    assert composed.quarantined_bindings[0]["binding_id"] == "bnd-unrelated-fail"
    assert composed.quarantined_bindings[0]["code"] == "FED-002"


# ---------------------------------------------------------------------------
# 4. Clean-Room .kpar Archive Security, Determinism & Federated Mount
# ---------------------------------------------------------------------------


def test_kpar_determinism_checksums_and_zipslip_rejection(tmp_path: Path) -> None:
    """create_kpar is byte-deterministic; read_kpar rejects ZipSlip, tampered checksums, and missing metadata."""
    src_dir = tmp_path / "src_model"
    src_dir.mkdir()
    (src_dir / "types.kerml").write_text(
        "package SharedTypes { datatype BaseSignal; struct TelemetryFrame specializes BaseSignal; }\n",
        encoding="utf-8",
    )
    (src_dir / "dsp.sysml").write_text(
        """
        package DspPkg {
            private import SharedTypes::*;
            part controller {
                in port sig_in : TelemetryFrame;
                attribute latency = 1.2 [ms];
            }
        }
        """,
        encoding="utf-8",
    )

    kpar_a = tmp_path / "out_a.kpar"
    kpar_b = tmp_path / "out_b.kpar"
    proj_a = create_kpar(src_dir, kpar_a, name="dsp-lib", version="1.2.3", description="Test archive")
    proj_b = create_kpar(src_dir, kpar_b, name="dsp-lib", version="1.2.3", description="Test archive")

    assert proj_a.archive_sha256 == proj_b.archive_sha256
    assert kpar_a.read_bytes() == kpar_b.read_bytes()
    summary = verify_kpar(kpar_a)
    assert summary["valid"] is True
    assert summary["checksums_verified"] is True
    assert summary["source_files"] == ["dsp.sysml", "types.kerml"]

    # Negative 1: Tampered source byte breaks .meta.json SHA-256 verification
    tampered = tmp_path / "tampered.kpar"
    with zipfile.ZipFile(kpar_a, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename == "dsp.sysml":
                data = data.replace(b"1.2", b"9.9")
            zout.writestr(info, data)
    with pytest.raises(InspectionError, match="KPAR checksum mismatch"):
        read_kpar(tampered)

    # Negative 2: ZipSlip traversal entry rejected
    zipslip = tmp_path / "zipslip.kpar"
    with zipfile.ZipFile(zipslip, "w") as zf:
        zf.writestr(".project.json", json.dumps({"name": "evil", "version": "0.1.0"}))
        zf.writestr("../escape.sysml", "package Evil {}")
    with pytest.raises(InspectionError, match="ZipSlip"):
        read_kpar(zipslip)

    # Negative 3: Absolute path rejected
    abspath_kpar = tmp_path / "abspath.kpar"
    with zipfile.ZipFile(abspath_kpar, "w") as zf:
        zf.writestr(".project.json", json.dumps({"name": "evil2", "version": "0.1.0"}))
        zf.writestr("/etc/passwd.sysml", "package Evil {}")
    with pytest.raises(InspectionError, match="ZipSlip"):
        read_kpar(abspath_kpar)

    # Negative 4: Missing .project.json rejected
    noproj = tmp_path / "noproj.kpar"
    with zipfile.ZipFile(noproj, "w") as zf:
        zf.writestr("a.sysml", "package A {}")
    with pytest.raises(InspectionError, match=r"\.project\.json"):
        read_kpar(noproj)


def _setup_federated_generic_with_kpar(tmp_path: Path) -> tuple[Path, Path, str, str]:
    """Copy Generic System into tmp_path and mount a verified .kpar KerML+SysML subsystem."""
    proj = tmp_path / "fed_kpar_proj"
    shutil.copytree(REPO_ROOT / "model/Generic System", proj / "model/Generic System")
    shutil.copytree(REPO_ROOT / "config", proj / "config")
    shutil.copytree(REPO_ROOT / "needs", proj / "needs")

    # Build a KerML + SysML .kpar subsystem with inherited attributes & compound SI units
    kpar_src = tmp_path / "kpar_src"
    kpar_src.mkdir()
    (kpar_src / "kerml_types.kerml").write_text(
        """
        package KermlTypes {
            private import ScalarValues::*;
            private import ISQ::*;
            private import SI::*;

            datatype DataPayload;
            struct EnhancedPayload specializes DataPayload;

            behavior BaseProcessingStep {
                feature execution_time : ISQ::DurationValue = 3000 [us];
                feature active_power : ISQ::PowerValue = 15 [mA*V];
                feature ram_usage : Real = 32 [KiB];
            }
        }
        """,
        encoding="utf-8",
    )
    (kpar_src / "subsystem.sysml").write_text(
        """
        package GenericSub {
            private import KermlTypes::*;
            private import SI::*;

            part def SubHost {
                in port payload_in : EnhancedPayload;
            }
            part host : SubHost {
                perform action step_filter : BaseProcessingStep {
                    attribute :>> execution_time = 2500 [us];
                }
            }
        }
        """,
        encoding="utf-8",
    )

    kpar_dest = proj / "subsystems/generic_sub.kpar"
    create_kpar(kpar_src, kpar_dest, name="generic-sub", version="1.0.0")

    # Discover a Capella PA node & PA function on Generic System
    from seh.backends.capella import CapellaBackend

    cap = CapellaBackend()
    root_ctx = cap.model_context(proj)
    root_graph = cap.project(root_ctx)
    pa_nodes = sorted(
        eid for eid, el in root_graph.elements.items() if el.get("layer") == "PA" and el.get("nature") == "NODE"
    )
    pa_fns = sorted(
        eid for eid, el in root_graph.elements.items() if el.get("layer") == "PA" and el.get("category") == "function"
    )
    assert pa_nodes and pa_fns
    pa_node_id = pa_nodes[0]
    pa_fn_id = pa_fns[0]

    # Write boundary contract (testing subtype match + refinement)
    bc_path = proj / "config/boundary.json"
    bc_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bindings": [
                    {
                        "id": "bnd-ref-kpar",
                        "kind": "refines_component",
                        "system_model_id": "system",
                        "system_element_id": pa_node_id,
                        "subsystem_model_id": "subsys:kpar_dsp",
                        "subsystem_element_id": "GenericSub::host",
                        "description": "Mount .kpar subsystem onto Capella PA node",
                    },
                    {
                        "id": "bnd-flow-kpar",
                        "kind": "interface_flow",
                        "system_model_id": "system",
                        "system_element_id": pa_node_id,
                        "subsystem_model_id": "subsys:kpar_dsp",
                        "subsystem_element_id": "GenericSub::SubHost::payload_in",
                        "expected_item_type": "DataPayload",
                        "expected_direction": "in",
                        "description": "Subtype-compatible boundary flow",
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Append [[subsystems]] mount pointing directly to the .kpar archive
    model_toml = proj / "config/model.toml"
    model_toml.write_text(
        model_toml.read_text(encoding="utf-8")
        + """
[[subsystems]]
id = "kpar_dsp"
backend = "sysmlv2"
entrypoint = "subsystems/generic_sub.kpar"
boundary_contract = "config/boundary.json"
""",
        encoding="utf-8",
    )

    return proj, kpar_dest, pa_node_id, pa_fn_id


def test_kpar_federated_mount_budget_rollup_and_drift_detection(tmp_path: Path) -> None:
    """End-to-end: mount .kpar subsystem onto Capella, roll up inherited+compound-SI budgets, detect drift."""
    proj, kpar_dest, pa_node_id, pa_fn_id = _setup_federated_generic_with_kpar(tmp_path)

    # 1. Direct SysMLv2Backend.inspect on the .kpar archive works cleanly
    backend = SysMLv2Backend()
    insp = backend.inspect(kpar_dest)
    assert insp["checks"]["syntax_valid"] is True
    assert insp["checks"]["semantic_valid"] is True
    assert sorted(insp["model"]["files_analyzed"]) == ["kerml_types.kerml", "subsystem.sysml"]

    # 2. load_federated_bundle mounts Capella + .kpar and accepts KerML subtype boundary
    bundle = load_federated_bundle(proj)
    assert "subsys:kpar_dsp" in bundle.subsystem_graphs
    assert not bundle.composed_graph.quarantined_bindings
    sub_links = [r for r in bundle.composed_graph.relations if r["id"] == "bnd-flow-kpar"]
    assert len(sub_links) == 1
    assert sub_links[0]["attributes"]["subtype_match"] is True

    # 3. Cross-boundary co-design roll-up evaluates inherited & redefined attributes with compound SI units
    resource_study = {
        "schema_version": 1,
        "basis": "KerML Phase A .kpar federated roll-up test",
        "default_reserve_pct": 15,
        "resources": {
            "power_mw": {"label": "Active Power", "unit": "mW"},
            "ram_kib": {"label": "SRAM", "unit": "KiB"},
        },
        "node_capacities": {
            pa_node_id: {
                "reserve_pct": 15,
                "capacity": {"power_mw": 50.0, "ram_kib": 128.0},
            }
        },
        "function_demands": {
            pa_fn_id: {"wcet_ms": 5.0, "demand": {"power_mw": 5.0, "ram_kib": 10.0}},
        },
        "latency_chains": {
            "chain-1": {
                "label": "Main Audio Chain",
                "functions": [pa_fn_id],
                "deadline_ms": 4.0,
            }
        },
    }
    mapping_spec = {
        "schema_version": 1,
        "coverage_mode": "partial",
        "declared_modes": ["Everyday"],
        "mode_chains": {"Everyday": "chain-1"},
        "mappings": [
            {
                "id": "map-wcet",
                "system_element_id": pa_fn_id,
                "metric": "wcet_ms",
                "target_unit": "ms",
                "mode": "Everyday",
                "scope": "active",
                "aggregation": "replace_sequential_sum",
                "contributions": [
                    {
                        "model_id": "subsys:kpar_dsp",
                        "element_id": "GenericSub::host::step_filter",
                        "field": "execution_time",  # 2500 [us] (:>> override) -> 2.5 ms
                    }
                ],
            },
            {
                "id": "map-power",
                "system_element_id": pa_fn_id,
                "metric": "power_mw",
                "target_unit": "mW",
                "mode": "Everyday",
                "scope": "active",
                "aggregation": "replace_sum",
                "contributions": [
                    {
                        "model_id": "subsys:kpar_dsp",
                        "element_id": "GenericSub::host::step_filter",
                        "field": "active_power",  # 15 [mA*V] (inherited from KerML!) -> 15.0 mW
                    }
                ],
            },
        ],
    }

    res = evaluate_federated_codesign(bundle, resource_study, mapping_spec)
    assert res["status"] == "passed", f"Unexpected findings: {res.get('indeterminate_findings')}"
    assert res["passed"] is True
    assert res["codesign"]["chains"]["chain-1"]["total_ms"] == pytest.approx(2.5)
    assert res["codesign"]["chains"]["chain-1"]["status"] == "met"
    # Verify compound unit conversion `15 [mA*V] -> 15.0 mW` rolled up cleanly
    power_trace = next(m for m in res["contributions"] if m["id"] == "map-power")
    assert power_trace["canonical_value"] == pytest.approx(15.0)
    assert power_trace["canonical_unit"] == "mW"

    # 4. Frozen-bundle integrity passes before mutation, then catches .kpar drift immediately
    pre_check = verify_frozen_bundle(proj, bundle)
    assert pre_check["passed"] is True

    # Rebuild the .kpar with a modified execution_time (still valid internal checksums, new archive hash)
    alt_src = tmp_path / "kpar_src"
    sysml_file = alt_src / "subsystem.sysml"
    sysml_file.write_text(sysml_file.read_text(encoding="utf-8").replace("2500 [us]", "3100 [us]"), encoding="utf-8")
    create_kpar(alt_src, kpar_dest, name="generic-sub", version="1.0.1")

    drift_check = verify_frozen_bundle(proj, bundle)
    assert drift_check["passed"] is False
    assert "subsystems/generic_sub.kpar" in drift_check["changed_files"]
    assert "subsystem:subsys:kpar_dsp" in drift_check["changed_inputs"]

    # Ensure evidence helper still digests cleanly
    assert len(hashlib.sha256(kpar_dest.read_bytes()).hexdigest()) == 64
    assert isinstance(evidence.digest({"k": "v"}), str)
