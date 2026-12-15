"""Run the shipped Generic System example in a fresh, self-contained SEH project."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace

from seh import explorer, icd, inspection, reqif, workflow

ROOT = Path(__file__).resolve().parents[1]
RECORDS = Path("needs/generic-system.json")
PROPOSAL = Path("proposals/generic-system-proposal.json")
BUDGETS = Path("decisions/generic-system-budget-v2.json")
TRADES = Path("decisions/generic-system-trade-v2.json")
RESOURCES = Path("decisions/generic-system-resources.json")


def build(root: Path) -> None:
    for relative in (Path("config/model.toml"), Path("config/model-manifest.json"),
                     RECORDS, PROPOSAL, BUDGETS, TRADES, RESOURCES):
        (root / relative).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / relative, root / relative)
    project = Path("model/Generic System")
    shutil.copytree(ROOT / project, root / project)
    inventory = inspection.inspect_project(root)
    print(f"Verified {inventory['model']['name']} with {inventory['diagram_count']} diagrams.")
    records = json.loads((root / RECORDS).read_bytes())
    proposal = json.loads((root / PROPOSAL).read_bytes())
    run = workflow.run(root, "demo", "Review a proposed logical function for REQ-001",
                       records, proposal, destination="candidate", allow_draft=True)
    if not run["passed"]:
        raise inspection.InspectionError(f"{run['error']} — {run['steps'][-1]}")
    summary = explorer.generate(root, SimpleNamespace(
        output=Path("reports/explorer"), workcopy="candidate", records=RECORDS,
        budgets=BUDGETS, trade_offs=TRADES, resources=RESOURCES, compare_reference=True,
        results=[], native_report=None, strict=True, require_verified=False,
        require_within_budget=True,
    ))
    if not summary["passed"]:
        raise inspection.InspectionError(f"Check the demo architecture or budgets — {summary}")
    icd.generate(root, Path("reports/icd"), workcopy="candidate", records_path=RECORDS)
    reqif.export_reqif(records, root / "reports/requirements.reqif")
    print(f"{summary['four_layer_requirements']} requirements span OA, SA, LA and PA. "
          f"{summary['structural_gaps']} structural gaps.")


def main() -> int:
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix=".demo-") as tmp:
        stage = Path(tmp) / "project"
        stage.mkdir()
        build(stage)
        target = work / "demo"
        if target.exists():
            target = work / Path(tmp).name.lstrip(".")
        stage.rename(target)
    print(f"Open {target / 'reports/explorer/index.html'}")
    print(f"Review the draft in {target / 'runs/demo/explanation.md'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (inspection.InspectionError, OSError, ValueError) as exc:
        sys.exit(f"SEH demo failed — {exc}")
