"""Unit and stdio subprocess tests for the zero-dependency SEH MCP server."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from seh.mcp_server import PROTOCOL_VERSION, SERVER_NAME, SehMcpServer

REPO = Path(__file__).resolve().parents[2]
TARGET_UUID = "1f1c01c1-52ae-5e71-ac6b-30954315dcee"  # Generic System Logical Function 1


@pytest.fixture(scope="module")
def server() -> SehMcpServer:
    return SehMcpServer(REPO)


def test_mcp_protocol_lifecycle_and_governance_boundaries(server: SehMcpServer) -> None:
    init = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None
    assert init["result"]["protocolVersion"] == PROTOCOL_VERSION
    assert init["result"]["serverInfo"]["name"] == SERVER_NAME
    assert "tools" in init["result"]["capabilities"]
    assert "resources" in init["result"]["capabilities"]

    # Notifications (no id) must produce no response.
    assert server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"}) == {"jsonrpc": "2.0", "id": 2, "result": {}}

    tools_resp = server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert tools_resp is not None
    tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
    assert {"seh_inspect", "seh_impact", "seh_context_slice", "seh_validate_records", "seh_plan_layer", "seh_plan_refactor"} <= set(tools)
    # Human review attestation and model-mutating commands must remain excluded from autonomous MCP execution.
    for forbidden in ("seh_review_run", "seh_apply_change", "seh_update_model"):
        assert forbidden not in tools
    assert tools["seh_inspect"]["annotations"]["readOnlyHint"] is True
    assert tools["seh_context_slice"]["annotations"]["readOnlyHint"] is True

    # Unknown method & unknown tool return JSON-RPC errors.
    bad_method = server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "unknown/method"})
    assert bad_method is not None and bad_method["error"]["code"] == -32601
    bad_tool = server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "missing"}})
    assert bad_tool is not None and bad_tool["error"]["code"] == -32602


def test_mcp_resources_and_read_only_tools(server: SehMcpServer) -> None:
    res_list = server.handle_request({"jsonrpc": "2.0", "id": 10, "method": "resources/list"})
    assert res_list is not None
    uris = {r["uri"] for r in res_list["result"]["resources"]}
    assert {"seh://config/model", "seh://config/publication", "seh://docs/modelling-guideline", "seh://model/summary"} <= uris

    cfg = server.handle_request(
        {"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": "seh://config/model"}}
    )
    assert cfg is not None
    assert "Generic System" in cfg["result"]["contents"][0]["text"]

    # Context slice by requirement ID returns bounded subgraph + linked evidence.
    sliced = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "seh_context_slice",
                "arguments": {
                    "requirement_id": "REQ-001",
                    "records_path": "needs/generic-system.json",
                    "depth": 2,
                    "max_nodes": 40,
                },
            },
        }
    )
    assert sliced is not None
    assert sliced["result"]["isError"] is False
    data = sliced["result"]["structuredContent"]
    assert TARGET_UUID in data["seeds"]
    assert data["node_count"] <= 40
    assert data["total_model_nodes"] > data["node_count"]
    assert data["linked_evidence"]["requirement"]["id"] == "REQ-001"

    # Validate records returns structured JSON without error.
    val = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {"name": "seh_validate_records", "arguments": {"records_path": "needs/generic-system.json"}},
        }
    )
    assert val is not None
    assert val["result"]["isError"] is False
    assert val["result"]["structuredContent"]["passed"] is True

    # Invalid UUID returns tool-level isError=True without crashing the server.
    err = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {"name": "seh_impact", "arguments": {"model_id": "nonexistent-uuid"}},
        }
    )
    assert err is not None
    assert err["result"]["isError"] is True
    assert "Unknown semantic UUID" in err["result"]["content"][0]["text"]


def test_mcp_stdio_framing_and_subprocess(server: SehMcpServer) -> None:
    # In-memory stdio stream test including parse error recovery.
    stdin = io.StringIO(
        "{not json\n"
        + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        + "\n"
    )
    stdout = io.StringIO()
    server.serve(stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}

    # Live subprocess stdio handshake.
    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]
    ) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "seh.mcp_server", "--project-root", str(REPO)],
        input=requests,
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(responses) == 2
    assert responses[0]["id"] == 1
    assert responses[1]["id"] == 2
    assert len(responses[1]["result"]["tools"]) == 19


def test_mcp_prompts_only_reference_registered_tools(server: SehMcpServer) -> None:
    import re

    tools_resp = server.handle_request({"jsonrpc": "2.0", "id": 20, "method": "tools/list"})
    assert tools_resp is not None
    registered = {t["name"] for t in tools_resp["result"]["tools"]}

    prompts_resp = server.handle_request({"jsonrpc": "2.0", "id": 21, "method": "prompts/list"})
    assert prompts_resp is not None
    prompts = prompts_resp["result"]["prompts"]
    assert len(prompts) == 5

    sample_args: dict[str, dict[str, str]] = {
        "seh_elicit_need": {"need_statement": "Preserve battery life", "source_locator": "interview-1"},
        "seh_decompose_layer": {"requirement_id": "REQ-001", "target_layer": "LA", "records_path": "needs/generic-system.json"},
        "seh_compare_alternatives": {
            "requirement_id": "REQ-001",
            "records_path": "needs/generic-system.json",
            "resources_path": "decisions/generic-system-resources.json",
        },
        "seh_impact_review": {"model_id": TARGET_UUID, "records_path": "needs/generic-system.json"},
        "seh_quality_remediation": {
            "records_path": "needs/generic-system.json",
            "resources_path": "decisions/generic-system-resources.json",
        },
    }
    for pdef in prompts:
        pname = pdef["name"]
        got = server.handle_request(
            {"jsonrpc": "2.0", "id": 22, "method": "prompts/get", "params": {"name": pname, "arguments": sample_args[pname]}}
        )
        assert got is not None and "result" in got
        text = got["result"]["messages"][0]["content"]["text"]
        referenced = set(re.findall(r"`(seh_[a-z0-9_]+)`", text))
        assert referenced, f"Prompt {pname} should reference at least one SEH MCP tool"
        assert referenced <= registered, f"Prompt {pname} references unknown tools: {sorted(referenced - registered)}"
