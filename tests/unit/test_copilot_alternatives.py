"""Tests for Priority #3: MCP Copilot Prompts and Multi-Alternative Architecture Comparison."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import shutil

from seh import alternatives, cli, evidence, mcp_server

REPO = Path(__file__).resolve().parents[2]


def _make_allocated_proposal(base_proposal: dict) -> dict:
    """Create a cleaner competing proposal that allocates Logical Function 4 and realizes System Function 1."""
    prop = deepcopy(base_proposal)
    prop["id"] = "PROP-GENERIC-ALT-CLEAN"
    prop["rationale"] = "Add Logical Function 4 allocated to Logical Component 1 and realizing System Function 1."
    prop["affected_ids"] = sorted(
        set(prop["affected_ids"])
        | {"4ceba837-51db-5fa7-9525-7cddb9944780", "0e6d4d02-b1e8-5a29-a11f-dffdf52b7ee2"}
    )
    prop["operations"].extend(
        [
            {
                "id": "OP-002",
                "action": "allocate_function",
                "component_id": "4ceba837-51db-5fa7-9525-7cddb9944780",  # Logical Component 1
                "function_id": "@OP-001",
            },
            {
                "id": "OP-003",
                "action": "add_realization",
                "realizing_id": "@OP-001",
                "realized_id": "0e6d4d02-b1e8-5a29-a11f-dffdf52b7ee2",  # System Function 1
            },
        ]
    )
    return prop


def test_mcp_copilot_prompts_list_get_and_validation() -> None:
    server = mcp_server.SehMcpServer(REPO)

    init_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert "prompts" in init_resp["result"]["capabilities"]

    list_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "prompts/list"})
    assert list_resp is not None
    prompts = list_resp["result"]["prompts"]
    names = {p["name"] for p in prompts}
    assert names == {
        "seh_elicit_need",
        "seh_decompose_layer",
        "seh_compare_alternatives",
        "seh_impact_review",
        "seh_quality_remediation",
    }

    # Fetch each prompt with valid arguments
    cases = [
        ("seh_elicit_need", {"need_statement": "Support graceful degradation under link loss", "source_locator": "brief:1"}),
        ("seh_decompose_layer", {"requirement_id": "REQ-001", "target_layer": "LA"}),
        ("seh_compare_alternatives", {"requirement_id": "REQ-001", "records_path": "needs/generic-system.json", "resources_path": "decisions/generic-system-resources.json"}),
        ("seh_impact_review", {"model_id": "1f1c01c1-52ae-5e71-ac6b-30954315dcee", "depth": 2}),
        ("seh_quality_remediation", {"records_path": "needs/generic-system.json", "resources_path": "decisions/generic-system-resources.json"}),
    ]
    for idx, (pname, pargs) in enumerate(cases, start=10):
        resp = server.handle_request({"jsonrpc": "2.0", "id": idx, "method": "prompts/get", "params": {"name": pname, "arguments": pargs}})
        assert resp is not None
        assert "result" in resp
        msgs = resp["result"]["messages"]
        assert len(msgs) == 1
        assert msgs[0]["role"] == "user"
        assert msgs[0]["content"]["type"] == "text"
        assert len(msgs[0]["content"]["text"]) > 80

    # Missing required argument -> JSON-RPC error -32602
    bad_arg = server.handle_request({"jsonrpc": "2.0", "id": 50, "method": "prompts/get", "params": {"name": "seh_elicit_need", "arguments": {}}})
    assert bad_arg is not None and bad_arg["error"]["code"] == -32602

    # Unknown prompt -> JSON-RPC error -32602
    bad_name = server.handle_request({"jsonrpc": "2.0", "id": 51, "method": "prompts/get", "params": {"name": "seh_nope", "arguments": {}}})
    assert bad_name is not None and bad_name["error"]["code"] == -32602


def test_compare_alternatives_ephemeral_ranking_cli_and_mcp(tmp_path: Path) -> None:
    iso = tmp_path / "repo"
    for d in ("config", "model", "needs", "proposals", "decisions"):
        shutil.copytree(REPO / d, iso / d)

    # Add an explicit candidate_target link for Logical Component 1 in the isolated copy so allocation is traceable.
    rec_path = iso / "needs/generic-system.json"
    recs = json.loads(rec_path.read_text(encoding="utf-8"))
    recs["links"].append(
        {
            "id": "LINK-LC-001",
            "record_id": "REQ-001",
            "model_id": "4ceba837-51db-5fa7-9525-7cddb9944780",
            "relation": "candidate_target",
            "status": "draft",
            "rationale": "Candidate owning Logical Component 1 for REQ-001 refinement.",
        }
    )
    rec_path.write_text(json.dumps(recs, indent=2), encoding="utf-8")
    ev_digest = evidence.digest(recs)

    base_prop = json.loads((iso / "proposals/generic-system-proposal.json").read_text(encoding="utf-8"))
    base_prop["evidence_digest"] = ev_digest
    (iso / "proposals/generic-system-proposal.json").write_text(json.dumps(base_prop, indent=2), encoding="utf-8")
    clean_prop = _make_allocated_proposal(base_prop)
    clean_path = iso / "proposals/generic-system-alt-clean.json"
    clean_path.write_text(json.dumps(clean_prop, indent=2), encoding="utf-8")

    # 1. Core comparison with co-design resource study
    report = alternatives.compare_alternatives(
        iso,
        records_path=Path("needs/generic-system.json"),
        proposals=[
            ("unallocated-draft", Path("proposals/generic-system-proposal.json")),
            ("allocated-clean", Path("proposals/generic-system-alt-clean.json")),
        ],
        resources_path=Path("decisions/generic-system-resources.json"),
    )
    assert report["passed"] is True
    assert report["evaluated_count"] == 2
    assert report["failed_count"] == 0
    assert report["engineering_approval"] == "pending"
    # Ephemeral safety: no work/ directory was created in iso!
    assert not (iso / "work").exists()

    by_label = {a["label"]: a for a in report["alternatives"]}
    draft_alt = by_label["unallocated-draft"]
    clean_alt = by_label["allocated-clean"]
    assert "ARC-001" in draft_alt["quality"]["introduced_rules"]
    assert "ARC-001" not in clean_alt["quality"]["introduced_rules"]
    assert clean_alt["quality"]["score"] > draft_alt["quality"]["score"]
    assert report["advisory_ranking"] == ["allocated-clean", "unallocated-draft"]
    assert clean_alt["codesign"]["errors"] == 0
    assert clean_alt["codesign"]["worst_slack_ms"] == 6.5

    # Text & Markdown formatters
    txt = alternatives.format_text(report)
    assert "allocated-clean > unallocated-draft" in txt
    md = alternatives.format_markdown(report)
    assert "## SEH Multi-Alternative Comparison" in md
    assert "| **allocated-clean** |" in md

    # 2. Invalid 3rd alternative is recorded cleanly without aborting valid alternatives
    bad_prop = deepcopy(base_prop)
    bad_prop["base_digest"] = "0" * 64
    bad_path = iso / "proposals/generic-system-bad.json"
    bad_path.write_text(json.dumps(bad_prop, indent=2), encoding="utf-8")
    partial = alternatives.compare_alternatives(
        iso,
        records_path=Path("needs/generic-system.json"),
        proposals=[
            ("allocated-clean", Path("proposals/generic-system-alt-clean.json")),
            ("stale-bad", Path("proposals/generic-system-bad.json")),
        ],
    )
    assert partial["passed"] is False
    assert partial["evaluated_count"] == 1
    assert partial["failed_count"] == 1
    assert partial["advisory_ranking"] == ["allocated-clean"]

    # 3. CLI compare-alternatives writes Markdown output cleanly
    rc = cli.main(
        [
            "compare-alternatives",
            "--project-root", str(iso),
            "--records", "needs/generic-system.json",
            "--proposal", "unallocated=proposals/generic-system-proposal.json",
            "--proposal", "allocated=proposals/generic-system-alt-clean.json",
            "--resources", "decisions/generic-system-resources.json",
            "--format", "markdown",
            "--output", "reports/alt-compare.md",
        ]
    )
    assert rc == 0
    assert (iso / "reports/alt-compare.md").exists()
    assert not (iso / "work").exists()

    # 4. MCP tool seh_compare_alternatives works read-only over JSON-RPC
    server = mcp_server.SehMcpServer(iso)
    mcp_resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 88,
            "method": "tools/call",
            "params": {
                "name": "seh_compare_alternatives",
                "arguments": {
                    "records_path": "needs/generic-system.json",
                    "proposals": [
                        {"label": "unallocated", "path": "proposals/generic-system-proposal.json"},
                        {"label": "allocated", "path": "proposals/generic-system-alt-clean.json"},
                    ],
                    "resources_path": "decisions/generic-system-resources.json",
                },
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    payload = mcp_resp["result"]["structuredContent"]
    assert payload["advisory_ranking"] == ["allocated", "unallocated"]
    assert not (iso / "work").exists()
