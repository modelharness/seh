"""Tests verifying the default shipped Generic System starter project."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from seh import architecture, ci, evidence, explorer, icd, inspection

REPO = Path(__file__).resolve().parents[2]


def test_generic_starter_project_structure_traceability_icd_and_ci(tmp_path: Path) -> None:
    # 1. Default inspection resolves Generic System cleanly with verified hashes.
    inv = inspection.inspect_project(REPO)
    assert inv["model"]["name"] == "Generic System"
    assert inv["checks"]["source_unchanged"] is True
    assert inv["diagram_count"] == 8
    assert set(inv["layers"]) == {"OA", "SA", "LA", "PA", "EPBS"}
    assert all(inv["layers"].values())

    # 2. Evidence records have 3 sources, 3 needs, 3 requirements, and valid starter proposal.
    records = json.loads((REPO / "needs/generic-system.json").read_text(encoding="utf-8"))
    proposal = json.loads((REPO / "proposals/generic-system-proposal.json").read_text(encoding="utf-8"))
    ctx = evidence.model_context(REPO)
    assert len(records["sources"]) == 3
    assert len(records["needs"]) == 3
    assert len(records["requirements"]) == 3
    assert evidence.validate_records(records, ctx)["passed"] is True
    assert evidence.validate_proposal(proposal, records, ctx)["passed"] is True

    # 3. Architecture projection has 3 generic elements per view & complete 4-layer traces for all 3 requirements.
    arch = architecture.build(ctx, records)
    elems = arch["elements"]
    oa_entities = [e for e in elems.values() if e["layer"] == "OA" and e["type"] == "Entity"]
    oa_acts = [e for e in elems.values() if e["layer"] == "OA" and e["type"] == "OperationalActivity" and not e.get("group")]
    sa_comps = [e for e in elems.values() if e["layer"] == "SA" and e["type"] == "SystemComponent"]
    sa_fns = [e for e in elems.values() if e["layer"] == "SA" and e["type"] == "SystemFunction" and not e.get("group")]
    la_comps = [e for e in elems.values() if e["layer"] == "LA" and e["type"] == "LogicalComponent" and e["name"].startswith("Logical Component ")]
    la_fns = [e for e in elems.values() if e["layer"] == "LA" and e["type"] == "LogicalFunction" and not e.get("group")]
    pa_beh = [e for e in elems.values() if e["layer"] == "PA" and e["type"] == "PhysicalComponent" and e["nature"] == "BEHAVIOR"]
    pa_nodes = [e for e in elems.values() if e["layer"] == "PA" and e["type"] == "PhysicalComponent" and e["nature"] == "NODE"]
    pa_fns = [e for e in elems.values() if e["layer"] == "PA" and e["type"] == "PhysicalFunction" and not e.get("group")]

    assert len(oa_entities) == 3
    assert len(oa_acts) == 3
    assert len(sa_comps) == 3
    assert len(sa_fns) == 3
    assert len(la_comps) == 3
    assert len(la_fns) == 3
    assert len(pa_beh) == 3
    assert len(pa_nodes) == 3
    assert len(pa_fns) == 3
    assert len(arch["traces"]) == 3
    assert all(t["all_layers"] for t in arch["traces"])
    assert arch["gaps"] == []

    # 4. ICD extraction finds all 3 ExchangeItems, 8 functional exchanges, 2 physical links, and 0 unused items.
    icd_data = icd.extract_icd(REPO, records=records)
    assert icd_data["summary"]["exchange_item_count"] == 3
    assert icd_data["summary"]["functional_exchange_count"] == 8
    assert icd_data["summary"]["physical_link_count"] == 2
    assert not any(g["kind"] == "unused_exchange_item" for g in icd_data["gaps"])

    # 5. CI check passes cleanly on the default Generic System starter project.
    ci_res = ci.check(REPO, tmp_path / "ci-out")
    assert ci_res["passed"] is True

    # 6. Explorer strict check + standalone v2 parametric budget & trade study (without --variants!) passes on Generic System!
    exp_args = SimpleNamespace(
        output=Path("reports/_test-generic-explore"),
        records=Path("needs/generic-system.json"),
        workcopy=None,
        strict=True,
        results=[],
        require_verified=False,
        variants=None,
        budgets=Path("decisions/generic-system-budget-v2.json"),
        trade_offs=Path("decisions/generic-system-trade-v2.json"),
        deployment=False,
        require_within_budget=True,
        native_report=None,
        compare_workcopy=None,
        compare_reference=False,
    )
    # Run Explorer into an isolated copy of REPO so we don't write into REPO/reports/.
    import shutil
    iso = tmp_path / "iso"
    shutil.copytree(REPO / "config", iso / "config")
    shutil.copytree(REPO / "model", iso / "model")
    shutil.copytree(REPO / "needs", iso / "needs")
    shutil.copytree(REPO / "decisions", iso / "decisions")
    summary = explorer.generate(iso, exp_args)
    assert summary["passed"] is True
    assert summary["structural_gaps"] == 0
    assert summary["four_layer_requirements"] == 3
    assert summary["budget_status"] == {"Baseline": "within", "LowPower": "within", "HighThroughput": "within"}
    assert set(summary["trade_leaders"]) == {"Balanced", "MaxEndurance", "LowLatency", "LowCost"}
    out_dir = iso / "reports/_test-generic-explore"
    assert (out_dir / "budget-report.json").exists()
    assert (out_dir / "trade-report.json").exists()
    assert (out_dir / "budget-template.json").exists()
    html_out = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "generic_system_parametric_v2" in html_out
