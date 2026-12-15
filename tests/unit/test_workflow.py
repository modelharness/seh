import json
from pathlib import Path

import pytest

from seh import workflow
from seh.inspection import InspectionError

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def inputs():
    records = json.loads((ROOT / "needs/generic-system.json").read_text())
    proposal = json.loads((ROOT / "proposals/generic-system-proposal.json").read_text())
    return records, proposal


def test_failed_run_records_tool_error_and_rejects_approval(tmp_path, inputs, monkeypatch):
    records, proposal = inputs
    def fail(*args):
        raise InspectionError("simulated stale input")
    monkeypatch.setattr(workflow.evidence, "model_context", fail)
    result = workflow.run(tmp_path, "failed", "Test request", records, proposal)
    assert not result["passed"]
    assert result["steps"][0]["error"] == "simulated stale input"
    assert (tmp_path / "runs/failed/explanation.md").exists()
    with pytest.raises(InspectionError, match="cannot be approved"):
        workflow.review(tmp_path, "failed", "Test reviewer", "approved_experiment", "Testing")
    event = workflow.review(tmp_path, "failed", "Test reviewer", "changes_requested", "Fix the stale proposal")
    assert event["outcome"] == "changes_requested"
    assert len(workflow.show(tmp_path, "failed")["reviews"]) == 1
    with pytest.raises(FileExistsError):
        workflow.run(tmp_path, "failed", "Overwrite", records, proposal)


def test_input_and_review_record_tampering_detected(tmp_path, inputs, monkeypatch):
    records, proposal = inputs
    monkeypatch.setattr(workflow.evidence, "model_context", lambda *args: (_ for _ in ()).throw(ValueError("failure")))
    workflow.run(tmp_path, "one", "Test", records, proposal)
    workflow.review(tmp_path, "one", "Tester", "rejected", "Testing")
    record = tmp_path / "runs/one/run.json"
    value = json.loads(record.read_text())
    value["request"] = "Modified"
    record.write_text(json.dumps(value))
    with pytest.raises(InspectionError, match="reviewed version"):
        workflow.show(tmp_path, "one")
    (tmp_path / "runs/one/inputs/request.json").write_text('{}')
    with pytest.raises(InspectionError, match="artifacts have changed"):
        workflow.read_run(tmp_path, "one")


@pytest.mark.parametrize("name", ["../model", "a/b", ""])
def test_run_path_restricted(tmp_path, name):
    with pytest.raises(InspectionError):
        workflow.run_folder(tmp_path, name)


def test_draft_baseline_cannot_be_accepted_even_with_report(tmp_path, inputs):
    records, proposal = inputs
    folder = tmp_path / "runs/draft"
    (folder / "inputs").mkdir(parents=True)
    workflow.store(folder / "inputs/evidence.json", records)
    workflow.store(folder / "run.json", {"passed": True, "destination": "example", "input_files": workflow.hashes(folder / "inputs")})
    (tmp_path / "native.txt").write_text("Test fixture only")
    with pytest.raises(InspectionError, match="accepted evidence"):
        workflow.review(tmp_path, "draft", "Tester", "accepted_baseline", "Test", "native.txt")
    assert not (folder / "reviews").exists()
