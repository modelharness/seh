"""Phase 2 tests for the OMG SysML v2 backend (CST parser, resolver, linter, CLI, and Arcadia+SysML v2 federation)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from seh import backends, cli, inspection, linter
from seh.backends import get_backend, list_backends, load_federated_graph
from seh.backends.sysmlv2 import parse_text, resolve_files

REPO = Path(__file__).resolve().parents[1]

CLEAN_AUDIO_DSP_SYSML = """\
package AudioTypes {
    item def AudioFramePCM;
    item def FilteredAudioPCM;

    port def AudioInPort {
        in item pcm : AudioFramePCM;
    }

    port def AudioOutPort {
        out item filtered : FilteredAudioPCM;
    }
}

package AudioDSP {
    private import AudioTypes::*;

    #hardware part def HardwareNode;

    requirement <'REQ-DSP-01'> latencyReq {
        doc /* Audio DSP filtering frame execution shall complete within 2.0 ms. */
    }

    #hardware part audioDspNode : HardwareNode {
        @seh::id { value = "sysml::audio_dsp_node"; }
        attribute compute_mmac_s = 90 [MMAC/s];
        attribute ram_kib = 384 [KiB];
        attribute power_mw = 2.25 [mW];
    }

    part audioDspSubsystem {
        @seh::id { value = "sysml::audio_dsp_root"; }
        port pcm_in : AudioInPort;
        port pcm_out : AudioOutPort;

        perform action runBeamformer {
            attribute wcet_ms = 1.8 [ms];
        }
    }

    action runLimiter {
        attribute wcet_ms = 0.2 [ms];
    }

    allocate runLimiter to audioDspSubsystem;
    allocate audioDspSubsystem to audioDspNode;

    flow audioChain of AudioFramePCM from audioDspSubsystem.runBeamformer to runLimiter;

    satisfy requirement <'REQ-DSP-01'> by audioDspSubsystem;

    use case processAudio {
        actor wearer;
        subject dsp : audioDspSubsystem;
    }

    state dspModes {
        state idle;
        state active;
        state degraded;

        transition wake first idle accept startCmd then active;
        transition fault first active accept deadlineMiss if retriesExceeded then degraded;
        transition recover first degraded accept resetOk then active;
    }
}
"""


def _write_sysml_project(root: Path, filename: str, content: str, *, name: str = "Audio DSP SysML v2") -> None:
    (root / "model").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    entry = root / "model" / filename
    entry.write_text(content, encoding="utf-8")
    h = inspection.hashes(root / "model")
    (root / "config/model-manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in h.items()]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "config/model.toml").write_text(
        "[reference_model]\n"
        'backend = "sysmlv2"\n'
        f'name = "{name}"\n'
        f'entrypoint = "model/{filename}"\n'
        'manifest = "config/model-manifest.json"\n\n'
        "[workspace]\n"
        'work_directory = "work"\n'
        'reports_directory = "reports"\n',
        encoding="utf-8",
    )


def test_sysmlv2_registered_and_cli_backends_lists_both(capsys: pytest.CaptureFixture[str]) -> None:
    listed = list_backends()
    assert "capella" in listed
    assert "sysmlv2" in listed
    assert listed["sysmlv2"]["capabilities"]["supports_federated_subsystems"] is True

    rc = cli.main(["backends", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload["backends"]) >= {"capella", "sysmlv2"}


def test_sysmlv2_cst_parser_preserves_spans_and_recovers_from_syntax_errors() -> None:
    pr = parse_text(CLEAN_AUDIO_DSP_SYSML, "audio_dsp.sysml")
    assert pr.diagnostics == []
    assert [n.name for n in pr.nodes] == ["AudioTypes", "AudioDSP"]
    # Exact body spans exist for Phase 3 surgical CST edits
    pkg = pr.nodes[1]
    assert pkg.span.body_start is not None and pkg.span.body_end is not None
    assert CLEAN_AUDIO_DSP_SYSML[pkg.span.body_start - 1] == "{"
    assert CLEAN_AUDIO_DSP_SYSML[pkg.span.body_end] == "}"

    broken = "package Broken {\n  part goodPart;\n  ??? bad token;\n  part recoveredPart;\n}\n"
    pr_bad = parse_text(broken, "broken.sysml")
    assert len(pr_bad.diagnostics) >= 1
    assert pr_bad.diagnostics[0].line == 3
    child_names = [c.name for c in pr_bad.nodes[0].children]
    assert "goodPart" in child_names
    assert "recoveredPart" in child_names


def test_standalone_sysmlv2_inspect_project_viewpoints_and_perfect_lint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_sysml_project(tmp_path, "audio_dsp.sysml", CLEAN_AUDIO_DSP_SYSML)

    inv = inspection.inspect_project(tmp_path)
    assert inv["model"]["backend"] == "sysmlv2"
    assert inv["checks"]["syntax_valid"] is True
    assert inv["checks"]["semantic_valid"] is True
    assert inv["checks"]["source_unchanged"] is True

    be = get_backend("sysmlv2")
    ctx = be.model_context(tmp_path)
    graph = be.project(ctx)
    assert graph.backend == "sysmlv2"
    assert graph.issues == []
    assert "sysml::audio_dsp_node" in graph.elements
    assert graph.elements["sysml::audio_dsp_node"]["nature"] == "NODE"
    assert graph.elements["sysml::audio_dsp_node"]["attributes"]["compute_mmac_s"] == 90
    assert graph.elements["sysml::audio_dsp_node"]["attributes"]["_units"]["compute_mmac_s"] == "MMAC/s"

    # Port item_type resolved automatically from imported PortDefinition!
    pcm_in = graph.elements["AudioDSP::audioDspSubsystem::pcm_in"]
    assert pcm_in["attributes"]["item_type"] == "AudioFramePCM"
    assert pcm_in["attributes"]["direction"] == "in"

    # Allocations, deployments, flows, and satisfy relations projected cleanly
    rel_types = {r["type"] for r in graph.relations}
    assert {"ComponentFunctionalAllocation", "PartDeploymentLink", "FunctionalExchange", "SysMLSatisfy"} <= rel_types

    # Behavioral viewpoints extracted: 1 UseCase + 1 StateMachine (3 states, 3 transitions)
    vp, vp_issues = be.extract_viewpoints(ctx)
    assert vp_issues == []
    assert len(vp["capabilities"]) == 1
    assert len(vp["machines"]) == 1
    sm = next(iter(vp["machines"].values()))
    assert len(sm["states"]) == 3
    assert len(sm["transitions"]) == 3

    # Quality lint scores 100/100 Grade A!
    rep = linter.lint_project(tmp_path, fail_on="warning", min_score=100)
    assert rep["passed"] is True
    assert rep["backend"] == "sysmlv2"
    assert rep["score"] == 100
    assert rep["grade"] == "A"
    assert rep["counts"]["total"] == 0

    # CLI `seh inspect` and `seh lint` work directly on SysML v2 projects
    assert cli.main(["inspect", "--project-root", str(tmp_path)]) == 0
    out_inspect = capsys.readouterr().out
    assert "Backend: sysmlv2" in out_inspect
    assert cli.main(["lint", "--project-root", str(tmp_path), "--min-score", "100"]) == 0


def test_sysmlv2_linter_catches_all_defects(tmp_path: Path) -> None:
    defective = """\
package BadModel {
    #hardware part bareNode;
    part comp {
        port untypedPort;
    }
    part comp;
    part ghost : MissingType;
    action orphanAction;
    action targetAction;
    flow rawFlow from orphanAction to targetAction;
    requirement <'REQ-UNSAT'> openReq;
    state brokenSm {
        state s1;
        transition badTr first s1 then missingState;
    }
}
"""
    _write_sysml_project(tmp_path, "bad.sysml", defective, name="Defective SysML v2")
    rep = linter.lint_project(tmp_path, fail_on="error")
    assert rep["passed"] is False
    found_rules = {f["rule"] for f in rep["findings"]}
    assert {"SYS-002", "SYS-003", "SYS-004", "SYS-005", "SYS-006", "SYS-007", "SYS-008"} <= found_rules


def test_real_federated_arcadia_system_plus_sysmlv2_subsystem_and_icd_drift(tmp_path: Path) -> None:
    """Mount a REAL .sysml Audio DSP subsystem onto Generic System (Capella PA) and verify FED-* checks!"""
    shutil.copytree(REPO / "model/Generic System", tmp_path / "model/Generic System")
    shutil.copytree(REPO / "config", tmp_path / "config")

    cap = backends.get_backend("capella")
    base_graph = cap.project(cap.model_context(tmp_path))
    pa_comp_id = next(
        uid
        for uid, elem in base_graph.elements.items()
        if elem["layer"] == "PA" and elem["category"] == "component" and not elem.get("is_actor")
    )

    sub_dir = tmp_path / "subsystems/audio_dsp"
    sub_dir.mkdir(parents=True)
    sub_file = sub_dir / "audio_dsp.sysml"
    sub_file.write_text(CLEAN_AUDIO_DSP_SYSML, encoding="utf-8")

    (tmp_path / "config/audio_dsp_boundary.json").write_text(
        json.dumps(
            {
                "bindings": [
                    {
                        "id": "BIND-ICD-PCM-IN",
                        "kind": "interface_flow",
                        "system_element_id": pa_comp_id,
                        "subsystem_element_id": "AudioDSP::audioDspSubsystem::pcm_in",
                        "expected_item_type": "AudioFramePCM",
                        "description": "Capella PA input exchange must match SysML v2 AudioFramePCM port",
                    }
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    model_toml = (tmp_path / "config/model.toml").read_text(encoding="utf-8")
    model_toml += (
        "\n[[subsystems]]\n"
        'id = "audio_dsp"\n'
        'backend = "sysmlv2"\n'
        'entrypoint = "subsystems/audio_dsp/audio_dsp.sysml"\n'
        f'refines_component_id = "{pa_comp_id}"\n'
        'root_element_id = "sysml::audio_dsp_root"\n'
        'boundary_contract = "config/audio_dsp_boundary.json"\n'
    )
    (tmp_path / "config/model.toml").write_text(model_toml, encoding="utf-8")

    # 1. Valid federated Arcadia + SysML v2 graph composes cleanly with 0 issues!
    fed = load_federated_graph(tmp_path)
    assert fed.backend == "federated"
    assert fed.issues == []
    assert pa_comp_id in fed.elements
    assert "sysml::audio_dsp_root" in fed.elements
    assert "AudioDSP::audioDspSubsystem::pcm_in" in fed.elements

    rep_ok = linter.lint_project(tmp_path, fail_on="error")
    assert rep_ok["backend"] == "federated"
    assert rep_ok["passed"] is True
    assert not any(f["rule"].startswith(("FED-", "SYS-")) for f in rep_ok["findings"])

    # 2. Introduce ICD item-type drift in the SysML v2 subsystem -> FED-002 fails the CI gate!
    drifted = CLEAN_AUDIO_DSP_SYSML.replace("in item pcm : AudioFramePCM;", "in item pcm : FilteredAudioPCM;")
    sub_file.write_text(drifted, encoding="utf-8")

    rep_drift = linter.lint_project(tmp_path, fail_on="error")
    assert rep_drift["passed"] is False
    assert "FED-002" in {f["rule"] for f in rep_drift["findings"]}


def test_resolver_handles_multiple_files_and_cross_file_imports() -> None:
    types_src = "package Shared { item def TelemetryPacket; port def TelemetryOut { out item pkt : TelemetryPacket; } }\n"
    sub_src = "package Radio { private import Shared::*; part tx { port outPort : TelemetryOut; } }\n"
    res = resolve_files([("shared.sysml", types_src), ("radio.sysml", sub_src)])
    assert res.syntax_diagnostics == []
    assert res.semantic_diagnostics == []
    port_sym = res.symbols["Radio::tx::outPort"]
    assert port_sym.attributes["item_type"] == "TelemetryPacket"
    assert port_sym.attributes["direction"] == "out"
