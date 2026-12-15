import json
from pathlib import Path
import subprocess
import sys

from seh.evidence import model_context, validate_records, validate_proposal
from seh.inspection import hashes

ROOT = Path(__file__).resolve().parents[2]


def test_starter_evidence_proposal_and_cli_are_read_only():
    project = ROOT / "model/Generic System"
    before = hashes(project)
    context = model_context(ROOT)
    records = json.loads((ROOT / "needs/generic-system.json").read_text())
    proposal = json.loads((ROOT / "proposals/generic-system-proposal.json").read_text())
    assert validate_records(records, context)["passed"]
    assert validate_proposal(proposal, records, context)["passed"]
    cmd = [sys.executable, "-m", "seh", "propose-change", "--records", "needs/generic-system.json", "--requirement", "REQ-001", "--target", proposal["affected_ids"][0], "--name", "Candidate function", "--description", "Draft only", "--id", "PROP-TEST"]
    first = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    second = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    assert first.returncode == second.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert json.loads(first.stdout)["review_required"]
    assert hashes(project) == before
