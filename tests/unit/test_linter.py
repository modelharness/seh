"""Comprehensive unit & integration tests for seh.linter (Arcadia Quality Linter)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from seh import cli, explorer, linter, mcp_server
from seh.inspection import InspectionError

REPO = Path(__file__).resolve().parents[2]


def _synthetic_context() -> tuple[dict, dict]:
    """Build a synthetic multi-layer Capella graph that exercises every ARC-001..ARC-016 rule."""
    nodes: dict[str, dict] = {
        "se": {"id": "se", "name": "SysEng", "type": "org.polarsys.capella.core.data.capellamodeller:SystemEngineering"},
        "oa": {"id": "oa", "name": "OA", "type": "org.polarsys.capella.core.data.oa:OperationalAnalysis"},
        "sa": {"id": "sa", "name": "SA", "type": "org.polarsys.capella.core.data.ctx:SystemAnalysis"},
        "la": {"id": "la", "name": "LA", "type": "org.polarsys.capella.core.data.la:LogicalArchitecture"},
        "pa": {"id": "pa", "name": "PA", "type": "org.polarsys.capella.core.data.pa:PhysicalArchitecture"},
        # Packages
        "oapkg": {"id": "oapkg", "name": "OAPkg", "type": "org.polarsys.capella.core.data.oa:OperationalActivityPkg"},
        "sapkg": {"id": "sapkg", "name": "SAPkg", "type": "org.polarsys.capella.core.data.ctx:SystemFunctionPkg"},
        "lapkg": {"id": "lapkg", "name": "LAPkg", "type": "org.polarsys.capella.core.data.la:LogicalFunctionPkg"},
        "papkg": {"id": "papkg", "name": "PAPkg", "type": "org.polarsys.capella.core.data.pa:PhysicalFunctionPkg"},
        "lcp": {"id": "lcp", "name": "LCPkg", "type": "org.polarsys.capella.core.data.la:LogicalComponentPkg"},
        "pcp": {"id": "pcp", "name": "PCPkg", "type": "org.polarsys.capella.core.data.pa:PhysicalComponentPkg"},
        # Root functions (must NOT trigger ARC-001)
        "ro": {"id": "ro", "name": "Root OA", "type": "org.polarsys.capella.core.data.oa:OperationalActivity"},
        "rs": {"id": "rs", "name": "Root SF", "type": "org.polarsys.capella.core.data.ctx:SystemFunction"},
        "rl": {"id": "rl", "name": "Root LF", "type": "org.polarsys.capella.core.data.la:LogicalFunction"},
        "rp": {"id": "rp", "name": "Root PF", "type": "org.polarsys.capella.core.data.pa:PhysicalFunction"},
        # OA leaf (unrealized -> ARC-004, unallocated -> ARC-001)
        "oa1": {"id": "oa1", "name": "OA Leaf", "type": "org.polarsys.capella.core.data.oa:OperationalActivity"},
        # SA leaf (unjustified -> ARC-005, unallocated -> ARC-001)
        "sa1": {"id": "sa1", "name": "SA Leaf", "type": "org.polarsys.capella.core.data.ctx:SystemFunction"},
        # LA components (lc_orphan -> ARC-003; lc1 + lc2 multi-allocate lf1 -> ARC-002; duplicate sibling name -> ARC-015)
        "lc_sys": {"id": "lc_sys", "name": "Logical System", "type": "org.polarsys.capella.core.data.la:LogicalComponent"},
        "lc1": {"id": "lc1", "name": "LC One", "type": "org.polarsys.capella.core.data.la:LogicalComponent"},
        "lc2": {"id": "lc2", "name": "LC Two", "type": "org.polarsys.capella.core.data.la:LogicalComponent"},
        "lc_orphan": {"id": "lc_orphan", "name": "Idle LC", "type": "org.polarsys.capella.core.data.la:LogicalComponent"},
        # LA functions forming a cycle lf1 <-> lf2 (ARC-012) + duplicate name + untyped exchange (ARC-009) + hotspot (ARC-016)
        "lf1": {"id": "lf1", "name": "DupFn", "type": "org.polarsys.capella.core.data.la:LogicalFunction"},
        "lf2": {"id": "lf2", "name": "DupFn", "type": "org.polarsys.capella.core.data.la:LogicalFunction"},
        "lf_blank": {"id": "lf_blank", "name": "   ", "type": "org.polarsys.capella.core.data.la:LogicalFunction"},
        # Ports: p_used1/2/3/4 connected, p_dangling unconnected (ARC-011)
        "p_out1": {"id": "p_out1", "name": "FOP1", "type": "org.polarsys.capella.core.data.fa:FunctionOutputPort"},
        "p_in2": {"id": "p_in2", "name": "FIP2", "type": "org.polarsys.capella.core.data.fa:FunctionInputPort"},
        "p_out2": {"id": "p_out2", "name": "FOP2", "type": "org.polarsys.capella.core.data.fa:FunctionOutputPort"},
        "p_in1": {"id": "p_in1", "name": "FIP1", "type": "org.polarsys.capella.core.data.fa:FunctionInputPort"},
        "p_dangling": {"id": "p_dangling", "name": "DanglingFIP", "type": "org.polarsys.capella.core.data.fa:FunctionInputPort"},
        # Functional exchanges (untyped LA -> ARC-009; cycle lf1->lf2->lf1 -> ARC-012)
        "fe1": {"id": "fe1", "name": "FE 12", "type": "org.polarsys.capella.core.data.fa:FunctionalExchange"},
        "fe2": {"id": "fe2", "name": "FE 21", "type": "org.polarsys.capella.core.data.fa:FunctionalExchange"},
        # Unused ExchangeItem (ARC-010)
        "ei_unused": {"id": "ei_unused", "name": "UnusedItem", "type": "org.polarsys.capella.core.data.information:ExchangeItem"},
        # PA: undeployed behavior (ARC-013) + isolated node (ARC-014)
        "pc_sys": {"id": "pc_sys", "name": "Physical System", "type": "org.polarsys.capella.core.data.pa:PhysicalComponent", "nature": "UNSET"},
        "pc_beh": {"id": "pc_beh", "name": "Undeployed Beh", "type": "org.polarsys.capella.core.data.pa:PhysicalComponent", "nature": "BEHAVIOR"},
        "pc_node": {"id": "pc_node", "name": "Isolated Node", "type": "org.polarsys.capella.core.data.pa:PhysicalComponent", "nature": "NODE"},
        "pf1": {"id": "pf1", "name": "PF One", "type": "org.polarsys.capella.core.data.pa:PhysicalFunction"},
        # Allocations
        "alloc1": {"id": "alloc1", "name": "", "type": "org.polarsys.capella.core.data.fa:ComponentFunctionalAllocation"},
        "alloc2": {"id": "alloc2", "name": "", "type": "org.polarsys.capella.core.data.fa:ComponentFunctionalAllocation"},
        "alloc3": {"id": "alloc3", "name": "", "type": "org.polarsys.capella.core.data.fa:ComponentFunctionalAllocation"},
        "alloc_pa": {"id": "alloc_pa", "name": "", "type": "org.polarsys.capella.core.data.fa:ComponentFunctionalAllocation"},
    }
    edges = [
        {"source": "se", "target": "oa", "relation": "contains"},
        {"source": "se", "target": "sa", "relation": "contains"},
        {"source": "se", "target": "la", "relation": "contains"},
        {"source": "se", "target": "pa", "relation": "contains"},
        {"source": "oa", "target": "oapkg", "relation": "contains"},
        {"source": "sa", "target": "sapkg", "relation": "contains"},
        {"source": "la", "target": "lapkg", "relation": "contains"},
        {"source": "pa", "target": "papkg", "relation": "contains"},
        {"source": "la", "target": "lcp", "relation": "contains"},
        {"source": "pa", "target": "pcp", "relation": "contains"},
        {"source": "oapkg", "target": "ro", "relation": "contains"},
        {"source": "sapkg", "target": "rs", "relation": "contains"},
        {"source": "lapkg", "target": "rl", "relation": "contains"},
        {"source": "papkg", "target": "rp", "relation": "contains"},
        {"source": "ro", "target": "oa1", "relation": "contains"},
        {"source": "rs", "target": "sa1", "relation": "contains"},
        {"source": "rl", "target": "lf1", "relation": "contains"},
        {"source": "rl", "target": "lf2", "relation": "contains"},
        {"source": "rl", "target": "lf_blank", "relation": "contains"},
        {"source": "rp", "target": "pf1", "relation": "contains"},
        {"source": "lcp", "target": "lc_sys", "relation": "contains"},
        {"source": "lc_sys", "target": "lc1", "relation": "contains"},
        {"source": "lc_sys", "target": "lc2", "relation": "contains"},
        {"source": "lc_sys", "target": "lc_orphan", "relation": "contains"},
        {"source": "pcp", "target": "pc_sys", "relation": "contains"},
        {"source": "pc_sys", "target": "pc_beh", "relation": "contains"},
        {"source": "pc_sys", "target": "pc_node", "relation": "contains"},
        {"source": "lf1", "target": "p_out1", "relation": "contains"},
        {"source": "lf2", "target": "p_in2", "relation": "contains"},
        {"source": "lf2", "target": "p_out2", "relation": "contains"},
        {"source": "lf1", "target": "p_in1", "relation": "contains"},
        {"source": "lf1", "target": "p_dangling", "relation": "contains"},
        # fe1: lf1 -> lf2, fe2: lf2 -> lf1
        {"source": "fe1", "target": "p_out1", "relation": "source"},
        {"source": "fe1", "target": "p_in2", "relation": "target"},
        {"source": "fe2", "target": "p_out2", "relation": "source"},
        {"source": "fe2", "target": "p_in1", "relation": "target"},
        # Multi-allocate lf1 to lc1 & lc2 (ARC-002), allocate lf2 to lc2, pf1 to pc_beh
        {"source": "alloc1", "target": "lc1", "relation": "sourceElement"},
        {"source": "alloc1", "target": "lf1", "relation": "targetElement"},
        {"source": "alloc2", "target": "lc2", "relation": "sourceElement"},
        {"source": "alloc2", "target": "lf1", "relation": "targetElement"},
        {"source": "alloc3", "target": "lc2", "relation": "sourceElement"},
        {"source": "alloc3", "target": "lf2", "relation": "targetElement"},
        {"source": "alloc_pa", "target": "pc_beh", "relation": "sourceElement"},
        {"source": "alloc_pa", "target": "pf1", "relation": "targetElement"},
    ]
    context = {"base_digest": "f" * 64, "nodes": nodes, "edges": edges}
    records = {
        "schema_version": 1,
        "sources": [{"id": "SRC-1", "status": "draft", "kind": "user_statement", "locator": "s", "excerpt": "e"}],
        "assumptions": [],
        "needs": [
            {"id": "NEED-1", "status": "draft", "statement": "Covered need", "source_ids": ["SRC-1"], "assumption_ids": []},
            {"id": "NEED-2", "status": "draft", "statement": "Uncovered need", "source_ids": ["SRC-1"], "assumption_ids": []},
        ],
        "requirements": [
            {
                "id": "REQ-1",
                "status": "draft",
                "statement": "Req without 4 layers or criteria",
                "need_ids": ["NEED-1"],
                "source_ids": ["SRC-1"],
                "assumption_ids": [],
                "acceptance_criteria": [],
            }
        ],
        "decisions": [],
        "links": [
            {"id": "L-1", "record_id": "REQ-1", "model_id": "lf1", "relation": "candidate_target", "status": "draft", "rationale": "r"}
        ],
    }
    return context, records


def test_generic_system_scores_perfect_100_grade_a() -> None:
    report = linter.lint_project(REPO, records_path=Path("needs/generic-system.json"))
    assert report["passed"] is True
    assert report["score"] == 100
    assert report["grade"] == "A"
    assert report["counts"]["total"] == 0
    assert report["records_checked"] is True
    assert all(cat["score"] == 100 and cat["grade"] == "A" for cat in report["categories"].values())


def test_all_16_arcadia_rules_trigger_and_format_cleanly() -> None:
    context, records = _synthetic_context()
    report = linter.lint_architecture(context, records=records, hotspot_threshold=2)
    triggered = {f["rule"] for f in report["findings"]}
    expected_all = {f"ARC-{i:03d}" for i in range(1, 17)}
    assert triggered == expected_all, f"Missing rules: {expected_all - triggered}"
    assert 0 <= report["score"] < 100
    assert report["grade"] in ("A", "B", "C", "D", "F")
    assert report["counts"]["error"] >= 3  # ARC-001, ARC-012, ARC-013

    # Verify text, Markdown, and SARIF 2.1.0 formatters
    text = linter.format_text(report)
    assert "SEH Architecture Quality Scorecard:" in text
    assert "ARC-012" in text

    md = linter.format_markdown(report)
    assert "## SEH Architecture Quality Scorecard" in md
    assert "| Allocation |" in md

    sarif = linter.format_sarif(report)
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["tool"]["driver"]["rules"]) == 16
    assert len(sarif["runs"][0]["results"]) == report["counts"]["total"]

    # Disabling rules removes them cleanly and reduces total deduction
    filtered = linter.lint_architecture(context, records=records, disabled_rules={"ARC-012", "ARC-016"}, hotspot_threshold=2)
    filtered_rules = {f["rule"] for f in filtered["findings"]}
    assert "ARC-012" not in filtered_rules
    assert "ARC-016" not in filtered_rules
    assert filtered["total_deduction"] < report["total_deduction"]

    # Disabling all error rules lifts score strictly above zero
    no_errors = linter.lint_architecture(
        context,
        records=records,
        disabled_rules={"ARC-001", "ARC-004", "ARC-005", "ARC-012", "ARC-013"},
        hotspot_threshold=2,
    )
    assert no_errors["counts"]["error"] == 0
    assert no_errors["score"] > report["score"]

    # External PA actors (is_actor=True, nature=BEHAVIOR) must NOT trigger ARC-013
    actor_ctx = _synthetic_context()[0]
    actor_ctx["nodes"]["pc_actor"] = {
        "id": "pc_actor",
        "name": "External Operator",
        "type": "org.polarsys.capella.core.data.pa:PhysicalComponent",
        "nature": "BEHAVIOR",
        "is_actor": True,
    }
    actor_ctx["edges"].append({"source": "pcp", "target": "pc_actor", "relation": "contains"})
    actor_rep = linter.lint_architecture(actor_ctx, hotspot_threshold=2)
    assert not any(f["rule"] == "ARC-013" and f["element_id"] == "pc_actor" for f in actor_rep["findings"])

    # Invalid rule code raises InspectionError
    with pytest.raises(InspectionError, match="Unknown lint rule"):
        linter.lint_architecture(context, disabled_rules={"ARC-999"})


def test_cli_lint_formats_gates_and_mcp_tool(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1. CLI text, json, markdown, sarif output to file
    iso = tmp_path / "repo"
    for d in ("config", "model", "needs"):
        shutil.copytree(REPO / d, iso / d)
    rc = cli.main([
        "lint",
        "--project-root", str(iso),
        "--records", "needs/generic-system.json",
        "--fail-on", "warning",
        "--min-score", "95",
        "--format", "sarif",
        "--output", "reports/quality.sarif",
    ])
    assert rc == 0
    sarif_file = iso / "reports/quality.sarif"
    assert sarif_file.exists()
    sarif_data = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert sarif_data["version"] == "2.1.0"
    assert sarif_data["runs"][0]["properties"]["score"] == 100

    # 2. MCP tool seh_lint_architecture works read-only over JSON-RPC
    server = mcp_server.SehMcpServer(REPO)
    resp = server.handle_request({
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {
            "name": "seh_lint_architecture",
            "arguments": {"records_path": "needs/generic-system.json", "min_score": 90},
        },
    })
    assert resp is not None
    assert resp["result"]["isError"] is False
    payload = resp["result"]["structuredContent"]
    assert payload["score"] == 100
    assert payload["grade"] == "A"
    assert payload["passed"] is True

    # 3. Explorer embeds quality scorecard and valid JS syntax
    exp_out = iso / "reports/exp-quality"
    from types import SimpleNamespace
    summary = explorer.generate(
        iso,
        SimpleNamespace(
            output=Path("reports/exp-quality"),
            records=Path("needs/generic-system.json"),
            workcopy=None,
            strict=True,
            results=[],
            require_verified=False,
            variants=None,
            budgets=None,
            trade_offs=None,
            deployment=False,
            require_within_budget=False,
            native_report=None,
            compare_workcopy=None,
            compare_reference=False,
        ),
    )
    assert summary["quality_score"] == 100
    assert summary["quality_grade"] == "A"
    assert (exp_out / "quality-report.json").exists()
    html = (exp_out / "index.html").read_text(encoding="utf-8")
    assert "qualityView" in html
    assert "Architecture quality scorecard" in html

    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        assert scripts
        main_js = max(scripts, key=len)
        js_file = tmp_path / "explorer_quality_check.mjs"
        js_file.write_text(main_js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"explorer.html JS syntax error: {proc.stderr}"
