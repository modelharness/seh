import copy
import json
from pathlib import Path

import pytest

from seh import maintenance, evidence
from seh.inspection import InspectionError, hashes
from seh.lifecycle import publish

ROOT = Path(__file__).resolve().parents[2]
TARGET = "98b79e49-c14f-4d87-ae36-08eaf0be94b1"


@pytest.fixture
def fixture(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/model.toml").write_text('[workspace]\nwork_directory="work"\n')
    seed = tmp_path / "seed"
    seed.mkdir()
    (seed / "test.capella").write_text('<root xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" id="root"><function id="'+TARGET+'" name="Original" xsi:type="la:LogicalFunction"/></root>')
    (seed / "test.aird").write_text('<root uid="diagram"><target href="test.capella#'+TARGET+'"/></root>')
    publish(tmp_path, "one", seed, "test.aird", hashes(seed), "fixture")
    records = json.loads((ROOT / "needs/generic-system.json").read_text())
    records["links"] = [link for link in records["links"] if link["model_id"] == TARGET]
    context = evidence.model_context(tmp_path, "one")
    proposal = evidence.propose(records, context, "REQ-001", TARGET, "Feedback", "Draft", "PROP-OLD")
    return tmp_path, records, proposal


def test_rename_rebase_keeps_uuid_and_preserves_original_proposal(fixture):
    root, records, proposal = fixture
    original = copy.deepcopy(proposal)
    path = root / "work/one/project/test.capella"
    path.write_text(path.read_text().replace('name="Original"', 'name="Renamed"'))
    audit = maintenance.audit(root, "one", records, proposal)
    assert audit["renamed"] == [{"id": TARGET, "before": "Original", "after": "Renamed"}]
    assert audit["traceability"][0]["target_exists"]
    assert audit["traceability"][0]["renamed"]
    assert not audit["proposal_validation"]["passed"]
    rebased = maintenance.rebase(root, "one", records, proposal, "PROP-NEW")
    assert rebased["base_digest"] != proposal["base_digest"]
    assert proposal == original
    assert not audit["dangling_diagram_references"]


def test_deletion_flags_traceability_and_diagram_reference(fixture):
    root, records, proposal = fixture
    (root / "work/one/project/test.capella").write_text('<root id="root"/>')
    audit = maintenance.audit(root, "one", records, proposal)
    assert TARGET in audit["removed_ids"]
    assert not audit["evidence_validation"]["passed"]
    assert audit["dangling_diagram_references"][0]["model_id"] == TARGET
    with pytest.raises(InspectionError):
        maintenance.rebase(root, "one", records, proposal, "PROP-NEW")


def test_rebase_requires_new_id_and_unchanged_evidence(fixture):
    root, records, proposal = fixture
    with pytest.raises(InspectionError, match="new ID"):
        maintenance.rebase(root, "one", records, proposal, proposal["id"])
    records["needs"][0]["statement"] = "Changed intent"
    with pytest.raises(InspectionError, match="evidence digest"):
        maintenance.rebase(root, "one", records, proposal, "PROP-NEW")
