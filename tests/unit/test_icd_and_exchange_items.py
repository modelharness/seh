"""Unit and integration tests for add_exchange_item and automated ICD generation."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import capellambse
import pytest

from seh import changes, cli, evidence, icd, lifecycle
from seh.inspection import InspectionError, hashes
from seh.mcp_server import SehMcpServer

REPO = Path(__file__).resolve().parents[2]
LA_DATA_PKG = "45652583-9882-4e8d-9e91-c85c535a29a9"
LA_UNTYPED_EX = "d791feab-e06d-5385-8f38-dcc5729fc994"  # System Exchange 1 (untyped on Generic System)


def _records_for(targets: list[str]) -> dict:
    return {
        "schema_version": 1,
        "sources": [
            {
                "id": "SRC-ICD",
                "status": "draft",
                "kind": "user_statement",
                "locator": "test:icd",
                "excerpt": "Define structured interface payloads for cabin notifications.",
            }
        ],
        "assumptions": [],
        "needs": [
            {
                "id": "NEED-ICD",
                "status": "draft",
                "statement": "Cabin notifications need typed interface contracts.",
                "source_ids": ["SRC-ICD"],
                "assumption_ids": [],
            }
        ],
        "requirements": [
            {
                "id": "REQ-ICD",
                "status": "draft",
                "statement": "Decompression notifications shall convey a typed EVENT ExchangeItem.",
                "need_ids": ["NEED-ICD"],
                "source_ids": ["SRC-ICD"],
                "assumption_ids": [],
                "acceptance_criteria": ["ExchangeItem is attached to the functional exchange and appears in the ICD."],
            }
        ],
        "decisions": [],
        "links": [
            {
                "id": f"LINK-{idx}",
                "status": "draft",
                "record_id": "REQ-ICD",
                "model_id": uid,
                "relation": "candidate_target",
                "rationale": "Target for ICD typing.",
            }
            for idx, uid in enumerate(targets, 1)
        ],
    }


def _isolated_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text((REPO / "config/model.toml").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "config/model-manifest.json").write_text(
        (REPO / "config/model-manifest.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    model_dst = root / "model/Generic System"
    model_dst.parent.mkdir(parents=True)
    import shutil
    shutil.copytree(REPO / "model/Generic System", model_dst)
    return root


def test_add_exchange_item_validation_execution_reload_and_icd(tmp_path: Path) -> None:
    root = _isolated_repo(tmp_path)
    lifecycle.prepare(root, "base")
    ctx = evidence.model_context(root, "base")

    # 1. Reject non-DataPkg / non-InterfacePkg parent.
    bad_records = _records_for([LA_UNTYPED_EX])
    bad_prop = {
        "schema_version": 1,
        "id": "PROP-BAD",
        "status": "draft",
        "base_digest": ctx["base_digest"],
        "evidence_digest": evidence.digest(bad_records),
        "requirement_ids": ["REQ-ICD"],
        "affected_ids": [LA_UNTYPED_EX],
        "operations": [
            {
                "id": "OP-1",
                "action": "add_exchange_item",
                "parent_id": LA_UNTYPED_EX,
                "name": "BadParentItem",
                "description": "Should fail because parent is not a DataPkg or InterfacePkg",
                "mechanism": "EVENT",
            }
        ],
        "rationale": "Negative validation test.",
        "expected_checks": ["Validation fails"],
        "review_required": True,
    }
    res_bad = evidence.validate_proposal(bad_prop, bad_records, ctx)
    assert res_bad["passed"] is False
    assert any("DataPkg or InterfacePkg" in err for err in res_bad["errors"])

    # 2. Valid proposal: create ExchangeItem in LA DataPkg and attach to existing FunctionalExchange.
    records = _records_for([LA_DATA_PKG, LA_UNTYPED_EX])
    proposal = {
        "schema_version": 1,
        "id": "PROP-EI-01",
        "status": "draft",
        "base_digest": ctx["base_digest"],
        "evidence_digest": evidence.digest(records),
        "requirement_ids": ["REQ-ICD"],
        "affected_ids": [LA_DATA_PKG, LA_UNTYPED_EX],
        "operations": [
            {
                "id": "OP-EI-1",
                "action": "add_exchange_item",
                "parent_id": LA_DATA_PKG,
                "name": "Cabin Decompression Alert",
                "description": "Structured event payload for cabin decompression warning.",
                "mechanism": "EVENT",
                "exchange_ids": [LA_UNTYPED_EX],
            }
        ],
        "rationale": "Type the LA decompression notification exchange.",
        "expected_checks": ["Reload verified", "Unrelated elements preserved"],
        "review_required": True,
    }
    assert evidence.validate_proposal(proposal, records, ctx)["passed"] is True

    receipt = changes.apply_change(root, records, proposal, "typed", workcopy="base", allow_draft=True)
    assert receipt["status"] == "applied_experimental"
    assert receipt["checks"]["existing_elements_preserved"] is True
    created_id = receipt["outcomes"][0]["id"]
    assert receipt["outcomes"][0]["mechanism"] == "EVENT"
    assert receipt["outcomes"][0]["exchange_ids"] == [LA_UNTYPED_EX]

    # Idempotent retry succeeds without error.
    retry = changes.apply_change(root, records, proposal, "typed", workcopy="base", allow_draft=True)
    assert retry["status"] == "already_applied"

    # Reload via py-capellambse confirms persistence.
    reloaded = capellambse.MelodyModel(root / "work/typed/project/Generic System.aird")
    ei_obj = reloaded.by_uuid(created_id)
    assert ei_obj.name == "Cabin Decompression Alert"
    fx_obj = reloaded.by_uuid(LA_UNTYPED_EX)
    assert created_id in {item.uuid for item in fx_obj.exchanged_items}

    # Extract & generate ICD before vs after: untyped count drops by 1 and new item appears!
    icd_before = icd.extract_icd(root, workcopy="base")
    icd_after = icd.extract_icd(root, workcopy="typed", records=records)
    assert icd_after["summary"]["exchange_item_count"] == icd_before["summary"]["exchange_item_count"] + 1
    assert icd_after["summary"]["typed_functional_exchange_count"] == icd_before["summary"]["typed_functional_exchange_count"] + 1
    assert icd_after["summary"]["untyped_functional_exchange_count"] == icd_before["summary"]["untyped_functional_exchange_count"] - 1

    fx_entry = next(f for f in icd_after["functional_exchanges"] if f["id"] == LA_UNTYPED_EX)
    assert fx_entry["typed"] is True
    assert fx_entry["exchange_items"][0]["id"] == created_id
    assert fx_entry["linked_records"][0]["record_id"] == "REQ-ICD"

    # Publish ICD artifacts under reports/ and verify JSON, Markdown, and CSV.
    rec_file = root / "records.json"
    rec_file.write_text(json.dumps(records), encoding="utf-8")
    pub = icd.generate(root, Path("reports/icd-typed"), workcopy="typed", records_path=Path("records.json"))
    assert pub["passed"] is True
    assert (root / pub["outputs"]["json"]).is_file()
    md_text = (root / pub["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "Cabin Decompression Alert" in md_text
    assert "## ExchangeItem Data Dictionary" in md_text
    assert "## Explicit Interface Gaps" in md_text

    csv_text = (root / pub["outputs"]["csv"]).read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert any(r["id"] == LA_UNTYPED_EX and r["typed"] == "true" and "Cabin Decompression Alert" in r["exchange_items"] for r in rows)

    # Cannot overwrite existing reports directory.
    with pytest.raises(InspectionError, match="new directory under reports/"):
        icd.generate(root, Path("reports/icd-typed"), workcopy="typed")


def test_icd_cli_and_mcp_on_reference_model(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Read-only reference check via MCP tool (source hashes must stay identical).
    ref_dir = REPO / "model/Generic System"
    before = hashes(ref_dir)

    srv = SehMcpServer(REPO)
    resp = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "seh_extract_icd", "arguments": {"include_details": False}},
        }
    )
    assert resp is not None and resp["result"]["isError"] is False
    payload = resp["result"]["structuredContent"]
    assert payload["summary"]["exchange_item_count"] == 3
    assert payload["summary"]["functional_exchange_count"] == 8
    assert payload["summary"]["physical_link_count"] == 2
    assert payload["summary"]["untyped_functional_exchange_count"] == 4
    assert "functional_exchanges" not in payload  # compact mode omits large arrays

    # CLI generate-icd on isolated repo
    root = _isolated_repo(tmp_path)
    code = cli.main(["generate-icd", "--project-root", str(root), "--output", "reports/ref-icd", "--json"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is True
    assert (root / "reports/ref-icd/ICD.md").is_file()
    assert (root / "reports/ref-icd/interfaces.csv").is_file()
    assert hashes(ref_dir) == before
