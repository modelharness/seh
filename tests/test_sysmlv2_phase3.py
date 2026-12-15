"""Phase 3 tests: bounded SysML v2 CST writer, semantic diff, multi-alternative comparison, and Explorer."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from seh import alternatives, changes, evidence, explorer, inspection, linter
from seh.inspection import InspectionError

COMMENTED_SYSML = """\
/* Manual header copyright & engineering note — must survive every edit! */
package AudioTypes {
    // PCM frame definition shared across subsystems
    item def AudioFramePCM;

    port def AudioInPort {
        in item pcm : AudioFramePCM;
    }
}

package AudioDSP {
    private import AudioTypes::*;

    // Hardware host budget
    #hardware part audioDspNode {
        @seh::id { value = "sysml::dsp_node"; }
        attribute compute_mmac_s = 90 [MMAC/s];
        attribute ram_kib = 384 [KiB];
    }

    part audioDsp {
        @seh::id { value = "sysml::dsp_subsys"; }
        port pcm_in : AudioInPort;

        // Core real-time signal path
        perform action runBeamformer {
            @seh::id { value = "sysml::act_mvdr"; }
            attribute wcet_ms = 1.8 [ms];
        }
    }

    allocate audioDsp to audioDspNode;

    state dspModes {
        @seh::id { value = "sysml::sm_dsp"; }
        state idle;
        state active;
        transition wake first idle accept startCmd then active;
    }
}
"""


def _init_sysml_workspace(root: Path) -> str:
    (root / "model").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "proposals").mkdir(parents=True)
    (root / "model/audio_dsp.sysml").write_text(COMMENTED_SYSML, encoding="utf-8")
    h = inspection.hashes(root / "model")
    (root / "config/model-manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in h.items()]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "config/model.toml").write_text(
        "[reference_model]\n"
        'backend = "sysmlv2"\n'
        'name = "Audio DSP SysML v2"\n'
        'entrypoint = "model/audio_dsp.sysml"\n'
        'manifest = "config/model-manifest.json"\n\n'
        "[workspace]\n"
        'work_directory = "work"\n'
        'reports_directory = "reports"\n',
        encoding="utf-8",
    )
    return str(evidence.model_context(root)["base_digest"])


def test_sysmlv2_bounded_apply_preserves_comments_idempotency_and_restore(tmp_path: Path) -> None:
    base_digest = _init_sysml_workspace(tmp_path)
    before_text = (tmp_path / "model/audio_dsp.sysml").read_text(encoding="utf-8")

    proposal = {
        "schema_version": 1,
        "id": "PROP-SYSML-AFC-01",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {
                "id": "OP-AFC-ACT",
                "action": "add_action",
                "parent_id": "AudioDSP",
                "name": "cancelFeedback",
                "attributes": {"wcet_ms": 0.5},
                "units": {"wcet_ms": "ms"},
                "doc": "Adaptive FIR acoustic feedback canceller.",
            },
            {
                "id": "OP-AFC-ALLOC",
                "action": "add_allocation",
                "parent_id": "AudioDSP",
                "source_id": "@OP-AFC-ACT",
                "target_id": "sysml::dsp_subsys",
            },
            {
                "id": "OP-AFC-FLOW",
                "action": "add_flow",
                "parent_id": "AudioDSP",
                "name": "cleanAudio",
                "item_type": "AudioFramePCM",
                "source_id": "@OP-AFC-ACT",
                "target_id": "sysml::act_mvdr",
            },
            {
                "id": "OP-AFC-REQ",
                "action": "add_requirement",
                "parent_id": "AudioDSP",
                "name": "feedbackReq",
                "short_name": "REQ-AFC-01",
                "doc": "Cancel acoustic feedback within 0.5 ms.",
            },
            {
                "id": "OP-AFC-SAT",
                "action": "add_satisfy",
                "parent_id": "AudioDSP",
                "requirement_id": "@OP-AFC-REQ",
                "target_id": "@OP-AFC-ACT",
            },
            {
                "id": "OP-AFC-STATE",
                "action": "add_state",
                "parent_id": "sysml::sm_dsp",
                "name": "calibrating",
            },
            {
                "id": "OP-AFC-TR",
                "action": "add_transition",
                "parent_id": "sysml::sm_dsp",
                "name": "enterCal",
                "source_id": "AudioDSP::dspModes::idle",
                "target_id": "@OP-AFC-STATE",
                "trigger": "calCmd",
            },
            {
                "id": "OP-ATTR",
                "action": "add_attribute",
                "parent_id": "sysml::dsp_node",
                "name": "power_mw",
                "value": 2.45,
                "unit": "mW",
            },
            {
                "id": "OP-RENAME",
                "action": "rename_element",
                "target_id": "sysml::act_mvdr",
                "name": "runMvdrBeamformer",
            },
        ],
    }

    # Unreviewed draft without allow_draft is rejected
    with pytest.raises(InspectionError, match="use --allow-draft"):
        changes.apply_change(tmp_path, None, proposal, "afc-draft", allow_draft=False, standalone=True)

    receipt = changes.apply_change(tmp_path, None, proposal, "afc-candidate", allow_draft=True, standalone=True)
    assert receipt["backend"] == "sysmlv2"
    assert receipt["mode"] == "standalone_unlinked"
    assert len(receipt["outcomes"]) == 9
    assert receipt["semantic_diagnostics"] == []

    # 1. Reference fixture is 100% untouched!
    assert (tmp_path / "model/audio_dsp.sysml").read_text(encoding="utf-8") == before_text

    # 2. Manual comments & header preserved verbatim in edited workcopy!
    edited_text = (tmp_path / "work/afc-candidate/project/audio_dsp.sysml").read_text(encoding="utf-8")
    assert "/* Manual header copyright & engineering note — must survive every edit! */" in edited_text
    assert "// PCM frame definition shared across subsystems" in edited_text
    assert "// Hardware host budget" in edited_text
    assert "// Core real-time signal path" in edited_text
    assert "runMvdrBeamformer" in edited_text

    # 3. Post-edit SysML v2 quality lint is spotless 100/100 Grade A!
    rep = linter.lint_project(tmp_path, workcopy="afc-candidate", fail_on="warning", min_score=100)
    assert rep["passed"] is True
    assert rep["score"] == 100
    assert rep["grade"] == "A"

    # 4. Semantic diff shows exact additions + rename + attribute modification, 0 removed!
    diff = explorer.semantic_diff(
        evidence.model_context(tmp_path, None),
        evidence.model_context(tmp_path, "afc-candidate"),
        "reference",
        "afc-candidate",
    )
    assert diff["summary"]["added_elements"] == 2  # cancelFeedback action + feedbackReq requirement
    assert diff["summary"]["removed_elements"] == 0
    assert diff["summary"]["modified_elements"] == 2  # audioDspNode (+power_mw) + runBeamformer -> runMvdrBeamformer
    assert diff["summary"]["added_relations"] == 3  # allocate + flow + satisfy

    # 5. Stale base_digest & duplicate destination are rejected cleanly
    with pytest.raises(InspectionError, match="already exists"):
        changes.apply_change(tmp_path, None, proposal, "afc-candidate", allow_draft=True, standalone=True)
    stale = {**proposal, "base_digest": "0" * 64}
    with pytest.raises(InspectionError, match="Stale proposal"):
        changes.apply_change(tmp_path, None, stale, "afc-stale", allow_draft=True, standalone=True)

    # 6. Recoverable checkpoint restores exact original .sysml bytes!
    changes.restore_change(tmp_path, "afc-candidate", "afc-restored")
    restored_text = (tmp_path / "work/afc-restored/project/audio_dsp.sysml").read_text(encoding="utf-8")
    assert restored_text == before_text


def test_sysmlv2_compare_alternatives_and_explorer_bundle(tmp_path: Path) -> None:
    base_digest = _init_sysml_workspace(tmp_path)

    alt_unallocated = {
        "schema_version": 1,
        "id": "PROP-SYSML-ALT-A",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {"id": "OP-1", "action": "add_action", "parent_id": "AudioDSP", "name": "unallocatedFilter"},
        ],
    }
    alt_clean = {
        "schema_version": 1,
        "id": "PROP-SYSML-ALT-B",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {"id": "OP-1", "action": "add_action", "parent_id": "AudioDSP", "name": "allocatedFilter"},
            {
                "id": "OP-2",
                "action": "add_allocation",
                "parent_id": "AudioDSP",
                "source_id": "@OP-1",
                "target_id": "sysml::dsp_subsys",
            },
        ],
    }
    (tmp_path / "proposals/alt-a.json").write_text(json.dumps(alt_unallocated, indent=2), encoding="utf-8")
    (tmp_path / "proposals/alt-b.json").write_text(json.dumps(alt_clean, indent=2), encoding="utf-8")

    cmp_rep = alternatives.compare_alternatives(
        tmp_path,
        records_path=None,
        proposals=[("alt-a", Path("proposals/alt-a.json")), ("alt-b", Path("proposals/alt-b.json"))],
    )
    assert cmp_rep["passed"] is True
    assert cmp_rep["evaluated_count"] == 2
    assert cmp_rep["advisory_ranking"] == ["alt-b", "alt-a"]
    by_label = {a["label"]: a for a in cmp_rep["alternatives"]}
    assert by_label["alt-a"]["quality"]["score"] == 90
    assert "SYS-003" in by_label["alt-a"]["quality"]["introduced_rules"]
    assert by_label["alt-b"]["quality"]["score"] == 100
    assert not (tmp_path / "work").exists()  # Ephemeral comparison left repo untouched!

    # Apply alt-b and build a full offline interactive HTML Explorer comparing reference -> alt-b!
    changes.apply_change(tmp_path, None, alt_clean, "alt-b", allow_draft=True, standalone=True)
    summary = explorer.generate(
        tmp_path,
        SimpleNamespace(
            output=Path("reports/sysml-explorer"),
            workcopy="alt-b",
            records=None,
            results=[],
            native_report=None,
            compare_reference=True,
            compare_workcopy=None,
            strict=False,
            require_verified=False,
        ),
    )
    assert summary["quality_score"] == 100
    assert summary["quality_grade"] == "A"
    exp_dir = tmp_path / "reports/sysml-explorer"
    assert (exp_dir / "index.html").is_file()
    assert (exp_dir / "semantic-diff.json").is_file()
    diff_json = json.loads((exp_dir / "semantic-diff.json").read_text(encoding="utf-8"))
    assert diff_json["before_label"] == "reference"
    assert diff_json["after_label"] == "alt-b"
    assert diff_json["summary"]["added_elements"] == 1
    assert diff_json["summary"]["added_relations"] == 1

    node = shutil.which("node")
    if node:
        html = (exp_dir / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        assert scripts
        js_file = tmp_path / "sysml_explorer_check.mjs"
        js_file.write_text(max(scripts, key=len), encoding="utf-8")
        chk = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"Explorer JS syntax error: {chk.stderr}"
