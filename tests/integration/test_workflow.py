import json
from pathlib import Path

import pytest

from seh import workflow
from seh.inspection import InspectionError, hashes

ROOT = Path(__file__).resolve().parents[2]


def test_real_starter_workflow_evidence_and_pending_review(tmp_path):
    import shutil
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "model", tmp_path / "model")
    records = json.loads((ROOT / "needs/generic-system.json").read_text())
    proposal = json.loads((ROOT / "proposals/generic-system-proposal.json").read_text())
    before = hashes(tmp_path / "model")
    record = workflow.run(tmp_path, "generic", "Prepare generic system logical function refinement", records, proposal)
    assert record["passed"]
    assert record["status"] == "proposal_ready"
    assert record["ai"]["provider"] is None
    assert record["input_revision"] == proposal["base_digest"]
    assert all(step["status"] == "passed" for step in record["steps"])
    review = workflow.review(tmp_path, "generic", "Test reviewer", "approved_experiment", "Test attestation only")
    assert review["outcome"] == "approved_experiment"
    with pytest.raises(InspectionError, match="requires an applied output"):
        workflow.review(tmp_path, "generic", "Tester", "accepted_baseline", "Invalid acceptance")
    assert hashes(tmp_path / "model") == before
