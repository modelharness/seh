"""Unit and CLI tests for OMG ReqIF 1.2 import and export."""
from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from seh import cli, evidence, reqif
from seh.inspection import InspectionError
from seh.mcp_server import SehMcpServer

REPO = Path(__file__).resolve().parents[2]


def _sample_records() -> dict:
    return {
        "schema_version": 1,
        "sources": [
            {
                "id": "SRC-001",
                "status": "accepted",
                "kind": "user_statement",
                "locator": "interview:2026-04-01#L12",
                "excerpt": "System shall report playback fault status within 500 ms.",
                "review": {
                    "reviewer": "Lead Systems Engineer",
                    "date": "2026-04-02",
                    "rationale": "Confirmed with cabin crew operations.",
                },
            }
        ],
        "assumptions": [
            {
                "id": "ASM-001",
                "status": "draft",
                "statement": "Seat display refresh rate is at least 30 Hz.",
                "source_ids": ["SRC-001"],
                "resolution_question": "Verify display controller datasheet.",
            }
        ],
        "needs": [
            {
                "id": "NEED-001",
                "status": "accepted",
                "statement": "Passengers and cabin crew need immediate visibility of playback faults.",
                "source_ids": ["SRC-001"],
                "assumption_ids": [],
                "review": {
                    "reviewer": "Lead Systems Engineer",
                    "date": "2026-04-02",
                    "rationale": "Matches operational need.",
                },
            }
        ],
        "requirements": [
            {
                "id": "REQ-001",
                "status": "accepted",
                "statement": "The IFE system shall display playback fault feedback within 500 ms.",
                "need_ids": ["NEED-001"],
                "source_ids": ["SRC-001"],
                "assumption_ids": ["ASM-001"],
                "acceptance_criteria": [
                    "Fault banner appears on seat display within 500 ms of stream loss.",
                    "Fault event is logged to maintenance telemetry.",
                ],
                "review": {
                    "reviewer": "Lead Systems Engineer",
                    "date": "2026-04-02",
                    "rationale": "Testable and unambiguous.",
                },
            }
        ],
        "decisions": [
            {
                "id": "DEC-001",
                "status": "draft",
                "question": "Select fault notification transport mechanism",
                "alternatives": ["Push event over Cabin Bus", "1 Hz seat polling"],
                "selected_alternative": "Push event over Cabin Bus",
                "rationale": "Meets 500 ms latency with lower bus traffic.",
                "source_ids": ["SRC-001"],
                "assumption_ids": ["ASM-001"],
            }
        ],
        "links": [
            {
                "id": "LINK-001",
                "status": "accepted",
                "record_id": "REQ-001",
                "model_id": "faf3223f-3f47-4ad6-9c58-353b34e1a30f",
                "relation": "allocated_to",
                "rationale": "Allocated to LA playback feedback function.",
                "review": {
                    "reviewer": "Lead Systems Engineer",
                    "date": "2026-04-02",
                    "rationale": "Matches LA baseline.",
                },
            }
        ],
    }


def test_reqif_roundtrip_is_deterministic_and_enforces_draft_governance(tmp_path: Path) -> None:
    records = _sample_records()
    xml_a = reqif.build_reqif_xml(records, title="IFE Playback Spec")
    xml_b = reqif.build_reqif_xml(records, title="IFE Playback Spec")
    assert xml_a == xml_b
    root_el = ET.fromstring(xml_a)
    assert root_el.tag == f"{{{reqif.REQIF_NS}}}REQ-IF"

    out_reqif = tmp_path / "ife.reqif"
    res = reqif.export_reqif(records, out_reqif, title="IFE Playback Spec")
    assert res["passed"] is True
    assert res["reqif_version"] == "1.2"
    assert res["counts"]["requirements"] == 1
    assert res["counts"]["links"] == 1

    # Refuses to overwrite existing file by default.
    with pytest.raises(InspectionError, match="already exists"):
        reqif.export_reqif(records, out_reqif)

    parsed = reqif.parse_reqif(out_reqif)
    assert parsed["passed"] is True
    imported = parsed["records"]
    assert evidence.schema_errors(imported, "records") == []

    # All collections round-trip cleanly.
    for group in ("sources", "assumptions", "needs", "requirements", "decisions", "links"):
        assert [r["id"] for r in imported[group]] == [r["id"] for r in records[group]]
        # Governance rule: newly imported items MUST be draft with no fabricated review!
        for row in imported[group]:
            assert row["status"] == "draft"
            assert "review" not in row

    req_row = imported["requirements"][0]
    assert req_row["need_ids"] == ["NEED-001"]
    assert req_row["source_ids"] == ["SRC-001"]
    assert req_row["assumption_ids"] == ["ASM-001"]
    assert req_row["acceptance_criteria"] == records["requirements"][0]["acceptance_criteria"]
    assert imported["links"][0]["model_id"] == "faf3223f-3f47-4ad6-9c58-353b34e1a30f"
    assert imported["links"][0]["relation"] == "allocated_to"


def test_import_external_doors_style_reqif_and_merge(tmp_path: Path) -> None:
    external_xml = """<?xml version="1.0" encoding="UTF-8"?>
<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <THE-HEADER>
    <REQ-IF-HEADER IDENTIFIER="_hdr1">
      <CREATION-TIME>2026-04-01T10:00:00Z</CREATION-TIME>
      <REQ-IF-VERSION>1.2</REQ-IF-VERSION>
      <SOURCE-TOOL-ID>DOORS-Next</SOURCE-TOOL-ID>
      <TITLE>Cabin Safety Requirements</TITLE>
    </REQ-IF-HEADER>
  </THE-HEADER>
  <CORE-CONTENT>
    <REQ-IF-CONTENT>
      <DATATYPES>
        <DATATYPE-DEFINITION-STRING IDENTIFIER="_dt_str" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="String" MAX-LENGTH="4096"/>
        <DATATYPE-DEFINITION-XHTML IDENTIFIER="_dt_xh" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="XHTML"/>
      </DATATYPES>
      <SPEC-TYPES>
        <SPEC-OBJECT-TYPE IDENTIFIER="_t_req" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="Requirement">
          <SPEC-ATTRIBUTES>
            <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_a_fid" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="ReqIF.ForeignID">
              <TYPE><DATATYPE-DEFINITION-STRING-REF>_dt_str</DATATYPE-DEFINITION-STRING-REF></TYPE>
            </ATTRIBUTE-DEFINITION-STRING>
            <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="_a_txt" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="ReqIF.Text">
              <TYPE><DATATYPE-DEFINITION-XHTML-REF>_dt_xh</DATATYPE-DEFINITION-XHTML-REF></TYPE>
            </ATTRIBUTE-DEFINITION-XHTML>
          </SPEC-ATTRIBUTES>
        </SPEC-OBJECT-TYPE>
        <SPEC-OBJECT-TYPE IDENTIFIER="_t_need" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="Stakeholder Need">
          <SPEC-ATTRIBUTES>
            <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_a_nfid" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="ReqIF.ForeignID">
              <TYPE><DATATYPE-DEFINITION-STRING-REF>_dt_str</DATATYPE-DEFINITION-STRING-REF></TYPE>
            </ATTRIBUTE-DEFINITION-STRING>
            <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="_a_ntxt" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="ReqIF.Text">
              <TYPE><DATATYPE-DEFINITION-XHTML-REF>_dt_xh</DATATYPE-DEFINITION-XHTML-REF></TYPE>
            </ATTRIBUTE-DEFINITION-XHTML>
          </SPEC-ATTRIBUTES>
        </SPEC-OBJECT-TYPE>
        <SPEC-RELATION-TYPE IDENTIFIER="_rt_sat" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="Satisfies"/>
      </SPEC-TYPES>
      <SPEC-OBJECTS>
        <SPEC-OBJECT IDENTIFIER="_obj_n1" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="STK-10">
          <VALUES>
            <ATTRIBUTE-VALUE-STRING THE-VALUE="STK-10">
              <DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>_a_nfid</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION>
            </ATTRIBUTE-VALUE-STRING>
            <ATTRIBUTE-VALUE-XHTML>
              <DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>_a_ntxt</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
              <THE-VALUE><xhtml:div><xhtml:p>Cabin crew must override entertainment audio during PA announcements.</xhtml:p></xhtml:div></THE-VALUE>
            </ATTRIBUTE-VALUE-XHTML>
          </VALUES>
          <TYPE><SPEC-OBJECT-TYPE-REF>_t_need</SPEC-OBJECT-TYPE-REF></TYPE>
        </SPEC-OBJECT>
        <SPEC-OBJECT IDENTIFIER="_obj_r1" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="DOORS-42">
          <VALUES>
            <ATTRIBUTE-VALUE-STRING THE-VALUE="DOORS-42">
              <DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>_a_fid</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION>
            </ATTRIBUTE-VALUE-STRING>
            <ATTRIBUTE-VALUE-XHTML>
              <DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>_a_txt</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
              <THE-VALUE><xhtml:div><xhtml:p>IFE shall mute passenger audio within <xhtml:b>100 ms</xhtml:b> of PA trigger.</xhtml:p></xhtml:div></THE-VALUE>
            </ATTRIBUTE-VALUE-XHTML>
          </VALUES>
          <TYPE><SPEC-OBJECT-TYPE-REF>_t_req</SPEC-OBJECT-TYPE-REF></TYPE>
        </SPEC-OBJECT>
        <SPEC-OBJECT IDENTIFIER="_obj_dup" LAST-CHANGE="2026-04-01T10:00:00Z" LONG-NAME="REQ-001">
          <VALUES>
            <ATTRIBUTE-VALUE-STRING THE-VALUE="REQ-001">
              <DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>_a_fid</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION>
            </ATTRIBUTE-VALUE-STRING>
            <ATTRIBUTE-VALUE-XHTML>
              <DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>_a_txt</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
              <THE-VALUE><xhtml:div><xhtml:p>Conflicting text that must NOT overwrite accepted REQ-001.</xhtml:p></xhtml:div></THE-VALUE>
            </ATTRIBUTE-VALUE-XHTML>
          </VALUES>
          <TYPE><SPEC-OBJECT-TYPE-REF>_t_req</SPEC-OBJECT-TYPE-REF></TYPE>
        </SPEC-OBJECT>
      </SPEC-OBJECTS>
      <SPEC-RELATIONS>
        <SPEC-RELATION IDENTIFIER="_rel1" LAST-CHANGE="2026-04-01T10:00:00Z">
          <TYPE><SPEC-RELATION-TYPE-REF>_rt_sat</SPEC-RELATION-TYPE-REF></TYPE>
          <SOURCE><SPEC-OBJECT-REF>_obj_r1</SPEC-OBJECT-REF></SOURCE>
          <TARGET><SPEC-OBJECT-REF>_obj_n1</SPEC-OBJECT-REF></TARGET>
        </SPEC-RELATION>
      </SPEC-RELATIONS>
    </REQ-IF-CONTENT>
  </CORE-CONTENT>
</REQ-IF>
"""
    ext_file = tmp_path / "doors.reqif"
    ext_file.write_text(external_xml, encoding="utf-8")

    # Standalone import
    standalone = reqif.parse_reqif(ext_file)
    assert evidence.schema_errors(standalone["records"], "records") == []
    r42 = next(r for r in standalone["records"]["requirements"] if r["id"] == "DOORS-42")
    assert r42["status"] == "draft"
    assert "100 ms" in r42["statement"]
    assert r42["need_ids"] == ["STK-10"]
    assert r42["source_ids"] == ["SRC-DOORS-42"]
    assert r42["acceptance_criteria"][0].startswith("TBD:")

    # Merge into existing accepted records — existing REQ-001 must stay untouched & accepted!
    base = _sample_records()
    merged = reqif.parse_reqif(ext_file, existing_records=base)
    assert evidence.schema_errors(merged["records"], "records") == []
    assert "REQ-001" in merged["summary"]["skipped_ids"]
    req1 = next(r for r in merged["records"]["requirements"] if r["id"] == "REQ-001")
    assert req1["status"] == "accepted"
    assert req1["statement"] == base["requirements"][0]["statement"]
    assert any(r["id"] == "DOORS-42" and r["status"] == "draft" for r in merged["records"]["requirements"])


def test_cli_and_mcp_reqif_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text('[reference_model]\nname = "Demo"\n', encoding="utf-8")
    rec_path = root / "records.json"
    rec_path.write_text(json.dumps(_sample_records()), encoding="utf-8")

    # CLI export-reqif
    code = cli.main(["export-reqif", "--project-root", str(root), "--records", "records.json", "--output", "out.reqif", "--json"])
    assert code == 0
    exp_out = json.loads(capsys.readouterr().out)
    assert exp_out["passed"] is True
    assert (root / "out.reqif").is_file()

    # CLI import-reqif
    code = cli.main(["import-reqif", "--project-root", str(root), "--input", "out.reqif", "--output", "imported.json", "--json"])
    assert code == 0
    imp_out = json.loads(capsys.readouterr().out)
    assert imp_out["passed"] is True
    assert imp_out["imported_counts"]["requirements"] == 1

    # MCP seh_export_reqif and seh_import_reqif
    srv = SehMcpServer(root)
    r1 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "seh_export_reqif", "arguments": {"records_path": "records.json", "output": "mcp.reqif"}},
        }
    )
    assert r1 is not None and r1["result"]["isError"] is False
    assert (root / "mcp.reqif").is_file()

    r2 = srv.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "seh_import_reqif", "arguments": {"input_path": "mcp.reqif", "output": "mcp-imported.json"}},
        }
    )
    assert r2 is not None and r2["result"]["isError"] is False
    assert r2["result"]["structuredContent"]["imported_counts"]["links"] == 1
