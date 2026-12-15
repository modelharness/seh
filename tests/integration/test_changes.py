import copy
import json
from pathlib import Path
import shutil

import pytest

from seh import changes, evidence
from seh.inspection import InspectionError, element_xtype, hashes
from seh.lifecycle import library_warnings
import capellambse

ROOT = Path(__file__).resolve().parents[2]
TARGET = "98b79e49-c14f-4d87-ae36-08eaf0be94b1"


@pytest.fixture(scope="module")
def environment(tmp_path_factory):
    root = tmp_path_factory.mktemp("changes")
    shutil.copytree(ROOT / "config", root / "config")
    shutil.copytree(ROOT / "model", root / "model")
    records = json.loads((ROOT / "needs/generic-system.json").read_text())
    context = evidence.model_context(root)
    return root, records, context


def draft(records, context, identity="PROP-TEST"):
    return evidence.propose(records, context, "REQ-001", TARGET, "Test Feedback", "Draft function", identity)


def test_apply_retry_restore_and_reference_preservation(environment):
    root, records, context = environment
    before = hashes(root / "model")
    proposal = draft(records, context)
    result = changes.apply_change(root, records, proposal, "result", allow_draft=True)
    assert result["checks"]["existing_elements_preserved"]
    assert len(result["outcomes"]) == 1
    assert changes.apply_change(root, records, proposal, "result", allow_draft=True)["status"] == "already_applied"
    with pytest.raises(InspectionError, match="already applied"):
        changes.apply_change(root, records, proposal, "again", "result", True)
    changes.restore_change(root, "result", "restored")
    assert hashes(root / "work/restored/project") == result["checkpoint_hashes"]
    assert hashes(root / "model") == before
    updated = copy.deepcopy(proposal)
    updated["operations"][0]["name"] = "Different"
    with pytest.raises(InspectionError, match="retry content differs"):
        changes.apply_change(root, records, updated, "result", allow_draft=True)


def test_stale_and_draft_errors_publish_nothing(environment):
    root, records, context = environment
    proposal = draft(records, context, "PROP-STALE")
    with pytest.raises(InspectionError, match="allow-draft"):
        changes.apply_change(root, records, proposal, "unauthorized")
    proposal["base_digest"] = "0" * 64
    with pytest.raises(InspectionError, match="Stale"):
        changes.apply_change(root, records, proposal, "stale", allow_draft=True)
    assert not (root / "work/stale").exists()


def test_failed_reload_check_leaves_no_partial_result(environment, monkeypatch):
    root, records, context = environment
    proposal = draft(records, context, "PROP-FAIL")
    def fail(*args):
        raise InspectionError("simulated verification failure")
    monkeypatch.setattr(changes, "verify_outcomes", fail)
    with pytest.raises(InspectionError, match="simulated"):
        changes.apply_change(root, records, proposal, "failed", allow_draft=True)
    assert not (root / "work/failed").exists()
    assert not list((root / "work").glob(".seh-apply-*"))


def test_logical_components_exchanges_allocations(environment):
    root, original, context = environment
    records = copy.deepcopy(original)
    with library_warnings():
        model = capellambse.MelodyModel(root / "model/Generic System/Generic System.aird")
        component_root = model.la.root_component.uuid
    records["links"].append({"id":"LINK-COMP", "status":"draft", "record_id":"REQ-001", "model_id":component_root, "relation":"candidate_target", "rationale":"Test component placement"})
    proposal = draft(records, context, "PROP-FULL")
    proposal["affected_ids"].append(component_root)
    proposal["operations"] += [
        {"id":"OP-002", "action":"add_function", "parent_id":TARGET,"name":"Test Display", "description":"Draft display"},
        {"id":"OP-003", "action":"add_component", "parent_id":component_root,"name":"Test Feedback Controller", "description":"Draft controller"},
        {"id":"OP-004", "action":"allocate_function", "component_id":"@OP-003", "function_id":"@OP-001"},
        {"id":"OP-005", "action":"add_exchange", "parent_id":TARGET,"source_function_id":"@OP-001", "target_function_id":"@OP-002", "name":"Playback feedback", "description":"Draft status"}]
    result = changes.apply_change(root, records, proposal, "full", allow_draft=True)
    assert len(result["outcomes"]) == 5
    assert result["checks"]["reload"] == "passed"


def test_duplicate_and_manual_edit_preservation(environment):
    root, records, context = environment
    source = root / "work/result/project"
    entry = source / "Generic System.aird"
    with library_warnings():
        model = capellambse.MelodyModel(entry)
        model.by_uuid(TARGET).description = "Manually maintained documentation"
        model.save()
    current = evidence.model_context(root, "result")
    proposal = draft(records, current, "PROP-MANUAL")
    with pytest.raises(InspectionError, match="Duplicate"):
        changes.apply_change(root, records, proposal, "duplicate", "result", True)
    assert not (root / "work/duplicate").exists()
    proposal["operations"][0]["name"] = "Additional Feedback Detail"
    result = changes.apply_change(root, records, proposal, "manual-preserved", "result", True)
    with library_warnings():
        reloaded = capellambse.MelodyModel(root / "work/manual-preserved/project" / entry.name)
        assert str(reloaded.by_uuid(TARGET).description) == "Manually maintained documentation"
    assert result["checks"]["existing_elements_preserved"]


@pytest.mark.parametrize("layer", ["oa", "sa", "la", "pa"])
def test_all_layer_edits_and_guards(environment, layer):
    from seh.lifecycle import prepare
    from seh.changes import child_functions
    root, original, _ = environment
    before = hashes(root / "model")
    source = "layer-source-" + layer
    prepare(root, source)
    entry = root / "work" / source / "project/Generic System.aird"
    with library_warnings():
        model = capellambse.MelodyModel(entry)
        arch = getattr(model, layer)
        parent = arch.activity_pkg.activities[0] if layer == "oa" else arch.root_function
        pkg = arch.entity_pkg if layer == "oa" else arch.component_pkg
        parent.description = "Preserve engineer documentation " + layer
        model.save()
        parent_id, pkg_id = parent.uuid, pkg.uuid
    context = evidence.model_context(root, source)
    records = copy.deepcopy(original)
    for i, uid in enumerate([parent_id, pkg_id]):
        records["links"].append(dict(id=f"LINK-{layer}-{i}", status="draft", record_id="REQ-001", model_id=uid, relation="candidate_target", rationale="Synthetic layer compatibility check"))
    proposal = evidence.propose(records, context, "REQ-001", parent_id, "Synthetic Input", "Draft input", "PROP-LAYER-" + layer)
    proposal["affected_ids"].append(pkg_id)
    component = dict(id="OP-C", action="add_component", parent_id=pkg_id, name="Synthetic Actor" if layer != "pa" else "Synthetic Behavior", description="Compatibility fixture", is_actor=layer != "pa")
    if layer == "pa":
        component["nature"] = "BEHAVIOR"
    proposal["operations"] += [
        dict(id="OP-F", action="add_function", parent_id=parent_id, name="Synthetic Output", description="Draft output"),
        component,
        dict(id="OP-A", action="allocate_function", component_id="@OP-C", function_id="@OP-001"),
        dict(id="OP-E", action="add_exchange", parent_id=parent_id, source_function_id="@OP-001", target_function_id="@OP-F", name="Synthetic Data", description="Reported data"),
    ]
    assert evidence.validate_proposal(proposal, records, context)["passed"]
    result = changes.apply_change(root, records, proposal, "layer-result-" + layer, source, True)
    assert result["checks"]["existing_elements_preserved"]
    assert changes.apply_change(root, records, proposal, "layer-result-" + layer, source, True)["status"] == "already_applied"
    with library_warnings():
        saved = capellambse.MelodyModel(root / "work" / ("layer-result-" + layer) / "project" / entry.name)
        assert str(saved.by_uuid(parent_id).description) == "Preserve engineer documentation " + layer
        created = saved.by_uuid(result["outcomes"][0]["id"])
        assert element_xtype(created).endswith({"oa": ":OperationalActivity", "sa": ":SystemFunction", "la": ":LogicalFunction", "pa": ":PhysicalFunction"}[layer])
        assert created in child_functions(saved.by_uuid(parent_id))
        comp = saved.by_uuid(result["outcomes"][2]["id"])
        assert comp.is_actor == (layer != "pa")
        exchange = saved.by_uuid(result["outcomes"][4]["id"])
        assert exchange.source.uuid == created.uuid if layer == "oa" else exchange.source.parent.uuid == created.uuid
    assert hashes(root / "model") == before
    invalid = copy.deepcopy(proposal)
    invalid["operations"][-1]["target_function_id"] = "missing-id"
    assert not evidence.validate_proposal(invalid, records, context)["passed"]
    with pytest.raises(InspectionError):
        changes.apply_change(root, records, invalid, "invalid-" + layer, source, True)
    assert not (root / "work" / ("invalid-" + layer)).exists()
    duplicate = copy.deepcopy(proposal)
    duplicate["operations"][1]["name"] = "Synthetic Input"
    with pytest.raises(InspectionError, match="Duplicate"):
        changes.apply_change(root, records, duplicate, "duplicate-" + layer, source, True)
    assert not (root / "work" / ("duplicate-" + layer)).exists()
    if layer == "pa":
        invalid = copy.deepcopy(proposal)
        invalid["operations"][2]["nature"] = "NODE"
        assert not evidence.validate_proposal(invalid, records, context)["passed"]



def test_pa_la_native_realizations(environment):
    from seh.lifecycle import prepare
    root, original, _ = environment
    source = "realization-source"
    prepare(root, source)
    entry = root / "work" / source / "project/Generic System.aird"
    with library_warnings():
        model = capellambse.MelodyModel(entry)
        parents = [model.la.root_function.uuid, model.pa.root_function.uuid, model.la.root_component.uuid, model.pa.root_component.uuid]
        model.la.root_function.description = "Saved engineer realization notes"
        model.save()
    before = hashes(entry.parent)
    context = evidence.model_context(root, source)
    records = copy.deepcopy(original)
    for i, uid in enumerate(parents):
        records["links"].append(dict(id=f"LINK-REAL-{i}", status="draft", record_id="REQ-001", model_id=uid, relation="candidate_target", rationale="Synthetic realization compatibility check"))
    proposal = dict(schema_version=1, id="PROP-REAL-TEST", status="draft", base_digest=context["base_digest"], evidence_digest=evidence.digest(records), requirement_ids=["REQ-001"], affected_ids=parents, operations=[
        dict(id="OP-LF", action="add_function", parent_id=parents[0], name="Realization logical test", description="Draft fixture"),
        dict(id="OP-PF", action="add_function", parent_id=parents[1], name="Realization physical test", description="Draft fixture"),
        dict(id="OP-LC", action="add_component", parent_id=parents[2], name="Logical realization component", description="Draft fixture"),
        dict(id="OP-PC", action="add_component", parent_id=parents[3], name="Physical realization component", description="Draft fixture", nature="BEHAVIOR"),
        dict(id="OP-RF", action="add_realization", realizing_id="@OP-PF", realized_id="@OP-LF"),
        dict(id="OP-RC", action="add_realization", realizing_id="@OP-PC", realized_id="@OP-LC"),
    ], rationale="Synthetic native realization checks", expected_checks=["Preserve saved edits and reload native links"], review_required=True)
    assert evidence.validate_proposal(proposal, records, context)["passed"]
    result = changes.apply_change(root, records, proposal, "realization-result", source, True)
    assert result["checks"]["existing_elements_preserved"]
    assert changes.apply_change(root, records, proposal, "realization-result", source, True)["status"] == "already_applied"
    ids = {x["operation"]: x["id"] for x in result["outcomes"]}
    with library_warnings():
        saved = capellambse.MelodyModel(root / "work/realization-result/project" / entry.name)
        assert saved.by_uuid(ids["OP-RF"]).source.uuid == ids["OP-PF"]
        assert saved.by_uuid(ids["OP-RF"]).target.uuid == ids["OP-LF"]
        assert ids["OP-LF"] in {f.uuid for f in saved.by_uuid(ids["OP-PF"]).realized_functions}
        assert ids["OP-LC"] in {c.uuid for c in saved.by_uuid(ids["OP-PC"]).realized_components}
        assert str(saved.by_uuid(parents[0]).description) == "Saved engineer realization notes"
    assert hashes(entry.parent) == before
    bad = copy.deepcopy(proposal)
    bad["id"] = "PROP-REAL-REVERSED"
    bad["operations"][-1].update(realizing_id="@OP-LC", realized_id="@OP-PC")
    assert not evidence.validate_proposal(bad, records, context)["passed"]
    with pytest.raises(InspectionError, match="PA realizing LA"):
        changes.apply_change(root, records, bad, "reversed-realization", source, True)
    assert not (root / "work/reversed-realization").exists()
    bad = copy.deepcopy(proposal)
    bad["id"] = "PROP-REAL-DUPLICATE"
    bad["operations"].append(dict(id="OP-DUP", action="add_realization", realizing_id="@OP-PF", realized_id="@OP-LF"))
    with pytest.raises(InspectionError, match="Duplicate native realization"):
        changes.apply_change(root, records, bad, "duplicate-realization", source, True)
    assert not (root / "work/duplicate-realization").exists()
    bad = copy.deepcopy(proposal)
    bad["operations"][-1]["realizing_id"] = "missing"
    with pytest.raises(InspectionError, match="unknown or forward reference"):
        changes.apply_change(root, records, bad, "missing-realization", source, True)
    assert not (root / "work/missing-realization").exists()


@pytest.mark.parametrize("source_layer,target_layer", [("sa", "oa"), ("la", "sa")])
def test_adjacent_function_realizations(environment, source_layer, target_layer):
    from seh.lifecycle import prepare
    root, original, _ = environment
    source = "real-" + source_layer + target_layer
    prepare(root, source)
    entry = root / "work" / source / "project/Generic System.aird"
    with library_warnings():
        model = capellambse.MelodyModel(entry)
        source_root = getattr(model, source_layer).root_function
        target_arch = getattr(model, target_layer)
        target_root = target_arch.activity_pkg.activities[0] if target_layer == "oa" else target_arch.root_function
        source_root.description = "Saved cross-layer review notes"
        model.save()
        parents = [source_root.uuid, target_root.uuid]
    before = hashes(entry.parent)
    context = evidence.model_context(root, source)
    records = copy.deepcopy(original)
    for i, uid in enumerate(parents):
        records["links"].append(dict(id=f"LINK-ADJ-{i}", status="draft", record_id="REQ-001", model_id=uid, relation="candidate_target", rationale="Synthetic adjacent-layer check"))
    proposal = dict(schema_version=1, id="PROP-ADJ-" + source_layer + target_layer, status="draft", base_digest=context["base_digest"], evidence_digest=evidence.digest(records), requirement_ids=["REQ-001"], affected_ids=parents,
        operations=[dict(id="OP-SRC",action="add_function",parent_id=parents[0],name="Synthetic realizing function",description="Draft fixture"),
                    dict(id="OP-DST",action="add_function",parent_id=parents[1],name="Synthetic realized activity/function",description="Draft fixture"),
                    dict(id="OP-REAL",action="add_realization",realizing_id="@OP-SRC",realized_id="@OP-DST")], rationale="Draft adjacent-layer realization",expected_checks=["Typed endpoint reload and preservation"],review_required=True)
    result = changes.apply_change(root, records, proposal, source + "-result", source, True)
    assert result["checks"]["existing_elements_preserved"]
    assert changes.apply_change(root, records, proposal, source + "-result", source, True)["status"] == "already_applied"
    ids = {r["operation"]:r["id"] for r in result["outcomes"]}
    with library_warnings():
        saved = capellambse.MelodyModel(root / "work" / (source + "-result") / "project" / entry.name)
        relation = saved.by_uuid(ids["OP-REAL"])
        assert relation.parent.uuid == relation.source.uuid == ids["OP-SRC"]
        assert relation.target.uuid == ids["OP-DST"]
        assert ids["OP-DST"] in {x.uuid for x in saved.by_uuid(ids["OP-SRC"]).realized_functions}
        assert str(saved.by_uuid(parents[0]).description) == "Saved cross-layer review notes"
    bad = copy.deepcopy(proposal)
    bad["operations"][-1].update(realizing_id="@OP-DST",realized_id="@OP-SRC")
    assert not evidence.validate_proposal(bad, records, context)["passed"]
    with pytest.raises(InspectionError, match="adjacent function layers"):
        changes.apply_change(root, records, bad, source + "-reversed", source, True)
    assert not (root / "work" / (source + "-reversed")).exists()
    assert hashes(entry.parent) == before


def test_cross_os_line_ending_preservation_on_save(environment):
    """Ensure opposite-OS CRLF/LF line endings in untouched .aird/.afm files do not fail save checks."""
    from seh.lifecycle import prepare, verify_noop
    root, records, _ = environment
    prepare(root, "lf-source")
    proj = root / "work/lf-source/project"
    # Rewrite XML files with the opposite line ending (LF on Windows, CRLF on Linux) to simulate cross-OS checkout.
    for ext in ("*.aird", "*.afm", "*.capella"):
        for f in proj.glob(ext):
            raw = f.read_bytes()
            flipped = raw.replace(b"\r\n", b"\n") if b"\r\n" in raw else raw.replace(b"\n", b"\r\n")
            f.write_bytes(flipped)
    # Refresh recorded workcopy metadata hashes to match the flipped source.
    state_file = root / "work/lf-source/state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["hashes"] = hashes(proj)
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    noop = verify_noop(root, "lf-source")
    assert noop["passed"] is True
    assert noop["files"] == {"added": [], "removed": [], "changed": {}}

    ctx = evidence.model_context(root, "lf-source")
    prop = draft(records, ctx, "PROP-CROSS-OS")
    prop["operations"][0]["name"] = "Cross OS Function"
    applied = changes.apply_change(root, records, prop, "lf-result", "lf-source", allow_draft=True)
    assert applied["checks"]["reload"] == "passed"
    assert list(applied["files"]["changed"]) == ["Generic System.capella"]
