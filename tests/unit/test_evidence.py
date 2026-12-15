import copy
import json
from pathlib import Path

import pytest

from seh import evidence as ev
from seh.inspection import InspectionError

ROOT = Path(__file__).resolve().parents[2]
TARGET = "98b79e49-c14f-4d87-ae36-08eaf0be94b1"


@pytest.fixture
def records():
    data = json.loads((ROOT / "needs/generic-system.json").read_text())
    data["links"] = [link for link in data["links"] if link["model_id"] == TARGET]
    return data


@pytest.fixture
def context():
    return {"base_digest": "a" * 64, "nodes": {TARGET: {"id": TARGET, "type": "la:LogicalFunction", "name": "Control"}}, "edges": [], "unresolved_references": []}


def test_draft_records_and_proposal_validate(records, context):
    result = ev.validate_records(records, context)
    assert result["passed"]
    assert len(result["review_pending"]) == 12
    proposal = ev.propose(records, context, "REQ-001", TARGET, "Feedback", "Draft", "PROP-1")
    assert ev.validate_proposal(proposal, records, context)["passed"]
    assert proposal["status"] == "draft"
    assert ev.validate_proposal(proposal, records, context)["executable"] is False


@pytest.mark.parametrize("fault", ["no_evidence", "dangling_source", "dangling_uuid", "duplicate", "approval", "alternative", "unexpected"])
def test_invalid_records_rejected(records, context, fault):
    if fault == "no_evidence":
        records["requirements"][0].update(source_ids=[], assumption_ids=[])
    elif fault == "dangling_source":
        records["needs"][0]["source_ids"] = ["MISSING"]
    elif fault == "dangling_uuid":
        records["links"][0]["model_id"] = "missing"
    elif fault == "duplicate":
        records["sources"].append(copy.deepcopy(records["sources"][0]))
    elif fault == "approval":
        records["needs"][0]["status"] = "accepted"
    elif fault == "alternative":
        records["decisions"][0]["selected_alternative"] = "Invented option"
    else:
        records["requirements"][0]["made_up"] = True
    assert not ev.validate_records(records, context)["passed"]


def test_accepted_requirement_cannot_depend_on_draft(records, context):
    req = records["requirements"][0]
    req.update(status="accepted", review={"reviewer": "Example", "date": "2026-10-22", "rationale": "Test"})
    assert not ev.validate_records(records, context)["passed"]


@pytest.mark.parametrize("fault", ["stale_model", "stale_evidence", "parent", "requirement", "operation", "link"])
def test_invalid_proposals_rejected(records, context, fault):
    proposal = ev.propose(records, context, "REQ-001", TARGET, "Feedback", "Draft", "PROP-1")
    if fault == "stale_model":
        proposal["base_digest"] = "b" * 64
    elif fault == "stale_evidence":
        records["needs"][0]["statement"] = "Updated need"
    elif fault == "parent":
        proposal["operations"][0]["parent_id"] = "missing"
    elif fault == "requirement":
        proposal["requirement_ids"] = ["UNKNOWN"]
    elif fault == "operation":
        proposal["operations"][0]["action"] = "delete_everything"
    else:
        records["links"] = []
        proposal["evidence_digest"] = ev.digest(records)
    assert not ev.validate_proposal(proposal, records, context)["passed"]


def test_impact_respects_depth_and_explicit_edges(context):
    context["nodes"].update({"B": {"id": "B"}, "C": {"id": "C"}})
    context["edges"] = [{"source": TARGET, "target": "B", "relation": "contains"}, {"source": "B", "target": "C", "relation": "targetElement"}]
    assert len(ev.impact(context, TARGET, 1)["candidates"]) == 2
    assert len(ev.impact(context, TARGET, 2)["candidates"]) == 3
    with pytest.raises(InspectionError):
        ev.impact(context, "missing")


def test_graph_ignores_description_html_and_resolves_fragments(tmp_path):
    from seh.lifecycle import publish
    from seh.inspection import hashes
    (tmp_path / "config").mkdir()
    (tmp_path / "config/model.toml").write_text('[workspace]\nwork_directory="work"\n')
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "test.aird").write_text('<root/>')
    (seed / "test.capella").write_text('<root id="r"><a id="a" description="ignore &amp;#160; #b" targetElement="#b"/><b id="b"/><link id="l" targetElement="#missing"/></root>')
    publish(tmp_path, "one", seed, "test.aird", hashes(seed), "test")
    result = ev.model_context(tmp_path, "one")
    assert {"source": "a", "target": "b", "relation": "targetElement"} in result["edges"]
    assert len(result["unresolved_references"]) == 1
    assert result["unresolved_references"][0]["reference"] == "#missing"


@pytest.mark.parametrize("function,component", [("OperationalActivity", "Entity"), ("SystemFunction", "SystemComponent"), ("LogicalFunction", "LogicalComponent"), ("PhysicalFunction", "PhysicalComponent")])
def test_layer_proposal_contract(records, context, function, component):
    context["nodes"][TARGET]["type"] = "test:" + function
    context["nodes"]["pkg"] = {"type": "test:" + component + "Pkg"}
    records["links"].append(dict(id="LINK-PKG", status="draft", record_id="REQ-001", model_id="pkg", relation="candidate_target", rationale="Fixture"))
    proposal = ev.propose(records, context, "REQ-001", TARGET, "Child", "Draft", "PROP-LAYERS")
    proposal["affected_ids"].append("pkg")
    new_component = dict(id="OP-C", action="add_component", parent_id="pkg", name="Component", description="Draft", is_actor=True)
    if function == "PhysicalFunction":
        new_component["nature"] = "BEHAVIOR"
    proposal["operations"] += [new_component, dict(id="OP-A", action="allocate_function", component_id="@OP-C", function_id="@OP-001")]
    assert ev.validate_proposal(proposal, records, context)["passed"]
    bad = copy.deepcopy(proposal)
    bad["operations"][1]["nature"] = "NODE"
    assert not ev.validate_proposal(bad, records, context)["passed"]
    if function == "PhysicalFunction":
        del bad["operations"][1]["nature"]
        assert not ev.validate_proposal(bad, records, context)["passed"]
    # An existing function of a different layer must never allocate or exchange.
    context["nodes"]["foreign"] = {"type": "test:" + ("SystemFunction" if function != "SystemFunction" else "PhysicalFunction")}
    records["links"].append(dict(id="LINK-FOREIGN", status="draft", record_id="REQ-001", model_id="foreign", relation="candidate_target", rationale="Fixture"))
    proposal["evidence_digest"] = ev.digest(records)
    proposal["affected_ids"].append("foreign")
    proposal["operations"][-1]["function_id"] = "foreign"
    result = ev.validate_proposal(proposal, records, context)
    assert any("same OA/SA/LA/PA layer" in error for error in result["errors"])
    proposal["operations"][-1] = dict(id="OP-E", action="add_exchange", parent_id=TARGET, source_function_id="@OP-001", target_function_id="foreign", name="Cross-layer", description="Invalid")
    assert any("same layer" in error for error in ev.validate_proposal(proposal, records, context)["errors"])


@pytest.mark.parametrize("realizing,realized,valid", [("PhysicalFunction","LogicalFunction",True),("PhysicalComponent","LogicalComponent",True),("LogicalFunction","PhysicalFunction",False),("PhysicalComponent","LogicalFunction",False),("PhysicalFunction","SystemFunction",False),("SystemFunction","OperationalActivity",True),("LogicalFunction","SystemFunction",True),("OperationalActivity","SystemFunction",False),("SystemFunction","LogicalFunction",False),("PhysicalFunction","OperationalActivity",False)])
def test_native_realization_contract(records, context, realizing, realized, valid):
    context["nodes"][TARGET]["type"] = "test:" + realized
    context["nodes"]["P"] = {"type": "test:" + realizing}
    records["links"].append(dict(id="LINK-REALIZATION", status="draft", record_id="REQ-001", model_id="P", relation="candidate_target", rationale="Synthetic realization target"))
    proposal=dict(schema_version=1, id="PROP-R", status="draft", base_digest=context["base_digest"], evidence_digest=ev.digest(records), requirement_ids=["REQ-001"], affected_ids=[TARGET,"P"], operations=[dict(id="OP-R",action="add_realization",realizing_id="P",realized_id=TARGET)],rationale="Draft fixture", expected_checks=["Reload"],review_required=True)
    assert ev.validate_proposal(proposal,records,context)["passed"] is valid
