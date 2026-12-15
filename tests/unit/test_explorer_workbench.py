"""Tests for Pillar 3 Explorer Visual Workbench: SVG trace graph, semantic diff, and review packet."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from seh import explorer, lifecycle
from seh.inspection import InspectionError, hashes

REPO = Path(__file__).resolve().parents[2]


def _minimal_capella(fn_name: str, extra_fn: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<org.polarsys.capella.core.data.capellamodeller:Project '
        'xmlns:org.polarsys.capella.core.data.capellamodeller="http://www.polarsys.org/capella/core/modeller/7.0.0" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" id="proj-1" name="Demo">'
        '<ownedModelRoots xsi:type="org.polarsys.capella.core.data.capellamodeller:SystemEngineering" id="se-1" name="SE">'
        '<ownedArchitectures xsi:type="org.polarsys.capella.core.data.la:LogicalArchitecture" id="la-1" name="LA">'
        '<ownedFunctionPkg xsi:type="org.polarsys.capella.core.data.la:LogicalFunctionPkg" id="lfp-1" name="LFP">'
        '<ownedLogicalFunctions xsi:type="org.polarsys.capella.core.data.la:LogicalFunction" id="lf-root" name="Root LF">'
        f'<ownedFunctions xsi:type="org.polarsys.capella.core.data.la:LogicalFunction" id="lf-1" name="{fn_name}"/>'
        f"{extra_fn}"
        "</ownedLogicalFunctions>"
        "</ownedFunctionPkg>"
        "</ownedArchitectures>"
        "</ownedModelRoots>"
        "</org.polarsys.capella.core.data.capellamodeller:Project>"
    )


def test_explorer_semantic_diff_end_to_end(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text(
        '[reference_model]\nname = "Demo"\nentrypoint = "model/Demo/Demo.aird"\n\n[workspace]\nwork_directory = "work"\n',
        encoding="utf-8",
    )

    before_dir = root / "stage_before"
    before_dir.mkdir()
    (before_dir / ".project").write_text("<projectDescription><name>Demo</name></projectDescription>", encoding="utf-8")
    (before_dir / "Demo.aird").write_text("<DAnalysis/>", encoding="utf-8")
    (before_dir / "Demo.capella").write_text(
        _minimal_capella(
            "Old Function Name",
            '<ownedFunctions xsi:type="org.polarsys.capella.core.data.la:LogicalFunction" id="lf-removed" name="Legacy Fn"/>',
        ),
        encoding="utf-8",
    )
    lifecycle.publish(root, "wc-before", before_dir, "Demo.aird", hashes(before_dir), "test")

    after_dir = root / "stage_after"
    after_dir.mkdir()
    (after_dir / ".project").write_text("<projectDescription><name>Demo</name></projectDescription>", encoding="utf-8")
    (after_dir / "Demo.aird").write_text("<DAnalysis/>", encoding="utf-8")
    (after_dir / "Demo.capella").write_text(
        _minimal_capella(
            "Renamed Function Name",
            '<ownedFunctions xsi:type="org.polarsys.capella.core.data.la:LogicalFunction" id="lf-added" name="New Telemetry Fn"/>',
        ),
        encoding="utf-8",
    )
    lifecycle.publish(root, "wc-after", after_dir, "Demo.aird", hashes(after_dir), "test")

    records = {
        "schema_version": 1,
        "sources": [{"id": "SRC-1", "status": "draft", "kind": "user_statement", "locator": "doc", "excerpt": "Need"}],
        "assumptions": [],
        "needs": [{"id": "NEED-1", "status": "draft", "statement": "Need", "source_ids": ["SRC-1"], "assumption_ids": []}],
        "requirements": [
            {
                "id": "REQ-1",
                "status": "draft",
                "statement": "Req",
                "need_ids": ["NEED-1"],
                "source_ids": ["SRC-1"],
                "assumption_ids": [],
                "acceptance_criteria": ["Check 1"],
            }
        ],
        "decisions": [],
        "links": [],
    }
    (root / "records.json").write_text(json.dumps(records), encoding="utf-8")

    args = SimpleNamespace(
        output=Path("reports/diff-view"),
        records=Path("records.json"),
        workcopy="wc-after",
        strict=False,
        results=[],
        require_verified=False,
        variants=None,
        budgets=None,
        trade_offs=None,
        deployment=False,
        require_within_budget=False,
        native_report=None,
        compare_workcopy="wc-before",
        compare_reference=False,
    )
    summary = explorer.generate(root, args)
    assert summary["passed"] is True

    diff_file = root / "reports/diff-view/semantic-diff.json"
    assert diff_file.is_file()
    diff = json.loads(diff_file.read_text(encoding="utf-8"))
    assert diff["before_label"] == "wc-before"
    assert diff["after_label"] == "wc-after"
    assert diff["summary"]["added_elements"] == 1
    assert diff["summary"]["removed_elements"] == 1
    assert diff["summary"]["modified_elements"] == 1
    assert diff["added_elements"][0]["id"] == "lf-added"
    assert diff["removed_elements"][0]["id"] == "lf-removed"
    assert diff["modified_elements"][0]["id"] == "lf-1"
    assert diff["modified_elements"][0]["changes"]["name"] == {
        "before": "Old Function Name",
        "after": "Renamed Function Name",
    }

    brief_md = (root / "reports/diff-view/codex-brief.md").read_text(encoding="utf-8")
    assert "## Semantic diff" in brief_md
    assert "wc-before -> wc-after" in brief_md

    html = (root / "reports/diff-view/index.html").read_text(encoding="utf-8")
    assert "Renamed Function Name" in html
    assert "reviewPacketView" in html
    assert "buildTraceGraph" in html

    # Cannot combine --compare-workcopy and --compare-reference.
    bad_args = SimpleNamespace(**{**vars(args), "output": Path("reports/bad-diff"), "compare_reference": True})
    with pytest.raises(InspectionError, match="not both"):
        explorer.generate(root, bad_args)


def test_explorer_workbench_js_syntax_graph_diff_and_review_packet(tmp_path: Path) -> None:
    html = (REPO / "src/seh/explorer.html").read_text(encoding="utf-8")
    for marker in ("buildTraceGraph", "connectedSubgraph", "computeClientDiff", "diffView", "reviewPacketView", "buildReviewCommand"):
        assert marker in html

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not installed")

    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.DOTALL)
    main_js = max(scripts, key=len)
    syntax_file = tmp_path / "explorer_syntax.mjs"
    syntax_file.write_text(main_js, encoding="utf-8")
    proc = subprocess.run([node, "--check", str(syntax_file)], capture_output=True, text=True)
    assert proc.returncode == 0, f"explorer.html JS syntax error: {proc.stderr}"

    # Extract connectedSubgraph, computeClientDiff, psQuote, and buildReviewCommand and test runtime behavior!
    fn_connected = re.search(r"function connectedSubgraph\b.*?\n\}", main_js, flags=re.DOTALL)
    fn_diff = re.search(r"function computeClientDiff\b.*?\n\}", main_js, flags=re.DOTALL)
    fn_psquote = re.search(r"function psQuote\b.*?\}", main_js, flags=re.DOTALL)
    fn_cmd = re.search(r"function buildReviewCommand\b.*?\n\}", main_js, flags=re.DOTALL)
    assert fn_connected and fn_diff and fn_psquote and fn_cmd

    harness = "\n".join(
        [
            fn_connected.group(0),
            fn_diff.group(0),
            fn_psquote.group(0),
            fn_cmd.group(0),
            """
// 1. Test connectedSubgraph isolates REQ-1 end-to-end chain even when REQ-2 shares the same host:h1 hub!
const nodesArr = ["req:R1","oa1","sa1","la1","pa1","host:h1","ver:v1","req:R2","oa2","pa2"];
const g = {
  nodeMap: new Map(nodesArr.map(id => [id, {id}])),
  edges: [
    {src:"req:R1", tgt:"oa1"},
    {src:"oa1", tgt:"sa1"},
    {src:"sa1", tgt:"la1"},
    {src:"la1", tgt:"pa1"},
    {src:"pa1", tgt:"host:h1"},
    {src:"pa1", tgt:"ver:v1"},
    {src:"req:R2", tgt:"oa2"},
    {src:"oa2", tgt:"pa2"},
    {src:"pa2", tgt:"host:h1"},
  ]
};
const hl = connectedSubgraph(g, "req:R1");
const hlMid = connectedSubgraph(g, "pa1");
const hlHost = connectedSubgraph(g, "host:h1");

// 2. Test computeClientDiff
const d = computeClientDiff(
  {model_digest:"aaa", elements:{a:{id:"a",name:"Old",layer:"LA",type:"LF"}, r:{id:"r",name:"Gone",layer:"SA",type:"SF"}}, relations:[]},
  {model_digest:"bbb", elements:{a:{id:"a",name:"New",layer:"LA",type:"LF"}, n:{id:"n",name:"Added",layer:"PA",type:"PF"}}, relations:[{id:"rel1",type:"FunctionalExchange",name:"F",source:"a",target:"n"}]},
  "before.json", "after.json"
);

// 3. Test buildReviewCommand escaping
const rpState = {
  runId: "m5-playback-feedback",
  reviewer: 'Jane "Lead" Doe',
  outcome: "changes_requested",
  rationale: "Found 6 native errors.",
  nativePath: "reports/native/comparison.json"
};
const cmd = buildReviewCommand();

console.log(JSON.stringify({
  hlNodes: [...hl.nodes].sort(),
  hlEdgeCount: hl.edges.size,
  hlMidNodes: [...hlMid.nodes].sort(),
  hlHostHasBoth: hlHost.nodes.has("pa1") && hlHost.nodes.has("pa2"),
  diffSummary: d.summary,
  modChange: d.modified_elements[0].changes.name,
  cmd
}));
""",
        ]
    )
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    assert out["hlNodes"] == ["host:h1", "la1", "oa1", "pa1", "req:R1", "sa1", "ver:v1"]
    assert out["hlEdgeCount"] == 6
    assert out["hlMidNodes"] == ["host:h1", "la1", "oa1", "pa1", "req:R1", "sa1", "ver:v1"]
    assert out["hlHostHasBoth"] is True
    assert out["diffSummary"] == {
        "added_elements": 1,
        "removed_elements": 1,
        "modified_elements": 1,
        "added_relations": 1,
        "removed_relations": 0,
        "modified_relations": 0,
    }
    assert out["modChange"] == {"before": "Old", "after": "New"}
    assert "seh review-run m5-playback-feedback" in out["cmd"]
    assert '--reviewer "Jane `"Lead`" Doe"' in out["cmd"]
    assert "--outcome changes_requested" in out["cmd"]
    assert '--native-report "reports/native/comparison.json"' in out["cmd"]


def test_workbench_server_rejects_port_already_in_use() -> None:
    """Binding a second workbench server on an active port must fail clearly (including on Windows)."""
    from seh import workbench

    args = SimpleNamespace(
        workcopy=None,
        records=Path("needs/generic-system.json"),
        results=[],
        variants=None,
        budgets=None,
        trade_offs=None,
        resources=None,
        mapping=None,
        impact_element=None,
        deployment=False,
        require_within_budget=False,
        native_report=None,
        compare_workcopy=None,
        compare_reference=False,
        port=0,
    )
    first = workbench.server(REPO, args)
    try:
        busy_args = SimpleNamespace(**{**vars(args), "port": first.server_port})
        with pytest.raises(InspectionError, match="already in use"):
            workbench.server(REPO, busy_args)
    finally:
        first.server_close()
