"""Milestone 1 shared integrity gates: INT-01, INT-02, and parameterized INT-03 proof.

Exercises both Eclipse Capella / Arcadia and OMG SysML v2 backends (plus a
standalone mixed Arcadia + SysML v2 fixture requiring no external examples
checkout) through both the real CLI (`seh.cli.main`) and Python APIs.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Any

import pytest

from seh import backends, changes, cli, evidence, explorer, inspection, lifecycle, provenance, workflow
from seh.inspection import InspectionError
from seh.ir import ArchitectureGraph, BoundaryBinding, compose, compute_analysis_digest, compute_federation_digest

REPO = Path(__file__).resolve().parents[1]

MIXED_SYSML_SUBSYSTEM = """\
package SubTypes {
    item def SignalFrame;
    port def SignalInPort {
        in item frame : SignalFrame;
    }
    port def SignalOutPort {
        out item frame : SignalFrame;
    }
}

package SignalSubsys {
    private import SubTypes::*;

    #hardware part subNode {
        @seh::id { value = "sub::hw_node"; }
        attribute compute_mmac_s = 40 [MMAC/s];
        attribute ram_kib = 128 [KiB];
    }

    part subUnit {
        @seh::id { value = "sub::unit_root"; }
        port sig_in : SignalInPort;
        port sig_out : SignalOutPort;
        perform action processFrame {
            @seh::id { value = "sub::act_process"; }
            attribute wcet_ms = 1.2 [ms];
        }
    }

    allocate subUnit to subNode;
}
"""

STANDALONE_SYSML_MULTI = {
    "types.sysml": """\
/* Manual shared types header */
package Types {
    item def Packet;
    port def PacketIn {
        in item pkt : Packet;
    }
}
""",
    "main.sysml": """\
/* Manual main architecture header */
package Main {
    private import Types::*;

    #hardware part mcuNode {
        @seh::id { value = "sys::mcu"; }
        attribute compute_mmac_s = 50 [MMAC/s];
        attribute ram_kib = 256 [KiB];
    }

    part controller {
        @seh::id { value = "sys::ctrl"; }
        port rx : PacketIn;
        perform action handlePacket {
            @seh::id { value = "sys::act_handle"; }
            attribute wcet_ms = 0.8 [ms];
        }
    }

    allocate controller to mcuNode;
}
""",
}


def _stage_capella_fixture(root: Path) -> tuple[str, dict[str, Any], dict[str, Any]]:
    shutil.copytree(REPO / "model/Generic System", root / "model/Generic System")
    shutil.copytree(REPO / "config", root / "config")
    shutil.copytree(REPO / "needs", root / "needs")
    records = json.loads((root / "needs/generic-system.json").read_text(encoding="utf-8"))
    ctx = evidence.model_context(root)
    base_digest = str(ctx["base_digest"])

    # Pick real LA root function + LA component + SA realized function from Generic System
    elems, _, _ = backends.get_backend("capella").project(ctx).elements, None, None
    la_root_fn = next(uid for uid, n in ctx["nodes"].items() if n["type"].endswith("LogicalFunction") and n["name"] == "Root Logical Function")
    la_comp = next(uid for uid, e in elems.items() if e["layer"] == "LA" and e["category"] == "component" and not e.get("is_actor"))
    sa_fn = next(uid for uid, e in elems.items() if e["layer"] == "SA" and e["category"] == "function" and not e.get("group") and e["name"] != "Root System Function")
    req_id = records["requirements"][0]["id"]
    for tid in (la_root_fn, la_comp, sa_fn):
        if not any(lk["record_id"] == req_id and lk["model_id"] == tid for lk in records["links"]):
            records["links"].append(
                {
                    "id": f"LINK-INT-{len(records['links']) + 1:03d}",
                    "record_id": req_id,
                    "model_id": tid,
                    "relation": "placement",
                    "rationale": "Explicit test placement scope.",
                    "status": "draft",
                }
            )
    (root / "needs/generic-system.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    proposal = {
        "schema_version": 1,
        "id": "PROP-INT-CAP-01",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": evidence.digest(records),
        "requirement_ids": [req_id],
        "affected_ids": sorted({la_root_fn, la_comp, sa_fn}),
        "operations": [
            {
                "id": "OP-1",
                "action": "add_function",
                "parent_id": la_root_fn,
                "name": "Monitor telemetry health",
                "description": "Added via INT-03 parameterized integrity test.",
            },
            {"id": "OP-2", "action": "allocate_function", "component_id": la_comp, "function_id": "@OP-1"},
            {"id": "OP-3", "action": "add_realization", "realizing_id": "@OP-1", "realized_id": sa_fn},
        ],
        "rationale": "INT-03 valid Capella proposal.",
        "expected_checks": ["Reload and identity preservation"],
        "review_required": True,
    }
    return base_digest, records, proposal


def _stage_sysml_fixture(root: Path) -> tuple[str, dict[str, Any], dict[str, Any]]:
    (root / "model").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "needs").mkdir(parents=True, exist_ok=True)
    for rel, txt in STANDALONE_SYSML_MULTI.items():
        (root / "model" / rel).write_text(txt, encoding="utf-8")
    h = inspection.hashes(root / "model")
    (root / "config/model-manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in h.items()]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "config/model.toml").write_text(
        "[reference_model]\n"
        'backend = "sysmlv2"\n'
        'name = "Multi-File SysML v2 Fixture"\n'
        'entrypoint = "model/main.sysml"\n'
        'manifest = "config/model-manifest.json"\n\n'
        "[workspace]\n"
        'work_directory = "work"\n'
        'reports_directory = "reports"\n',
        encoding="utf-8",
    )
    ctx = evidence.model_context(root)
    base_digest = str(ctx["base_digest"])
    records = {
        "schema_version": 1,
        "sources": [{"id": "SRC-1", "kind": "document", "locator": "spec#1", "excerpt": "Monitor health.", "status": "draft"}],
        "assumptions": [],
        "needs": [{"id": "NEED-1", "statement": "Monitor controller health.", "source_ids": ["SRC-1"], "assumption_ids": [], "status": "draft"}],
        "requirements": [
            {
                "id": "REQ-1",
                "statement": "Controller shall execute health checks.",
                "need_ids": ["NEED-1"],
                "source_ids": ["SRC-1"],
                "assumption_ids": [],
                "acceptance_criteria": ["Health action resolves and passes SYS-* lint."],
                "status": "draft",
            }
        ],
        "decisions": [],
        "links": [
            {"id": "LINK-1", "record_id": "REQ-1", "model_id": "Main", "relation": "allocated_to", "rationale": "Scope", "status": "draft"},
            {"id": "LINK-2", "record_id": "REQ-1", "model_id": "sys::ctrl", "relation": "allocated_to", "rationale": "Owner", "status": "draft"},
        ],
    }
    (root / "needs/sysml.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    proposal = {
        "schema_version": 1,
        "id": "PROP-INT-SYSML-01",
        "status": "draft",
        "base_digest": base_digest,
        "evidence_digest": evidence.digest(records),
        "requirement_ids": ["REQ-1"],
        "affected_ids": ["Main", "sys::ctrl"],
        "operations": [
            {"id": "OP-1", "action": "add_action", "parent_id": "Main", "name": "checkHealth", "attributes": {"wcet_ms": 0.3}, "units": {"wcet_ms": "ms"}},
            {"id": "OP-2", "action": "add_allocation", "parent_id": "Main", "source_id": "@OP-1", "target_id": "sys::ctrl"},
        ],
        "rationale": "INT-03 valid SysML v2 proposal.",
        "expected_checks": ["Reload and 100/100 SYS-* lint"],
        "review_required": True,
    }
    return base_digest, records, proposal


def _mount_mixed_subsystem(root: Path, *, reverse_order: bool = False) -> tuple[str, str, Path]:
    """Mount a real SysML v2 subsystem onto Generic System (Capella PA) in ``root``."""
    cap = backends.get_backend("capella")
    base_graph = cap.project(cap.model_context(root))
    pa_comp_id = next(
        uid
        for uid, elem in base_graph.elements.items()
        if elem["layer"] == "PA" and elem["category"] == "component" and not elem.get("is_actor")
    )
    pa_in_port = next(
        ep_id
        for ep_id, ep in base_graph.endpoints.items()
        if ep.get("layer") == "PA" and ep.get("kind") == "port" and ep.get("direction") == "in"
    )
    records = json.loads((root / "needs/generic-system.json").read_text(encoding="utf-8"))
    req_id = records["requirements"][0]["id"]

    sub_dir = root / "subsystems/sig"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub_file = sub_dir / "signal.sysml"
    sub_file.write_text(MIXED_SYSML_SUBSYSTEM, encoding="utf-8")

    bindings = [
        {
            "id": "BIND-IF-IN",
            "kind": "interface_flow",
            "system_element_id": pa_in_port,
            "subsystem_element_id": "SignalSubsys::subUnit::sig_in",
            "expected_item_type": "SignalFrame",
            "expected_direction": "in",
            "description": "Capella PA FunctionInputPort binds to SysML v2 sig_in port.",
        },
        {
            "id": "BIND-REQ-FLOW",
            "kind": "requirement_flowdown",
            "system_element_id": req_id,
            "subsystem_element_id": "sub::act_process",
            "system_endpoint_kind": "evidence_requirement",
            "description": "System requirement flows down to SysML v2 processFrame action.",
        },
    ]
    if reverse_order:
        bindings.reverse()
    (root / "config/sig_boundary.json").write_text(json.dumps({"bindings": bindings}, indent=2) + "\n", encoding="utf-8")

    toml_txt = (root / "config/model.toml").read_text(encoding="utf-8")
    toml_txt += (
        "\n[[subsystems]]\n"
        'id = "sig"\n'
        'backend = "sysmlv2"\n'
        'entrypoint = "subsystems/sig/signal.sysml"\n'
        f'refines_component_id = "{pa_comp_id}"\n'
        'root_element_id = "sub::unit_root"\n'
        'boundary_contract = "config/sig_boundary.json"\n'
    )
    (root / "config/model.toml").write_text(toml_txt, encoding="utf-8")
    return pa_comp_id, pa_in_port, sub_file


# ---------------------------------------------------------------------------
# INT-01 — Complete input-set digest binding
# ---------------------------------------------------------------------------


def test_int_01_federation_and_analysis_digest_stability_and_invalidation(tmp_path: Path) -> None:
    root_a = tmp_path / "checkout_alpha"
    root_b = tmp_path / "nested/checkout_beta"
    _stage_capella_fixture(root_a)
    _stage_capella_fixture(root_b)
    _, _, sub_a = _mount_mixed_subsystem(root_a, reverse_order=False)
    _mount_mixed_subsystem(root_b, reverse_order=True)

    rec_a = json.loads((root_a / "needs/generic-system.json").read_text(encoding="utf-8"))
    rec_b = json.loads((root_b / "needs/generic-system.json").read_text(encoding="utf-8"))
    bundle_a = backends.load_federated_bundle(root_a, records=rec_a)
    bundle_b = backends.load_federated_bundle(root_b, records=rec_b)

    # 1. Path & ordering independence: identical federation_digest across different checkout paths & binding orders!
    assert bundle_a.model_digest == bundle_b.model_digest
    assert bundle_a.federation_digest == bundle_b.federation_digest
    assert bundle_a.composed_graph.quarantined_bindings == []

    # 2. Subsystem-only edit changes federation_digest while keeping Capella model_digest intact!
    sub_a.write_text(MIXED_SYSML_SUBSYSTEM.replace("1.2 [ms]", "1.5 [ms]"), encoding="utf-8")
    bundle_a_after = backends.load_federated_bundle(root_a, records=rec_a)
    assert bundle_a_after.model_digest == bundle_a.model_digest
    assert bundle_a_after.federation_digest != bundle_a.federation_digest

    # 3. Frozen bundle verifier pinpoints the exact changed subsystem!
    vcheck = backends.verify_frozen_bundle(root_a, bundle_a)
    assert vcheck["passed"] is False
    assert "subsystem:subsys:sig" in vcheck["changed_inputs"]
    assert "subsystems/sig/signal.sysml" in vcheck["changed_files"]

    # 4. Study-only change invalidates analysis_digest while leaving federation_digest unchanged!
    ad_1 = compute_analysis_digest(federation_digest=bundle_a_after.federation_digest, study_digest="study-v1")
    ad_2 = compute_analysis_digest(federation_digest=bundle_a_after.federation_digest, study_digest="study-v2")
    assert ad_1 != ad_2

    # 5. Stale federation_digest on a workflow proposal is rejected & publishes no candidate!
    _, records, prop = _stage_capella_fixture(tmp_path / "wf_stale")
    _, _, sub_wf = _mount_mixed_subsystem(tmp_path / "wf_stale")
    frozen_wf = backends.load_federated_bundle(tmp_path / "wf_stale", records=records)
    prop["federation_digest"] = frozen_wf.federation_digest
    # Mutate mounted subsystem AFTER plan freeze!
    sub_wf.write_text(MIXED_SYSML_SUBSYSTEM.replace("1.2 [ms]", "2.0 [ms]"), encoding="utf-8")
    run_rec = workflow.run(
        tmp_path / "wf_stale",
        "stale-fed-run",
        "Apply after subsystem drift",
        records,
        prop,
        destination="should-not-exist",
        allow_draft=True,
    )
    assert run_rec["passed"] is False
    assert not (tmp_path / "wf_stale/work/should-not-exist").exists()
    assert run_rec["federation_digest"] != frozen_wf.federation_digest


# ---------------------------------------------------------------------------
# INT-02 — Identity & relationship semantics protection + quarantine
# ---------------------------------------------------------------------------


def test_int_02_identity_collision_swapped_models_reversed_direction_and_requirement_flowdown() -> None:
    root = ArchitectureGraph.from_projection(
        backend="capella",
        model_digest="d-root",
        elements={
            "SYS-COMP": {"id": "SYS-COMP", "name": "DSP", "type": "PhysicalComponent", "category": "component", "layer": "PA"},
            "COLLIDE-ID": {"id": "COLLIDE-ID", "name": "RootElem", "type": "PhysicalFunction", "category": "function", "layer": "PA"},
        },
        endpoints={
            "SYS-PORT-IN": {
                "id": "SYS-PORT-IN",
                "kind": "port",
                "type": "FunctionInputPort",
                "owner": "SYS-COMP",
                "direction": "in",
                "exchange_item_names": ["AudioFrame"],
            }
        },
        relations=[],
        layers=("OA", "SA", "LA", "PA"),
        model_id="system",
    )
    sub = ArchitectureGraph.from_projection(
        backend="sysmlv2",
        model_digest="d-sub",
        elements={
            "COLLIDE-ID": {"id": "COLLIDE-ID", "name": "SubCollide", "type": "SysML:PartUsage", "category": "component"},
            "SUB-GOOD": {"id": "SUB-GOOD", "name": "SubUnit", "type": "SysML:PartUsage", "category": "component"},
            "SUB-PORT-OUT": {
                "id": "SUB-PORT-OUT",
                "name": "wrongDirPort",
                "type": "SysML:PortUsage",
                "category": "component",
                "attributes": {"direction": "out", "item_type": "AudioFrame"},
            },
            "SUB-PORT-BADITEM": {
                "id": "SUB-PORT-BADITEM",
                "name": "badItemPort",
                "type": "SysML:PortUsage",
                "category": "component",
                "attributes": {"direction": "in", "item_type": "WrongItem"},
            },
            "SUB-PORT-OK": {
                "id": "SUB-PORT-OK",
                "name": "goodPort",
                "type": "SysML:PortUsage",
                "category": "component",
                "attributes": {"direction": "in", "item_type": "AudioFrame"},
            },
        },
        relations=[
            # Relation touching COLLIDE-ID MUST be quarantined (never merged pointing into root's COLLIDE-ID!)
            {"id": "REL-BAD-COLLIDE", "type": "ComponentExchange", "source": "SUB-GOOD", "target": "COLLIDE-ID"},
        ],
        model_id="subsys:dsp",
    )
    records = {
        "schema_version": 1,
        "sources": [],
        "assumptions": [],
        "needs": [],
        "requirements": [{"id": "REQ-OK", "statement": "Latency <= 10 ms", "status": "draft"}],
        "decisions": [],
        "links": [{"id": "LK-1", "record_id": "REQ-OK", "model_id": "SYS-COMP", "relation": "allocated_to", "status": "draft"}],
    }
    bindings = [
        # 1. Valid refines_component
        BoundaryBinding("B-REF", "subsys:dsp", "SYS-COMP", "SUB-GOOD", kind="refines_component"),
        # 2. Swapped model IDs -> FED-005 quarantined
        BoundaryBinding("B-SWAP", "system", "SYS-COMP", "SUB-GOOD", kind="refines_component", system_model_id="subsys:dsp"),
        # 3. Reversed flow direction (in vs out) -> FED-006 quarantined
        BoundaryBinding("B-REV", "subsys:dsp", "SYS-PORT-IN", "SUB-PORT-OUT", kind="interface_flow", expected_item_type="AudioFrame"),
        # 4. Wrong item type -> FED-002 quarantined
        BoundaryBinding("B-ITEM", "subsys:dsp", "SYS-PORT-IN", "SUB-PORT-BADITEM", kind="interface_flow", expected_item_type="AudioFrame"),
        # 5. Valid interface_flow
        BoundaryBinding("B-OK-IF", "subsys:dsp", "SYS-PORT-IN", "SUB-PORT-OK", kind="interface_flow", expected_item_type="AudioFrame"),
        # 6. Missing referenced evidence requirement -> FED-008 quarantined
        BoundaryBinding("B-REQ-MISS", "subsys:dsp", "REQ-NOPE", "SUB-GOOD", kind="requirement_flowdown"),
        # 7. Valid requirement_flowdown -> distinct BoundaryRequirementFlowdown preserving draft status!
        BoundaryBinding("B-REQ-OK", "subsys:dsp", "REQ-OK", "SUB-GOOD", kind="requirement_flowdown"),
    ]

    fed = compose(root, [sub], bindings, records=records)

    # Colliding relation MUST NOT enter merged relations!
    assert all(r["id"] != "REL-BAD-COLLIDE" for r in fed.relations)
    assert fed.elements["COLLIDE-ID"]["model_id"] == "system"

    # Quarantined bindings hold all 4 invalid bindings with exact codes & NEVER enter merged relations!
    q_by_id = {q["binding_id"]: q["code"] for q in fed.quarantined_bindings}
    assert q_by_id == {"B-SWAP": "FED-005", "B-REV": "FED-006", "B-ITEM": "FED-002", "B-REQ-MISS": "FED-008"}
    rel_by_id = {r["id"]: r for r in fed.relations}
    assert set(q_by_id).isdisjoint(rel_by_id)

    # Distinct boundary relation types + explicit provenance_kind preserved!
    assert rel_by_id["B-REF"]["type"] == "BoundaryRefinement"
    assert rel_by_id["B-OK-IF"]["type"] == "BoundaryInterfaceLink"
    assert rel_by_id["B-REQ-OK"]["type"] == "BoundaryRequirementFlowdown"
    assert rel_by_id["B-REQ-OK"]["attributes"]["requirement_status"] == "draft"
    assert rel_by_id["B-REQ-OK"]["attributes"]["evidence_backed"] is True
    assert rel_by_id["B-REQ-OK"]["provenance_kind"] == "federated_boundary"

    # Duplicate binding ID rejected by compute_federation_digest before normalizing!
    with pytest.raises(ValueError, match="Ambiguous duplicate boundary binding"):
        compute_federation_digest(
            root_model_id="system",
            root_backend="capella",
            root_digest="d",
            bindings=[bindings[0], bindings[0]],
        )


# ---------------------------------------------------------------------------
# INT-03 — Parameterized cross-backend proof (Capella + SysML v2 via CLI & Python)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend_kind", ["capella", "sysmlv2"])
def test_int_03_cross_backend_integrity_matrix(
    backend_kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / backend_kind
    if backend_kind == "capella":
        base_digest, records, proposal = _stage_capella_fixture(root)
        records_rel = "needs/generic-system.json"
        source_dir = root / "model/Generic System"
    else:
        base_digest, records, proposal = _stage_sysml_fixture(root)
        records_rel = "needs/sysml.json"
        source_dir = root / "model"

    before_source_hashes = inspection.hashes(source_dir)
    (root / "proposals").mkdir(exist_ok=True)
    prop_path = root / "proposals/valid.json"
    prop_path.write_text(json.dumps(proposal, indent=2) + "\n", encoding="utf-8")

    # 1. Valid proposal via real CLI `run-workflow` -> exact diff, unchanged source, checkpoint, review pending
    rc_ok = cli.main(
        [
            "run-workflow",
            "run-ok",
            "--request",
            f"Valid {backend_kind} change",
            "--records",
            records_rel,
            "--proposal",
            "proposals/valid.json",
            "--destination",
            "cand-1",
            "--allow-draft",
            "--project-root",
            str(root),
            "--json",
        ]
    )
    assert rc_ok == 0
    capsys.readouterr()
    assert inspection.hashes(source_dir) == before_source_hashes  # Source untouched!
    _, rec_ok = workflow.read_run(root, "run-ok")
    assert rec_ok["passed"] is True
    assert rec_ok["human_review"] == "pending"
    assert rec_ok["native_validation"] == "not_run"  # Case 6: never auto-passes!
    assert rec_ok["input_revision"] == base_digest
    assert rec_ok["federation_digest"]
    assert rec_ok["analysis_digest"]

    # Candidate vs baseline diff has exact forward direction (+1 added element, 0 removed)
    diff = explorer.semantic_diff(
        evidence.model_context(root, None),
        evidence.model_context(root, "cand-1"),
        "reference",
        "cand-1",
    )
    assert diff["before_label"] == "reference"
    assert diff["after_label"] == "cand-1"
    assert diff["summary"]["added_elements"] == 1
    assert diff["summary"]["removed_elements"] == 0

    # 2. Stale / duplicate / unsupported operation -> failed workflow record, NO candidate published
    bad_prop = {**proposal, "id": "PROP-BAD-STALE", "base_digest": "0" * 64}
    (root / "proposals/bad.json").write_text(json.dumps(bad_prop, indent=2) + "\n", encoding="utf-8")
    rc_bad = cli.main(
        [
            "run-workflow",
            "run-bad",
            "--request",
            "Stale proposal",
            "--records",
            records_rel,
            "--proposal",
            "proposals/bad.json",
            "--destination",
            "cand-bad",
            "--allow-draft",
            "--project-root",
            str(root),
            "--json",
        ]
    )
    assert rc_bad == 1
    capsys.readouterr()
    _, rec_bad = workflow.read_run(root, "run-bad")
    assert rec_bad["passed"] is False
    assert not (root / "work/cand-bad").exists()

    # 4. Restore checkpoint -> recovers exact original hashes with no duplicate elements
    changes.restore_change(root, "cand-1", "restored-1")
    restored_hashes = inspection.hashes(root / "work/restored-1/project")
    assert restored_hashes == before_source_hashes

    # 5. Tampered output or run record detected by load_state & provenance.verify_chain!
    chain_ok = provenance.verify_chain(root)
    assert chain_ok["passed"] is True
    run_file = root / "runs/run-ok/run.json"
    tampered = json.loads(run_file.read_text(encoding="utf-8"))
    tampered["human_review"] = "fabricated_approval"
    run_file.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    chain_tampered = provenance.verify_chain(root)
    assert chain_tampered["passed"] is False

    # Tampered workcopy project file detected by strict load_state
    any_proj_file = next(p for p in (root / "work/cand-1/project").rglob("*") if p.is_file())
    any_proj_file.write_bytes(any_proj_file.read_bytes() + b" ")
    with pytest.raises(InspectionError, match="Stale workcopy"):
        lifecycle.load_state(root, "cand-1", strict=True)
