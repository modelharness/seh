"""Unit and planning tests for Sugiyama layered layout and Architecture Blank diagrams."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from seh import diagrams, evidence, layout
from seh.cli import main
from seh.inspection import InspectionError

REPO = Path(__file__).resolve().parents[2]


def test_layered_layout_ranking_barycenter_and_preservation() -> None:
    # Simple 2-node edge matches legacy [60,60] -> [720,60].
    two = layout.compute_layered_layout(["A", "B"], [("A", "B")])
    assert two == {"A": [60, 60], "B": [720, 60]}

    # Diamond pipeline A -> {B, C} -> D -> E ranks monotonically left-to-right.
    diamond = layout.compute_layered_layout(
        ["A", "B", "C", "D", "E"],
        [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D"), ("D", "E")],
    )
    assert diamond["A"][0] < diamond["B"][0] == diamond["C"][0] < diamond["D"][0] < diamond["E"][0]
    assert diamond["B"][1] != diamond["C"][1]

    # Cyclic graph terminates deterministically with distinct non-overlapping coordinates.
    cyclic = layout.compute_layered_layout(["X", "Y", "Z"], [("X", "Y"), ("Y", "Z"), ("Z", "X")])
    assert len({tuple(xy) for xy in cyclic.values()}) == 3

    # Existing coordinates are preserved verbatim during --extend.
    extended = layout.compute_layered_layout(
        ["A", "B", "C"],
        [("A", "B"), ("B", "C")],
        existing_nodes={"A": [100, 120], "B": [720, 60]},
    )
    assert extended["A"] == [100, 120]
    assert extended["B"] == [720, 60]
    assert extended["C"][0] > extended["B"][0]


def test_architecture_layout_nests_deployed_components_and_functions() -> None:
    boxes = layout.compute_architecture_layout(
        components=["NodeA", "Behav1", "Behav2", "NodeB"],
        parent_map={"NodeA": None, "Behav1": None, "Behav2": None, "NodeB": None},
        deployed_on={"Behav1": "NodeA", "Behav2": "NodeA"},
        allocated_functions={"Behav1": ["F1", "F2"], "Behav2": ["F3"]},
        component_edges=[("Behav1", "NodeB")],
    )
    assert set(boxes) == {"NodeA", "Behav1", "Behav2", "NodeB", "F1", "F2", "F3"}
    # NodeA contains Behav1 + Behav2, so its box must be larger than each deployed component.
    assert boxes["NodeA"][2] > boxes["Behav1"][2]
    assert boxes["NodeA"][3] > boxes["Behav1"][3]
    # NodeB lies to the right of NodeA along the flow direction.
    assert boxes["NodeB"][0] > boxes["NodeA"][0]
    # Functions have valid positive width/height inside their owning component.
    for fid in ("F1", "F2", "F3"):
        x, y, w, h = boxes[fid]
        assert x > 0 and y > 0 and w > 0 and h > 0


def test_plan_and_design_architecture_blank_views(tmp_path: Path) -> None:
    root = tmp_path / "arch-demo"
    subprocess.run([sys.executable, str(REPO / "scripts/prepare_reporting_demo.py"), str(root)], check=True)
    receipt = json.loads((root / "work/demo/application.json").read_bytes())
    op = {item["operation"]: item for item in receipt["outcomes"]}
    context = evidence.model_context(root, "demo")
    # Build LAB and PAB architecture blank specs with allocated functions & exchanges.
    lab_comp = op["OP-CLA"]["id"]
    pab_comp = op["OP-CPA"]["id"]
    lab_root = context["nodes"][lab_comp]["id"]
    pab_root = context["nodes"][pab_comp]["id"]
    spec = {
        "requirement_ids": ["REQ-DEMO"],
        "views": [
            {
                "key": "lab_main",
                "kind": "architecture",
                "layer": "LA",
                "title": "Logical Recorder Architecture",
                "root": lab_root,
                "components": [lab_comp],
                "exchanges": [op["OP-ELA"]["id"]],
            },
            {
                "key": "pab_main",
                "kind": "architecture",
                "layer": "PA",
                "title": "Physical Recorder Architecture",
                "root": pab_root,
                "components": [pab_comp],
                "exchanges": [op["OP-EPA"]["id"]],
            },
        ],
    }
    (root / "arch-spec.json").write_text(json.dumps(spec), encoding="utf-8")
    assert main([
        "plan-diagrams", "arch-plan",
        "--project-root", str(root),
        "--workcopy", "demo",
        "--records", "needs/records.json",
        "--request", "Plan LAB and PAB architecture blanks",
        "--spec", "arch-spec.json",
    ]) == 0

    proposal = json.loads((root / "runs/arch-plan/inputs/proposal.json").read_bytes())
    records = json.loads((root / "runs/arch-plan/inputs/evidence.json").read_bytes())
    props = diagrams.design(proposal, records, context)
    assert "lab_main.kind=architecture" in props
    assert "lab_main.mapping=LAB" in props
    assert "lab_main.type=Logical Architecture Blank" in props
    assert "pab_main.mapping=PAB" in props
    assert "pab_main.type=Physical Architecture Blank" in props
    assert f"lab_main.components={lab_comp}" in props
    assert op["OP-LA"]["id"] in props

    # Validation rejects mismatched layer or unallocated function.
    bad = copy.deepcopy(proposal)
    bad["views"][0]["layer"] = "SA"
    with pytest.raises(InspectionError):
        diagrams.design(bad, records, context)
