"""Report unallocated leaf LogicalFunctions in a saved SEH workcopy or reference model."""
import argparse
import json
from pathlib import Path
import tomllib

import capellambse


def resolve_entrypoint(root: Path, workcopy: str | None) -> Path:
    if workcopy:
        folder = root / "work" / workcopy
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        return folder / "project" / state["entrypoint"]
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))
    return root / config["reference_model"]["entrypoint"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--workcopy", default="ife-m6-result", help="Workcopy name under work/ (pass empty string for reference model)")
    args = parser.parse_args(argv)
    entrypoint = resolve_entrypoint(args.project_root.resolve(), args.workcopy or None)
    model = capellambse.MelodyModel(entrypoint)
    findings = [
        {
            "id": function.uuid,
            "name": function.name,
            "finding": "Leaf logical function has no allocating component",
        }
        for function in model.search("LogicalFunction")
        if function.is_leaf and function.owner is None
    ]
    print(json.dumps(findings, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
