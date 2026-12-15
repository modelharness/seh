"""End-to-end evidence, trace and integrity checks on a fresh synthetic project."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from seh import architecture, changes, evidence, workflow
from seh.cli import main
from seh.inspection import InspectionError, hashes

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("guided") / "demo"
    subprocess.run([sys.executable, str(ROOT / "scripts/guided_demo.py"), str(root)], check=True)
    return root


def read(path):
    return json.loads(path.read_bytes())


def test_end_to_end(demo):
    data = read(demo / "reports/recall/architecture.json")
    trace, = data["traces"]
    path, = trace["paths"]
    brief = (demo / "reports/recall/codex-brief.md").read_text(encoding="utf-8")
    assert all(i in brief for i in [data["model_digest"], data["evidence_digest"], "SRC-RECALL",
                                    "NEED-RECALL", "REQ-RECALL", *path["realization_ids"]])
    assert not data["gaps"] and not data["issues"] and trace["all_layers"]
    assert len(path["anchor_ids"]) == 4 and len(path["realization_ids"]) == 3
    assert data["records"]["sources"][0]["excerpt"] == (demo / "scenario.txt").read_text()
    relations = {r["id"]: r for r in data["relations"]}
    for layer in architecture.LAYERS:
        plan = workflow.show(demo, "plan-" + layer)
        assert plan["run"]["status"] == "proposal_ready" and not plan["reviews"]
        run = workflow.show(demo, "apply-" + layer)["run"]
        assert run["human_review"] == "pending" and run["native_validation"] == "not_run"
        folder = demo / "work" / run["destination"]
        receipt = read(folder / "application.json")
        assert receipt["checks"]["existing_elements_preserved"]
        assert hashes(folder / "checkpoint") == receipt["checkpoint_hashes"]
        assert evidence.digest(read(folder / "linked-evidence.json")) == receipt["linked_evidence_digest"]
        allocation, = (o for o in receipt["outcomes"] if o["action"] == "allocate_function")
        assert relations[allocation["id"]]["target"] == path["steps"][layer]
        assert relations[allocation["id"]]["source"] == allocation["component_id"]
        assert changes.apply_change(demo, read(folder / "evidence.json"), read(folder / "proposal.json"),
                                    run["destination"], run["workcopy"], True)["status"] == "already_applied"
    for i, rid in enumerate(path["realization_ids"]):
        assert relations[rid]["source"] == path["steps"][architecture.LAYERS[i+1]]
        assert relations[rid]["target"] == path["steps"][architecture.LAYERS[i]]


def test_capture_no_invented_requirement_and_html_escape(demo, capsys):
    text = '  Need <details> & </script><script>alert(1)</script>  '
    args = ["--project-root", str(demo)]
    capture = ["capture-need", *args, "--id", "NEW", "--statement", text, "--locator", "Interview",
               "--output", "needs/new.json"]
    assert main(capture) == 0
    assert main(capture) == 1
    assert main([*capture[:-1], "model/overwrite.json"]) == 1
    records = read(demo / "needs/new.json")
    assert records["sources"][0]["excerpt"] == text and not records["requirements"]
    explore = ["explore", *args, "--records", "needs/new.json", "--output", "reports/draft"]
    assert main([*explore, "--strict"]) == 1
    html = (demo / "reports/draft/index.html").read_text(encoding="utf-8")
    assert text not in html and r"\u003c/script>" in html
    assert main(explore) == 1
    assert main([*explore[:-1], "model/unsafe"]) == 1
    assert main([*explore[:-1], "reports/draft-2"]) == 0
    assert hashes(demo / "reports/draft") == hashes(demo / "reports/draft-2")


def test_plan_refuses_unsafe_parent_or_unlinked_realization(demo, capsys):
    data = read(demo / "reports/recall/architecture.json")
    path = data["traces"][0]["paths"][0]["steps"]
    for parent, upstream, reason in [
        (path["SA"], path["OA"], "allocation or exchange"),
        (data["elements"][path["SA"]]["parent"], data["elements"][path["OA"]]["parent"], "explicit OA"),
        (data["elements"][path["SA"]]["parent"], path["LA"], "explicit OA"),
    ]:
        assert main(["plan-layer", "invalid", "--project-root", str(demo), "--workcopy", "recall-PA",
                     "--request", "Fixture", "--layer", "SA", "--requirement", "REQ-RECALL", "--parent", parent,
                     "--name", "Extra detail", "--description", "Fixture", "--realizes", upstream]) == 1
        assert reason in capsys.readouterr().err
        assert not (demo / "runs/invalid").exists()


def test_multi_requirement_bindings_and_receipt(demo):
    records = read(demo / "work/recall-OA/evidence.json")
    records["requirements"].append(dict(records["requirements"][0], id="REQ-SECOND"))
    proposal = read(demo / "work/recall-OA/proposal.json")
    proposal["requirement_ids"].append("REQ-SECOND")
    proposal["operations"] = [proposal["operations"][0], dict(proposal["operations"][0], id="OP-B", name="Second")]
    parent = proposal["operations"][0]["parent_id"]
    base = evidence.model_context(demo)
    proposal["evidence_digest"] = evidence.digest(records)
    assert not evidence.validate_proposal(proposal, records, base)["passed"]
    proposal["operation_requirements"] = {"OP-OA": ["REQ-RECALL"], "OP-B": ["REQ-SECOND"]}
    assert not evidence.validate_proposal(proposal, records, base)["passed"]
    records["links"].append(dict(id="LINK-B", status="draft", record_id="REQ-SECOND", model_id=parent,
                                 relation="placement", rationale="Fixture"))
    proposal["evidence_digest"] = evidence.digest(records)
    result = workflow.run(demo, "two", "Exercise separate operation bindings", records, proposal, "two", allow_draft=True)
    assert result["passed"]
    traces = read(demo / "work/two/application.json")["traceability"]
    assert [(t["operation_id"], t["requirement_id"]) for t in traces] == [("OP-OA","REQ-RECALL"),("OP-B","REQ-SECOND")]
    linked = demo / "work/two/linked-evidence.json"
    linked.write_text("{}")
    with pytest.raises(InspectionError, match="Linked evidence"):
        changes.apply_change(demo, records, proposal, "two", allow_draft=True)


def test_branching_partial_rejected_and_invalid_model_edges(demo):
    context = evidence.model_context(demo, "recall-PA")
    records = read(demo / "work/recall-PA/linked-evidence.json")
    original = architecture.build(context, records)["traces"][0]["paths"][0]
    # Simulate a second logical branch in memory by duplicating the SA to LA relationship.
    physical, logical = original["steps"]["PA"], original["steps"]["LA"]
    extra = deepcopy(context["nodes"][logical])
    extra.update(id="other", name="Alternative")
    context["nodes"]["other"] = extra
    context["nodes"]["link"] = dict(context["nodes"][original["realization_ids"][1]], id="link")
    parent = next(e["source"] for e in context["edges"] if e["relation"]=="contains" and e["target"]==logical)
    context["edges"].extend([
        dict(source=parent, relation="contains", target="other"),
        dict(source="link", relation="sourceElement", target="other"),
        dict(source="link", relation="targetElement", target=original["steps"]["SA"])])
    row, = architecture.build(context, records)["traces"]
    assert not row["all_layers"] and len(row["paths"]) == 2
    assert any(p["missing"] == ["PA"] for p in row["paths"])
    for link in records["links"]:
        if link["relation"] == "candidate_target" and link["model_id"] != physical:
            link["status"] = "rejected"
    assert len(architecture.build(context, records)["traces"][0]["paths"]) == 1
    context["edges"][-1]["target"] = physical
    assert architecture.build(context, records)["issues"]
    for link in records["links"]:
        if link["model_id"] == physical:
            link["relation"] = "verified_by"
    assert not architecture.build(context, records)["traces"][0]["paths"]
