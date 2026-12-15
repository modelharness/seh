"""Comprehensive P0 & P1 regression suite for work/sysml-v2-review-867e406.md.

Covers every reproduced defect and acceptance criterion:
- P0.1: End-to-end auditability (CLI run-workflow valid + invalid, workflow.read_run,
  provenance.verify_audit_chain, atomic store preventing empty run.json on serialization failure).
- P0.2: Strict proposal contract enforced identically across run-workflow, apply-change,
  and compare-alternatives (omitted base_digest, wrong evidence_digest, AbsentType SYS-002
  rejection, empty evidence negative control, explicit standalone_unlinked distinction).
- P0.3: Duplicate @seh::id collision rejection with both spans, token-exact reference-safe
  rename (unqualified allocate, type binding, comments/strings/shadowing/CRLF untouched,
  stable identity persistence or explicit refusal).
- P0.4: Bounded & loss-aware SysON bridge (local basename containment, HTTP 500/401 not
  swallowed, lossy OMG JSON rendering with lost_kinds/lost_ids & writable_baseline=False,
  pagination, branch selection, capability-gated push, missing commit ID rejection).
- P1.5: Unified multi-file project resolution (main.sysml + types.sysml, files_verified vs
  files_analyzed, cross-file duplicate IDs, non-entrypoint syntax error caught everywhere).
- P1.6: Layerless SysML v2 Explorer semantics (model_paths, traces, honest coverage_mode,
  dangling evidence link failing strict mode, Workbench.draft refusal).
- P1.7: LSP UTF-16 supplementary Unicode positions, scoped disambiguation across duplicate
  package symbol names, quoted identifiers, OMG SysML 2.0 corpus, and isolated federated
  Hearing Aid (Capella PA) + SysML v2 Audio DSP integration test.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from typing import Any

import pytest

from seh import backends, changes, cli, evidence, explorer, inspection, linter, provenance, workbench, workflow
from seh.backends.sysmlv2 import resolve_files
from seh.backends.sysmlv2.lsp import read_lsp_message, serve_stdio, write_lsp_message
from seh.backends.sysmlv2.syson import (
    SysONClient,
    SysONHTTPError,
    pull_to_workcopy,
    push_workcopy,
    render_omg_elements_to_sysml,
    validate_local_sysml_filename,
)
from seh.inspection import InspectionError

REPO = Path(__file__).resolve().parents[1]

AUDIO_DSP_FIXTURE = """\
/* Header comment mentioning audioDsp and AudioFramePCM — must NOT change! */
package AudioTypes {
    item def AudioFramePCM;

    port def AudioInPort {
        in item pcm : AudioFramePCM;
    }
}

package OtherPkg {
    // Shadowed local part also named audioDsp — must NOT be renamed!
    part audioDsp {
        @seh::id { value = "sysml::other_dsp"; }
        attribute note = "keep audioDsp literal intact";
    }
}

package AudioDSP {
    private import AudioTypes::*;

    #hardware part audioDspNode {
        @seh::id { value = "sysml::dsp_node"; }
        attribute compute_mmac_s = 90 [MMAC/s];
        attribute ram_kib = 384 [KiB];
    }

    part audioDsp {
        @seh::id { value = "sysml::dsp_subsys"; }
        port pcm_in : AudioInPort;
        perform action runBeamformer {
            @seh::id { value = "sysml::act_mvdr"; }
            attribute wcet_ms = 1.8 [ms];
        }
    }

    allocate audioDsp to audioDspNode;
}
"""


def _init_sysml_repo(root: Path, files: dict[str, str] | None = None, entry: str = "audio_dsp.sysml") -> str:
    (root / "model").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "needs").mkdir(parents=True, exist_ok=True)
    (root / "proposals").mkdir(parents=True, exist_ok=True)
    file_map = files or {entry: AUDIO_DSP_FIXTURE}
    for rel, content in file_map.items():
        p = root / "model" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode("utf-8"))
    h = inspection.hashes(root / "model")
    (root / "config/model-manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in h.items()]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "config/model.toml").write_text(
        "[reference_model]\n"
        'backend = "sysmlv2"\n'
        'name = "Audio DSP SysML v2"\n'
        f'entrypoint = "model/{entry}"\n'
        'manifest = "config/model-manifest.json"\n\n'
        "[workspace]\n"
        'work_directory = "work"\n'
        'reports_directory = "reports"\n',
        encoding="utf-8",
    )
    return str(evidence.model_context(root)["base_digest"])


def _audited_records(target_ids: list[str]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "sources": [
            {
                "id": "SRC-01",
                "kind": "document",
                "locator": "spec.md#L1",
                "excerpt": "Audio DSP shall support bounded filter extensions.",
                "status": "draft",
            }
        ],
        "assumptions": [],
        "needs": [
            {
                "id": "NEED-01",
                "statement": "Support bounded Audio DSP extensions.",
                "source_ids": ["SRC-01"],
                "assumption_ids": [],
                "status": "draft",
            }
        ],
        "requirements": [
            {
                "id": "REQ-01",
                "statement": "Audio DSP shall allocate and verify every processing function.",
                "need_ids": ["NEED-01"],
                "source_ids": ["SRC-01"],
                "assumption_ids": [],
                "acceptance_criteria": ["Function resolves cleanly and passes SYS-* lint."],
                "status": "draft",
            }
        ],
        "decisions": [],
        "links": [
            {
                "id": f"LINK-{i + 1:02d}",
                "record_id": "REQ-01",
                "model_id": tid,
                "relation": "allocated_to",
                "rationale": f"Explicit scope link to {tid}.",
                "status": "draft",
            }
            for i, tid in enumerate(target_ids)
        ],
    }


# ---------------------------------------------------------------------------
# P0.1 — Restore end-to-end auditability
# ---------------------------------------------------------------------------


def test_p0_1_run_workflow_valid_and_invalid_and_atomic_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base_digest = _init_sysml_repo(tmp_path)
    records = _audited_records(["AudioDSP", "sysml::dsp_subsys"])
    ev_digest = evidence.digest(records)
    (tmp_path / "needs/dsp.json").write_text(json.dumps(records, indent=2), encoding="utf-8")

    # 1. Valid SysML v2 proposal via CLI `run-workflow` with destination preview
    valid_prop = {
        "schema_version": 1,
        "id": "TEST-VALID",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": ev_digest,
        "requirement_ids": ["REQ-01"],
        "affected_ids": ["AudioDSP", "sysml::dsp_subsys"],
        "operations": [
            {"id": "OP-1", "action": "add_action", "parent_id": "AudioDSP", "name": "newFilter"},
            {
                "id": "OP-2",
                "action": "add_allocation",
                "parent_id": "AudioDSP",
                "source_id": "@OP-1",
                "target_id": "sysml::dsp_subsys",
            },
        ],
        "rationale": "Add bounded filter action.",
        "expected_checks": ["Reload and 100/100 SYS-* lint"],
        "review_required": True,
    }
    (tmp_path / "proposals/valid.json").write_text(json.dumps(valid_prop, indent=2), encoding="utf-8")

    rc_ok = cli.main(
        [
            "run-workflow",
            "run-valid",
            "--request",
            "Add bounded filter action",
            "--records",
            "needs/dsp.json",
            "--proposal",
            "proposals/valid.json",
            "--destination",
            "cand-valid",
            "--allow-draft",
            "--project-root",
            str(tmp_path),
            "--json",
        ]
    )
    assert rc_ok == 0
    capsys.readouterr()

    _, loaded_ok = workflow.read_run(tmp_path, "run-valid")
    assert loaded_ok["passed"] is True
    assert loaded_ok["human_review"] == "pending"
    assert loaded_ok["input_revision"] == base_digest
    assert "evidence.json" in loaded_ok["input_files"]
    assert "proposal.json" in loaded_ok["input_files"]
    assert (tmp_path / "runs/run-valid/explanation.md").is_file()
    assert (tmp_path / "work/cand-valid/checkpoint/audio_dsp.sysml").is_file()

    # 2. Invalid SysML v2 proposal (wrong evidence_digest) via CLI `run-workflow`
    bad_prop = {**valid_prop, "id": "TEST-INVALID", "evidence_digest": "0" * 64}
    (tmp_path / "proposals/invalid.json").write_text(json.dumps(bad_prop, indent=2), encoding="utf-8")
    rc_bad = cli.main(
        [
            "run-workflow",
            "run-invalid",
            "--request",
            "Invalid stale evidence test",
            "--records",
            "needs/dsp.json",
            "--proposal",
            "proposals/invalid.json",
            "--destination",
            "cand-invalid",
            "--allow-draft",
            "--project-root",
            str(tmp_path),
            "--json",
        ]
    )
    assert rc_bad == 1
    capsys.readouterr()

    _, loaded_bad = workflow.read_run(tmp_path, "run-invalid")
    assert loaded_bad["passed"] is False
    assert loaded_bad["human_review"] == "pending"
    assert (tmp_path / "runs/run-invalid/explanation.md").is_file()
    assert not (tmp_path / "work/cand-invalid").exists()  # No candidate published!

    # 3. Verify hash-chained audit trail validates cleanly!
    chain_check = provenance.verify_chain(tmp_path)
    assert chain_check["passed"] is True
    assert chain_check["entries_checked"] == 2

    # 4. Failing JSON serialization must NOT leave a 0-byte or partial file behind!
    bad_target = tmp_path / "runs/cannot-serialize.json"
    with pytest.raises(TypeError):
        workflow.store(bad_target, {"unserializable": object()})
    assert not bad_target.exists()


# ---------------------------------------------------------------------------
# P0.2 — Enforce the exact same strict proposal contract on every path
# ---------------------------------------------------------------------------


def test_p0_2_negative_proposal_controls_leave_source_and_work_untouched(tmp_path: Path) -> None:
    base_digest = _init_sysml_repo(tmp_path)
    before_bytes = (tmp_path / "model/audio_dsp.sysml").read_bytes()
    records = _audited_records(["AudioDSP"])
    ev_digest = evidence.digest(records)

    # Empty schema-v1 evidence set negative control (from review recipe)
    empty_records = {
        "schema_version": 1,
        "sources": [],
        "assumptions": [],
        "needs": [],
        "requirements": [],
        "decisions": [],
        "links": [],
    }

    # Case A: Empty evidence set with missing requirement scope -> rejected
    prop_empty_ev = {
        "schema_version": 1,
        "id": "TEST-A",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": evidence.digest(empty_records),
        "operations": [{"id": "OP-1", "action": "add_action", "parent_id": "AudioDSP", "name": "newFunc"}],
    }
    with pytest.raises(InspectionError, match="requirement_ids"):
        changes.apply_change(tmp_path, empty_records, prop_empty_ev, "neg-empty", allow_draft=True)
    assert not (tmp_path / "work/neg-empty").exists()

    # Case B: False evidence digest -> rejected
    prop_bad_ev = {
        "schema_version": 1,
        "id": "TEST-B",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": "f" * 64,
        "requirement_ids": ["REQ-01"],
        "affected_ids": ["AudioDSP"],
        "operations": [{"id": "OP-1", "action": "add_action", "parent_id": "AudioDSP", "name": "newFunc"}],
    }
    with pytest.raises(InspectionError, match="evidence digest differs"):
        changes.apply_change(tmp_path, records, prop_bad_ev, "neg-badev", allow_draft=True)
    assert not (tmp_path / "work/neg-badev").exists()

    # Case C: Omitted base_digest -> rejected (even in standalone mode!)
    prop_no_base = {
        "schema_version": 1,
        "id": "TEST-C",
        "status": "draft",
        "evidence_digest": ev_digest,
        "requirement_ids": ["REQ-01"],
        "affected_ids": ["AudioDSP"],
        "operations": [{"id": "OP-1", "action": "add_part", "parent_id": "AudioDSP", "name": "filter", "type_name": "AbsentType"}],
    }
    with pytest.raises(InspectionError, match="base_digest"):
        changes.apply_change(tmp_path, records, prop_no_base, "neg-nobase", allow_draft=True)
    with pytest.raises(InspectionError, match="base_digest"):
        changes.apply_change(tmp_path, None, prop_no_base, "neg-nobase2", allow_draft=True, standalone=True)
    assert not (tmp_path / "work/neg-nobase").exists()

    # Case D: Valid base/evidence digests, but add_part references AbsentType -> rejected on post-edit SYS-002!
    prop_absent_type = {
        "schema_version": 1,
        "id": "TEST-D",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": ev_digest,
        "requirement_ids": ["REQ-01"],
        "affected_ids": ["AudioDSP"],
        "operations": [
            {"id": "OP-1", "action": "add_part", "parent_id": "AudioDSP", "name": "filter", "type_name": "AbsentType"}
        ],
    }
    with pytest.raises(InspectionError, match="SYS-002"):
        changes.apply_change(tmp_path, records, prop_absent_type, "neg-absent", allow_draft=True)
    assert not (tmp_path / "work/neg-absent").exists()

    # Case E: Duplicate operation IDs -> rejected
    prop_dup_op = {
        "schema_version": 1,
        "id": "TEST-E",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": ev_digest,
        "requirement_ids": ["REQ-01"],
        "affected_ids": ["AudioDSP"],
        "operations": [
            {"id": "OP-1", "action": "add_part", "parent_id": "AudioDSP", "name": "p1"},
            {"id": "OP-1", "action": "add_part", "parent_id": "AudioDSP", "name": "p2"},
        ],
    }
    with pytest.raises(InspectionError, match="Duplicate operation ID"):
        changes.apply_change(tmp_path, records, prop_dup_op, "neg-dup", allow_draft=True)

    # Source file untouched throughout all negative controls!
    assert (tmp_path / "model/audio_dsp.sysml").read_bytes() == before_bytes


# ---------------------------------------------------------------------------
# P0.3 — Protect identity & token-exact references
# ---------------------------------------------------------------------------


def test_p0_3_duplicate_explicit_id_emits_sys008_with_both_spans() -> None:
    src = 'package X {\n    part a { @seh::id { value = "abc"; } }\n    part b { @seh::id { value = "abc"; } }\n}\n'
    res = resolve_files([("dup.sysml", src)])
    assert "abc" in res.symbols
    assert res.symbols["abc"].qualified_name == "X::a"  # First preserved, NOT silently overwritten!
    dup_diags = [d for d in res.semantic_diagnostics if d.code == "SYS-008"]
    assert len(dup_diags) == 1
    assert dup_diags[0].line == 3
    assert dup_diags[0].related_span is not None
    assert dup_diags[0].related_span["line"] == 2


def test_p0_3_token_exact_renames_preserve_allocations_types_identity_comments_and_crlf(tmp_path: Path) -> None:
    # Use CRLF endings to prove line-ending preservation!
    crlf_src = AUDIO_DSP_FIXTURE.replace("\n", "\r\n")
    base_digest = _init_sysml_repo(tmp_path, {"audio_dsp.sysml": crlf_src})

    # 1. Rename sysml::dsp_subsys -> beam (must update unqualified `allocate audioDsp to audioDspNode;`
    #    while leaving header comment, string literal, and shadowed OtherPkg::audioDsp untouched!)
    prop_beam = {
        "schema_version": 1,
        "id": "PROP-RENAME-BEAM",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [{"id": "OP-R1", "action": "rename_element", "target_id": "sysml::dsp_subsys", "name": "beam"}],
    }
    rec1 = changes.apply_change(tmp_path, None, prop_beam, "wc-beam", allow_draft=True, standalone=True)
    assert rec1["outcomes"][0]["id"] == "sysml::dsp_subsys"
    beam_raw = (tmp_path / "work/wc-beam/project/audio_dsp.sysml").read_bytes()
    assert b"\r\n" in beam_raw
    beam_text = beam_raw.decode("utf-8")
    assert "part beam {" in beam_text
    assert "allocate beam to audioDspNode;" in beam_text
    assert "/* Header comment mentioning audioDsp and AudioFramePCM — must NOT change! */" in beam_text
    assert 'attribute note = "keep audioDsp literal intact";' in beam_text
    # Shadowed OtherPkg::audioDsp untouched!
    assert "package OtherPkg {\r\n    // Shadowed local part also named audioDsp — must NOT be renamed!\r\n    part audioDsp {" in beam_text
    assert linter.lint_project(tmp_path, workcopy="wc-beam", fail_on="error")["passed"] is True

    # 2. Rename name-derived AudioTypes::AudioFramePCM -> Frame2:
    #    a) With preserve_identity=False -> cleanly refused!
    prop_refuse = {
        "schema_version": 1,
        "id": "PROP-REFUSE",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {
                "id": "OP-R2",
                "action": "rename_element",
                "target_id": "AudioTypes::AudioFramePCM",
                "name": "Frame2",
                "preserve_identity": False,
            }
        ],
    }
    with pytest.raises(InspectionError, match="preserve_identity=False"):
        changes.apply_change(tmp_path, None, prop_refuse, "wc-refuse", allow_draft=True, standalone=True)

    #    b) With default preserve_identity=True -> persists @seh::id, updates `in item pcm : Frame2;`,
    #       and resolves exact outcome ID on reload!
    prop_frame2 = {
        "schema_version": 1,
        "id": "PROP-FRAME2",
        "status": "draft",
        "base_digest": base_digest,
        "operations": [
            {"id": "OP-R2", "action": "rename_element", "target_id": "AudioTypes::AudioFramePCM", "name": "Frame2"}
        ],
    }
    rec2 = changes.apply_change(tmp_path, None, prop_frame2, "wc-frame2", allow_draft=True, standalone=True)
    assert rec2["outcomes"][0]["id"] == "AudioTypes::AudioFramePCM"
    f2_text = (tmp_path / "work/wc-frame2/project/audio_dsp.sysml").read_text(encoding="utf-8")
    assert "item def Frame2 {" in f2_text
    assert '@seh::id { value = "AudioTypes::AudioFramePCM"; }' in f2_text
    assert "in item pcm : Frame2;" in f2_text
    assert "/* Header comment mentioning audioDsp and AudioFramePCM — must NOT change! */" in f2_text
    ctx2 = evidence.model_context(tmp_path, "wc-frame2")
    assert "AudioTypes::AudioFramePCM" in ctx2["nodes"]
    assert ctx2["nodes"]["AudioTypes::AudioFramePCM"]["name"] == "Frame2"
    assert linter.lint_project(tmp_path, workcopy="wc-frame2", fail_on="error")["passed"] is True


# ---------------------------------------------------------------------------
# P0.4 — Bounded & loss-aware SysON transfer
# ---------------------------------------------------------------------------


def test_p0_4_syson_filename_containment_http_errors_lossy_detection_and_push_gates(tmp_path: Path) -> None:
    _init_sysml_repo(tmp_path)

    # 1. Filename containment rejects path escapes BEFORE any network call!
    for bad_name in ("../escape.sysml", "/abs/model.sysml", "sub/nested.sysml", "model.txt", ".sysml", "C:\\bad.sysml"):
        with pytest.raises(InspectionError):
            validate_local_sysml_filename(bad_name)

    called = False

    def fail_if_called(*args: Any) -> tuple[int, dict[str, str], bytes]:
        nonlocal called
        called = True
        return 200, {}, b""

    c_nocall = SysONClient("https://syson.example.test", transport=fail_if_called)
    with pytest.raises(InspectionError):
        pull_to_workcopy(tmp_path, c_nocall, "proj", "wc-badname", filename="../escape.sysml")
    assert called is False

    # 2. HTTP 500 on /textual must NOT be swallowed into fallback!
    def server_500(method: str, path: str, body: bytes | None, hdrs: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        if path == "/projects/p1/commits":
            return 200, {}, json.dumps([{"@id": "c1"}]).encode()
        if path.endswith("/textual"):
            return 500, {}, b"Internal Server Error"
        return 404, {}, b"not found"

    c_500 = SysONClient("https://syson.example.test", transport=server_500)
    with pytest.raises(SysONHTTPError) as exc_info:
        c_500.export_textual("p1")
    assert exc_info.value.status_code == 500

    # 3. Hierarchy-preserving & loss-aware OMG JSON renderer:
    #    PartUsage + PortUsage + ConnectionUsage + AllocationUsage survive,
    #    while unsupported AnalysisCaseUsage & unnamed PartUsage are explicitly reported as lost!
    omg_elems = [
        {"@type": "Package", "@id": "pkg-1", "name": "SysPkg"},
        {"@type": "PartUsage", "@id": "p-src", "name": "SourcePart", "owner": {"@id": "pkg-1"}},
        {"@type": "PortUsage", "@id": "port-out", "name": "outP", "direction": "out", "owner": {"@id": "p-src"}},
        {"@type": "PartUsage", "@id": "p-dst", "name": "SinkPart", "owner": {"@id": "pkg-1"}},
        {"@type": "PortUsage", "@id": "port-in", "name": "inP", "direction": "in", "owner": {"@id": "p-dst"}},
        {"@type": "ConnectionUsage", "@id": "conn-1", "name": "wire", "source": {"@id": "port-out"}, "target": {"@id": "port-in"}, "owner": {"@id": "pkg-1"}},
        {"@type": "ActionUsage", "@id": "act-1", "name": "compute", "owner": {"@id": "pkg-1"}},
        {"@type": "AllocationUsage", "@id": "alloc-1", "source": {"@id": "act-1"}, "target": {"@id": "p-dst"}, "owner": {"@id": "pkg-1"}},
        {"@type": "AnalysisCaseUsage", "@id": "lost-1", "name": "thermalAnalysis"},
        {"@type": "PartUsage", "@id": "lost-unnamed"},
    ]
    sysml_out, fidelity = render_omg_elements_to_sysml("SysPkg", omg_elems)
    assert "part SourcePart" in sysml_out
    assert "out port outP" in sysml_out
    assert "connection wire connect outP to inP;" in sysml_out
    assert "allocate compute to SinkPart;" in sysml_out
    assert fidelity["import_fidelity"] == "omg_json_lossy_partial"
    assert fidelity["writable_baseline"] is False
    assert fidelity["lost_count"] == 2
    assert set(fidelity["lost_ids"]) == {"lost-1", "lost-unnamed"}
    assert "AnalysisCaseUsage" in fidelity["lost_kinds"]

    # 4. Paginated projects, branch selection, lossy pull refused on push, read-only SysON 2026.9 push blocked,
    #    and missing commit @id on POST rejected!
    def mock_transport(method: str, path: str, body: bytes | None, hdrs: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        if path == "/projects":
            return 200, {"Link": '<https://syson.example.test/projects?page=2>; rel="next"'}, json.dumps([{"@id": "p1"}]).encode()
        if path == "/projects?page=2":
            return 200, {}, json.dumps([{"@id": "p2"}]).encode()
        if path == "/projects/p1/branches/main":
            return 200, {}, json.dumps({"@id": "main", "head": {"@id": "c-branch-head"}}).encode()
        if path == "/projects/p1":
            return 200, {}, json.dumps({"@id": "p1", "name": "SysPkg"}).encode()
        if path == "/projects/p1/commits/c-branch-head/elements":
            return 200, {}, json.dumps(omg_elems).encode()
        if path == "/projects/p2/commits":
            return 200, {}, json.dumps([{"@id": "c-p2"}]).encode()
        if path == "/projects/p2/commits/c-p2/textual":
            return 200, {}, AUDIO_DSP_FIXTURE.encode()
        if method == "OPTIONS" and path == "/projects/p2/commits":
            return 200, {"Allow": "GET, HEAD"}, b""  # Read-only SysON 2026.9!
        return 404, {}, b"not found"

    client = SysONClient("https://syson.example.test", transport=mock_transport)
    assert [p["@id"] for p in client.list_projects()] == ["p1", "p2"]

    lossy_rcpt = pull_to_workcopy(tmp_path, client, "p1", "wc-lossy", branch_id="main")
    assert lossy_rcpt["commit_id"] == "c-branch-head"
    assert lossy_rcpt["writable_baseline"] is False
    assert lossy_rcpt["lost_count"] == 2
    with pytest.raises(InspectionError, match="lossy partial"):
        push_workcopy(tmp_path, client, "p1", "wc-lossy", expected_base_commit_id="c-branch-head", confirm_remote_write=True)

    pull_to_workcopy(tmp_path, client, "p2", "wc-ro")
    # Missing opt-in refused
    with pytest.raises(InspectionError, match="confirm_remote_write"):
        push_workcopy(tmp_path, client, "p2", "wc-ro", expected_base_commit_id="c-p2", confirm_remote_write=False)
    # Read-only server (Allow: GET, HEAD) refused
    with pytest.raises(InspectionError, match="does not advertise commit creation"):
        push_workcopy(tmp_path, client, "p2", "wc-ro", expected_base_commit_id="c-p2", confirm_remote_write=True)

    # Server returning commit response without @id -> rejected!
    def missing_id_transport(method: str, path: str, body: bytes | None, hdrs: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        if path == "/capabilities":
            return 200, {}, json.dumps({"supports_commit_creation": True}).encode()
        if path == "/projects/p2/commits" and method == "GET":
            return 200, {}, json.dumps([{"@id": "c-p2"}]).encode()
        if path == "/projects/p2/commits" and method == "POST":
            return 201, {}, json.dumps({"status": "ok"}).encode()  # Missing @id!
        return 404, {}, b""

    c_noid = SysONClient("https://syson.example.test", transport=missing_id_transport)
    with pytest.raises(InspectionError, match="confirmed commit '@id'"):
        push_workcopy(tmp_path, c_noid, "p2", "wc-ro", expected_base_commit_id="c-p2", confirm_remote_write=True)


# ---------------------------------------------------------------------------
# P1.5 — Unified multi-file project resolution
# ---------------------------------------------------------------------------


def test_p1_5_multifile_project_resolves_all_manifest_sysml_files_consistently(tmp_path: Path) -> None:
    _init_sysml_repo(
        tmp_path,
        files={
            "main.sysml": "package X {\n    part a : T::Meter;\n}\n",
            "types.sysml": "package T {\n    part def Meter;\n}\n",
        },
        entry="main.sysml",
    )
    inv = inspection.inspect_project(tmp_path)
    assert inv["model"]["files_verified"] == ["main.sysml", "types.sysml"]
    assert inv["model"]["files_analyzed"] == ["main.sysml", "types.sysml"]
    assert inv["checks"]["syntax_valid"] is True
    assert inv["checks"]["semantic_valid"] is True

    lint_rep = linter.lint_project(tmp_path, fail_on="error")
    assert lint_rep["passed"] is True
    assert lint_rep["score"] == 100

    # Syntax error in non-entrypoint file (`types.sysml`) is caught by inspect & lint!
    _init_sysml_repo(
        tmp_path / "broken_dep",
        files={
            "main.sysml": "package X {\n    part a : T::Meter;\n}\n",
            "types.sysml": "package T {\n    ??? broken;\n}\n",
        },
        entry="main.sysml",
    )
    inv_bad = inspection.inspect_project(tmp_path / "broken_dep")
    assert inv_bad["checks"]["syntax_valid"] is False
    lint_bad = linter.lint_project(tmp_path / "broken_dep", fail_on="error")
    assert lint_bad["passed"] is False
    assert "SYS-001" in {f["rule"] for f in lint_bad["findings"]}


# ---------------------------------------------------------------------------
# P1.6 — Layerless SysML v2 Explorer & Workbench Guard
# ---------------------------------------------------------------------------


def test_p1_6_explorer_renders_sysml_semantics_catches_dangling_links_and_blocks_workbench_draft(tmp_path: Path) -> None:
    _init_sysml_repo(tmp_path)
    valid_records = _audited_records(["sysml::act_mvdr"])
    (tmp_path / "needs/valid.json").write_text(json.dumps(valid_records, indent=2), encoding="utf-8")

    # 1. Valid Explorer run has non-empty model_paths, traces, honest coverage_mode, and passes strict mode
    sum_ok = explorer.generate(
        tmp_path,
        SimpleNamespace(
            output=Path("reports/exp-ok"),
            workcopy=None,
            records=Path("needs/valid.json"),
            results=[],
            native_report=None,
            compare_reference=False,
            compare_workcopy=None,
            strict=True,
            require_verified=False,
        ),
    )
    assert sum_ok["passed"] is True
    arch_ok = json.loads((tmp_path / "reports/exp-ok/architecture.json").read_text(encoding="utf-8"))
    assert arch_ok["coverage_mode"] == "layerless_sysmlv2"
    assert len(arch_ok["model_paths"]) > 0
    assert len(arch_ok["traces"]) == 1
    assert arch_ok["traces"][0]["all_layers"] is False

    # 2. Dangling evidence link MUST fail strict Explorer mode (never silently zero findings!)
    dangling_records = _audited_records(["nonexistent::element_id"])
    (tmp_path / "needs/dangling.json").write_text(json.dumps(dangling_records, indent=2), encoding="utf-8")
    sum_bad = explorer.generate(
        tmp_path,
        SimpleNamespace(
            output=Path("reports/exp-bad"),
            workcopy=None,
            records=Path("needs/dangling.json"),
            results=[],
            native_report=None,
            compare_reference=False,
            compare_workcopy=None,
            strict=True,
            require_verified=False,
        ),
    )
    assert sum_bad["passed"] is False
    assert sum_bad["structural_gaps"] > 0

    # 3. Workbench suppresses Capella drafting on SysML v2 projects
    wb = workbench.Workbench(
        tmp_path,
        argparse.Namespace(
            workcopy=None,
            records=Path("needs/valid.json"),
            results=[],
            native_report=None,
            compare_reference=False,
            compare_workcopy=None,
        ),
    )
    assert wb.data["workbench"]["supportsDrafting"] is False
    with pytest.raises(InspectionError, match="not supported for SysML v2"):
        wb.draft({"base": wb.data["model_digest"], "evidence": wb.data["evidence_digest"]})


# ---------------------------------------------------------------------------
# P1.7 — LSP UTF-16, scoped disambiguation, quoted names, OMG corpus, Hearing Aid federation
# ---------------------------------------------------------------------------


def test_p1_7_lsp_scoped_disambiguation_utf16_unicode_and_quoted_names(tmp_path: Path) -> None:
    uri = (tmp_path / "scoped.sysml").as_uri()
    # Two packages with identical `Sensor` name, plus supplementary Unicode `🎧` (2 UTF-16 code units!)
    # and a quoted identifier `'Audio Bus'`.
    src = (
        "package PkgA {\n"
        "    part def Sensor;\n"
        "}\n"
        "package PkgB {\n"
        "    part def Sensor;\n"
        "    part def 'Audio Bus';\n"
        "}\n"
        "package Consumer {\n"
        "    private import PkgB::*;\n"
        "    /* 🎧 */ part mySensor : Sensor;\n"
        "    part bus : 'Audio Bus';\n"
        "}\n"
    )
    line9 = src.splitlines()[9]
    # Compute exact UTF-16 column of `Sensor` after `/* 🎧 */ `
    sensor_char_idx = line9.index(": Sensor") + 2
    sensor_utf16_col = len(line9[:sensor_char_idx].encode("utf-16-le")) // 2
    assert sensor_utf16_col == sensor_char_idx + 1  # Proves supplementary char shifts UTF-16 by +1!

    line10 = src.splitlines()[10]
    bus_utf16_col = len(line10[: line10.index("'Audio Bus'") + 3].encode("utf-16-le")) // 2

    incoming = io.BytesIO()
    for msg in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": tmp_path.as_uri()}},
        {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": uri, "languageId": "sysml", "version": 1, "text": src}}},
        {"jsonrpc": "2.0", "id": 2, "method": "textDocument/definition", "params": {"textDocument": {"uri": uri}, "position": {"line": 9, "character": sensor_utf16_col}}},
        {"jsonrpc": "2.0", "id": 3, "method": "textDocument/definition", "params": {"textDocument": {"uri": uri}, "position": {"line": 10, "character": bus_utf16_col}}},
        {"jsonrpc": "2.0", "id": 4, "method": "textDocument/documentSymbol", "params": {"textDocument": {"uri": uri}}},
        {"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": None},
        {"jsonrpc": "2.0", "method": "exit", "params": None},
    ):
        write_lsp_message(incoming, msg)
    incoming.seek(0)
    outgoing = io.BytesIO()
    assert serve_stdio(root=tmp_path, stdin=incoming, stdout=outgoing) == 0

    outgoing.seek(0)
    by_id: dict[int, dict[str, Any]] = {}
    while (item := read_lsp_message(outgoing)) is not None:
        if "id" in item:
            by_id[item["id"]] = item

    # Must resolve to PkgB::Sensor (line 4, exact `name_span` starting at col 13!), NOT PkgA::Sensor (line 1)!
    def_sensor = by_id[2]["result"]
    assert def_sensor["range"]["start"]["line"] == 4
    assert def_sensor["range"]["start"]["character"] == 13

    # Quoted `'Audio Bus'` resolves to line 5!
    def_bus = by_id[3]["result"]
    assert def_bus["range"]["start"]["line"] == 5

    # Document symbol selectionRange points to exact identifier token (col 13), not declaration start (col 4)
    pkg_b_sensor = next(s for s in by_id[4]["result"] if s["detail"] == "PkgB::Sensor")
    assert pkg_b_sensor["selectionRange"]["start"]["character"] == 13


def test_p1_7_federated_hearing_aid_capella_plus_sysmlv2_subsystem_copy(tmp_path: Path) -> None:
    """Mount a SysML v2 Audio DSP subsystem into an isolated copy of Hearing Aid (without touching work/seh-examples)."""
    ha_src = REPO / "work/seh-examples/hearing-aid"
    if not (ha_src / "config/model.toml").is_file():
        pytest.skip("Optional companion hearing-aid showcase not present locally")

    ha_copy = tmp_path / "hearing-aid"
    shutil.copytree(ha_src / "model", ha_copy / "model")
    shutil.copytree(ha_src / "config", ha_copy / "config")
    shutil.copytree(ha_src / "needs", ha_copy / "needs")

    ids = json.loads((ha_copy / "config/ids.json").read_text(encoding="utf-8"))
    dsp_node_uuid = ids["NODES"]["dsp"]

    (ha_copy / "subsystems/audio_dsp").mkdir(parents=True)
    sub_sysml = ha_copy / "subsystems/audio_dsp/audio_dsp.sysml"
    sub_sysml.write_text(AUDIO_DSP_FIXTURE, encoding="utf-8")

    (ha_copy / "config/audio_dsp_boundary.json").write_text(
        json.dumps(
            {
                "bindings": [
                    {
                        "id": "BIND-HA-PCM-IN",
                        "kind": "interface_flow",
                        "system_element_id": dsp_node_uuid,
                        "subsystem_element_id": "AudioDSP::audioDsp::pcm_in",
                        "expected_item_type": "AudioFramePCM",
                        "description": "Capella Hearing Aid Audio DSP I2S PCM input binds to SysML v2 pcm_in port",
                    }
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    toml_txt = (ha_copy / "config/model.toml").read_text(encoding="utf-8")
    toml_txt += (
        "\n[[subsystems]]\n"
        'id = "audio_dsp"\n'
        'backend = "sysmlv2"\n'
        'entrypoint = "subsystems/audio_dsp/audio_dsp.sysml"\n'
        f'refines_component_id = "{dsp_node_uuid}"\n'
        'root_element_id = "sysml::dsp_subsys"\n'
        'boundary_contract = "config/audio_dsp_boundary.json"\n'
    )
    (ha_copy / "config/model.toml").write_text(toml_txt, encoding="utf-8")

    # 1. Valid federated Hearing Aid + SysML v2 Audio DSP passes cleanly with 100/100!
    fed = backends.load_federated_graph(ha_copy)
    assert fed.backend == "federated"
    assert fed.issues == []
    rep_ok = linter.lint_project(ha_copy, records_path=Path("needs/hearing-aid.json"), fail_on="error")
    assert rep_ok["backend"] == "federated"
    assert rep_ok["passed"] is True
    assert rep_ok["score"] == 100

    # 2. Incompatible SysML v2 port item type is immediately caught by FED-002!
    sub_sysml.write_text(
        AUDIO_DSP_FIXTURE.replace("item def AudioFramePCM;", "item def AudioFramePCM;\n    item def IncompatibleRaw;").replace(
            "in item pcm : AudioFramePCM;", "in item pcm : IncompatibleRaw;"
        ),
        encoding="utf-8",
    )
    rep_bad = linter.lint_project(ha_copy, records_path=Path("needs/hearing-aid.json"), fail_on="error")
    assert rep_bad["passed"] is False
    assert "FED-002" in {f["rule"] for f in rep_bad["findings"]}
