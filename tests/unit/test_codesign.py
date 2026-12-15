"""Comprehensive unit & integration tests for seh.codesign (Graph-Bound HW/SW Co-Design)."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from seh import cli, codesign, evidence, explorer, mcp_server
from seh.inspection import InspectionError

REPO = Path(__file__).resolve().parents[2]
STUDY_PATH = Path("decisions/generic-system-resources.json")


def test_generic_system_codesign_within_limits_and_formats() -> None:
    report = codesign.evaluate_project(REPO, STUDY_PATH)
    assert report["passed"] is True
    assert report["counts"] == {"total": 0, "error": 0, "warning": 0, "info": 0}
    assert report["summary"]["nodes"] == 3
    assert report["summary"]["nodes_over"] == 0
    assert report["summary"]["links"] == 2
    assert report["summary"]["links_over"] == 0
    assert report["summary"]["routed_exchanges"] == 2
    assert report["summary"]["local_exchanges"] == 0
    assert report["summary"]["chains_met"] == 1
    assert report["summary"]["chains_missed"] == 0
    assert report["summary"]["worst_slack_ms"] == 6.5
    assert report["chains"]["CHAIN-001"]["total_ms"] == 18.5
    assert report["suggestions"] == []

    # Verify text and Markdown formatters
    text = codesign.format_text(report)
    assert "SEH HW/SW Co-design: 0 error, 0 warning, 0 info" in text
    assert "Physical Node 2" in text
    assert "Gate status: PASSED" in text

    md = codesign.format_markdown(report)
    assert "## SEH HW/SW Co-design Margins [PASS]" in md
    assert "| Physical Node 1 |" in md
    assert "| Physical Link 1 |" in md
    assert "CHAIN-001" in md or "End-to-end function chain" in md


def test_codesign_detects_overloads_reserve_deadline_unroutable_and_rebalances() -> None:
    base_ctx = evidence.model_context(REPO)
    base_spec = json.loads((REPO / STUDY_PATH).read_text(encoding="utf-8"))

    # 1. Overload Physical Node 2 (CPU 95% > usable 80% & capacity > 90% -> CD-001; Link 1 > bw -> CD-002;
    #    tight deadline -> CD-003; reserve exceeded on Node 1 -> CD-012; stale UUID -> CD-009; renamed hint -> CD-010)
    stressed = deepcopy(base_spec)
    stressed["function_demands"]["355ca376-8b2e-59f3-8120-a89f406357b9"]["demand"]["cpu_pct"] = 95
    stressed["node_capacities"]["590216ea-5688-55f8-b65b-dda6e108defd"]["capacity"]["cpu_pct"] = 90
    stressed["function_demands"]["4769d9ec-54d1-5f86-9c6c-50748ca9439a"]["demand"]["cpu_pct"] = 85  # > usable 80, <= cap 100
    stressed["exchange_item_rates_kbps"]["91723068-bc7f-5836-a1db-2efce044f4b0"] = 12000  # > Link 1 10000 kbps
    stressed["latency_chains"]["CHAIN-001"]["deadline_ms"] = 10.0  # 18.5 > 10.0 -> CD-003
    stressed["function_demands"]["4769d9ec-54d1-5f86-9c6c-50748ca9439a"]["name"] = "Old Function Name"  # CD-010
    stressed["function_demands"]["00000000-0000-0000-0000-000000000000"] = {"name": "Ghost", "demand": {"cpu_pct": 5}}  # CD-009

    rep = codesign.evaluate(base_ctx, stressed)
    codes = {f["code"] for f in rep["findings"]}
    assert {"CD-001", "CD-002", "CD-003", "CD-009", "CD-010", "CD-012"} <= codes
    assert rep["summary"]["nodes_over"] == 1
    assert rep["summary"]["links_over"] == 1
    assert rep["summary"]["chains_missed"] == 1

    # 2. Greedy rebalancing suggests moving Physical Component 2 off overloaded Node 2 onto Node 3 (which has plenty of headroom!)
    rebal_spec = deepcopy(base_spec)
    rebal_spec["node_capacities"]["590216ea-5688-55f8-b65b-dda6e108defd"]["capacity"]["cpu_pct"] = 50  # Node 2 overloaded (55 > 50)
    rebal_spec["node_capacities"]["86b5ddda-e240-5f01-83b5-a1ada796434c"]["capacity"] = {"cpu_pct": 120, "ram_mib": 512, "power_w": 10.0}
    rebal_rep = codesign.evaluate(base_ctx, rebal_spec)
    assert len(rebal_rep["suggestions"]) == 1
    sug = rebal_rep["suggestions"][0]
    assert sug["component_name"] == "Physical Component 2"
    assert sug["from_name"] == "Physical Node 2"
    assert sug["to_name"] == "Physical Node 3"
    assert sug["status"] == "draft"

    # 3. Removing Physical Link 2 makes Physical Exchange 2 unroutable (CD-004), and omitting demand triggers CD-006,
    #    omitting node capacity triggers CD-007, omitting item rate triggers CD-008, non-exchange chain step triggers CD-011.
    broken_ctx = deepcopy(base_ctx)
    broken_ctx["edges"] = [e for e in broken_ctx["edges"] if e["source"] != "695b9e66-c9a5-5768-94d8-da0606984952"]
    del broken_ctx["nodes"]["695b9e66-c9a5-5768-94d8-da0606984952"]
    partial_spec = deepcopy(base_spec)
    del partial_spec["link_properties"]["695b9e66-c9a5-5768-94d8-da0606984952"]
    del partial_spec["function_demands"]["6976674c-61ab-53a4-95d6-113d44aeeb11"]  # CD-006
    del partial_spec["node_capacities"]["53d77a6d-752f-54a2-8e05-36be25721b1f"]["capacity"]["ram_mib"]  # CD-007
    del partial_spec["exchange_item_rates_kbps"]["91723068-bc7f-5836-a1db-2efce044f4b0"]  # CD-008
    partial_spec["latency_chains"]["CHAIN-SKIP"] = {
        "functions": ["4769d9ec-54d1-5f86-9c6c-50748ca9439a", "6976674c-61ab-53a4-95d6-113d44aeeb11"],
        "deadline_ms": 20,
    }  # CD-011 (no direct exchange PF1 -> PF3)
    broken_rep = codesign.evaluate(broken_ctx, partial_spec)
    broken_codes = {f["code"] for f in broken_rep["findings"]}
    assert {"CD-004", "CD-006", "CD-007", "CD-008", "CD-011"} <= broken_codes

    # 4. Undeclared resource key rejected cleanly
    bad_res = deepcopy(base_spec)
    bad_res["function_demands"]["4769d9ec-54d1-5f86-9c6c-50748ca9439a"]["demand"]["mystery_unit"] = 1
    with pytest.raises(InspectionError, match="undeclared resource"):
        codesign.evaluate(base_ctx, bad_res)


def test_codesign_cli_mcp_and_explorer_integration(tmp_path: Path) -> None:
    iso = tmp_path / "repo"
    for d in ("config", "model", "needs", "decisions"):
        shutil.copytree(REPO / d, iso / d)

    # 1. CLI markdown export + pass gate
    rc = cli.main([
        "codesign",
        "--project-root", str(iso),
        "--study", str(STUDY_PATH),
        "--fail-on", "warning",
        "--format", "markdown",
        "--output", "reports/codesign.md",
    ])
    assert rc == 0
    md_path = iso / "reports/codesign.md"
    assert md_path.exists()
    assert "## SEH HW/SW Co-design Margins [PASS]" in md_path.read_text(encoding="utf-8")

    # 2. MCP tool seh_codesign_analyze
    server = mcp_server.SehMcpServer(REPO)
    resp = server.handle_request({
        "jsonrpc": "2.0",
        "id": 77,
        "method": "tools/call",
        "params": {"name": "seh_codesign_analyze", "arguments": {"study_path": str(STUDY_PATH)}},
    })
    assert resp is not None
    assert resp["result"]["isError"] is False
    payload = resp["result"]["structuredContent"]
    assert payload["passed"] is True
    assert payload["summary"]["chains_met"] == 1
    assert payload["summary"]["worst_slack_ms"] == 6.5

    # 3. Explorer --resources embeds Co-design tab, writes codesign-report.json, and compiles clean JS
    summary = explorer.generate(
        iso,
        SimpleNamespace(
            output=Path("reports/exp-codesign"),
            records=Path("needs/generic-system.json"),
            workcopy=None,
            strict=True,
            results=[],
            require_verified=False,
            variants=None,
            budgets=Path("decisions/generic-system-budget-v2.json"),
            trade_offs=Path("decisions/generic-system-trade-v2.json"),
            resources=STUDY_PATH,
            deployment=False,
            require_within_budget=True,
            native_report=None,
            compare_workcopy=None,
            compare_reference=False,
        ),
    )
    assert summary["passed"] is True
    assert summary["codesign_errors"] == 0
    assert summary["codesign_worst_slack_ms"] == 6.5
    out_dir = iso / "reports/exp-codesign"
    assert (out_dir / "codesign-report.json").exists()
    assert "HW/SW co-design margins" in (out_dir / "codex-brief.md").read_text(encoding="utf-8")
    html = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "codesignView" in html
    assert "Physical Node 1" in html

    node = shutil.which("node")
    if node:
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        assert scripts
        main_js = max(scripts, key=len)
        js_file = tmp_path / "explorer_codesign_check.mjs"
        js_file.write_text(main_js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"explorer.html JS syntax error: {proc.stderr}"
