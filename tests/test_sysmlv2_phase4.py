"""Phase 4 tests: Eclipse SysON OMG REST API bridge and zero-dependency SysML v2 LSP server."""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from seh import cli, inspection
from seh.backends.sysmlv2 import syson as syson_mod
from seh.backends.sysmlv2.lsp import read_lsp_message, serve_stdio, write_lsp_message
from seh.backends.sysmlv2.syson import SysONClient, compare_with_remote, pull_to_workcopy, push_workcopy
from seh.inspection import InspectionError

LOCAL_SYSML = """\
package AudioTypes {
    item def AudioFramePCM;
    port def AudioInPort {
        in item pcm : AudioFramePCM;
    }
}

package AudioDSP {
    private import AudioTypes::*;

    #hardware part audioDspNode {
        @seh::id { value = "sysml::dsp_node"; }
        attribute compute_mmac_s = 90 [MMAC/s];
    }

    part audioDsp {
        @seh::id { value = "sysml::dsp_subsys"; }
        port pcm_in : AudioInPort;
        perform action runFilter {
            @seh::id { value = "sysml::act_filter"; }
            attribute wcet_ms = 1.5 [ms];
        }
    }

    allocate audioDsp to audioDspNode;
}
"""

REMOTE_SYSML_UPDATED = LOCAL_SYSML.replace(
    "    allocate audioDsp to audioDspNode;\n",
    "    allocate audioDsp to audioDspNode;\n\n"
    "    part noiseCanceller {\n"
    '        @seh::id { value = "sysml::noise_canceller"; }\n'
    "    }\n",
)


class _MockSysONState:
    def __init__(self) -> None:
        self.textual_by_project: dict[str, str] = {"proj-ha": REMOTE_SYSML_UPDATED}
        self.elements_by_project: dict[str, list[dict[str, Any]]] = {
            "proj-elements-only": [
                {"@type": "PartDefinition", "@id": "omg-part-1", "name": "Controller"},
                {"@type": "ActionUsage", "@id": "omg-act-1", "name": "controlLoop"},
            ]
        }
        self.pushed_commits: list[dict[str, Any]] = []
        self.last_auth_header: str | None = None

    def transport(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        self.last_auth_header = headers.get("Authorization")
        if method == "GET":
            if path == "/capabilities":
                return 200, {"Content-Type": "application/json"}, json.dumps(
                    {"supports_commit_creation": True, "server": "mock-omg-v2"}
                ).encode("utf-8")
            if path == "/projects":
                return 200, {"Content-Type": "application/json"}, json.dumps(
                    [
                        {"@id": "proj-ha", "name": "Hearing Aid SysON"},
                        {"@id": "proj-elements-only", "name": "OMG Elements Demo"},
                    ]
                ).encode("utf-8")
            if path == "/projects/proj-ha":
                return 200, {"Content-Type": "application/json"}, json.dumps({"@id": "proj-ha", "name": "Hearing Aid SysON"}).encode("utf-8")
            if path == "/projects/proj-elements-only":
                return 200, {"Content-Type": "application/json"}, json.dumps({"@id": "proj-elements-only", "name": "OMG Elements Demo"}).encode("utf-8")
            if path == "/projects/proj-ha/commits":
                return 200, {"Content-Type": "application/json"}, json.dumps([{"@id": "commit-001"}, {"@id": "commit-002"}]).encode("utf-8")
            if path == "/projects/proj-elements-only/commits":
                return 200, {"Content-Type": "application/json"}, json.dumps([{"@id": "commit-e1"}]).encode("utf-8")
            if path in ("/projects/proj-ha/commits/commit-002/textual", "/projects/proj-ha/commits/commit-pushed-1/textual"):
                return 200, {"Content-Type": "text/plain; charset=utf-8"}, self.textual_by_project["proj-ha"].encode("utf-8")
            if path == "/projects/proj-elements-only/commits/commit-e1/elements":
                return 200, {"Content-Type": "application/json"}, json.dumps(self.elements_by_project["proj-elements-only"]).encode("utf-8")
            return 404, {"Content-Type": "application/json"}, json.dumps({"error": f"Not found: {path}"}).encode("utf-8")
        if method == "POST" and path.endswith("/commits"):
            payload = json.loads((body or b"{}").decode("utf-8"))
            self.pushed_commits.append(payload)
            return 201, {"Content-Type": "application/json"}, json.dumps(
                {"@id": f"commit-pushed-{len(self.pushed_commits)}", "status": "created"}
            ).encode("utf-8")
        return 405, {"Content-Type": "application/json"}, b'{"error":"Method not allowed"}'


def _init_local_sysml_repo(root: Path) -> None:
    (root / "model").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "model/audio_dsp.sysml").write_text(LOCAL_SYSML, encoding="utf-8")
    h = inspection.hashes(root / "model")
    (root / "config/model-manifest.json").write_text(
        json.dumps({"files": [{"path": f"model/{k}", "sha256": v} for k, v in h.items()]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / "config/model.toml").write_text(
        "[reference_model]\n"
        'backend = "sysmlv2"\n'
        'name = "Audio DSP SysML v2"\n'
        'entrypoint = "model/audio_dsp.sysml"\n'
        'manifest = "config/model-manifest.json"\n\n'
        "[workspace]\n"
        'work_directory = "work"\n'
        'reports_directory = "reports"\n',
        encoding="utf-8",
    )


def test_syson_rest_pull_diff_push_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_local_sysml_repo(tmp_path)
    state = _MockSysONState()
    base_url = "https://syson.example.test/api/rest"
    client = SysONClient(base_url, token="test-secret-token", transport=state.transport)

    # 1. List projects + verify Bearer token forwarding
    projects = client.list_projects()
    assert len(projects) == 2
    assert state.last_auth_header == "Bearer test-secret-token"

    # 2. Pull textual SysML v2 from Eclipse SysON into isolated workcopy
    pull_receipt = pull_to_workcopy(tmp_path, client, "proj-ha", "syson-pulled")
    assert pull_receipt["commit_id"] == "commit-002"
    assert pull_receipt["syntax_valid"] is True
    assert pull_receipt["quality_score"] == 100
    assert (tmp_path / "work/syson-pulled/syson-sync.json").is_file()
    # Reference model untouched
    assert "noiseCanceller" not in (tmp_path / "model/audio_dsp.sysml").read_text(encoding="utf-8")

    # 3. Fallback OMG JSON elements -> canonical .sysml rendering when /textual returns 404
    pull_fallback = pull_to_workcopy(tmp_path, client, "proj-elements-only", "omg-fallback")
    assert pull_fallback["syntax_valid"] is True
    assert "part def Controller" in (tmp_path / "work/omg-fallback/project/model.sysml").read_text(encoding="utf-8")

    # 4. Compare local reference against remote SysON commit ephemerally
    diff_rep = compare_with_remote(tmp_path, client, "proj-ha")
    assert diff_rep["diff"]["summary"]["added_elements"] == 1
    assert diff_rep["diff"]["added_elements"][0]["name"] == "noiseCanceller"

    # 5. Push validated workcopy back to SysON (capability-gated, base-checked, read-back verified)
    push_receipt = push_workcopy(
        tmp_path,
        client,
        "proj-ha",
        "syson-pulled",
        message="Reviewed update",
        expected_base_commit_id="commit-002",
        confirm_remote_write=True,
    )
    assert push_receipt["remote_commit_id"] == "commit-pushed-1"
    assert push_receipt["readback_verified"] is True
    assert len(state.pushed_commits) == 1
    assert "model.sysml" in state.pushed_commits[0]["textualFiles"]
    assert (tmp_path / "work/syson-pulled/syson-push.json").is_file()

    # 6. CLI smoke test: syson-projects & syson-pull (with injected mock transport)
    real_cls = syson_mod.SysONClient
    monkeypatch.setattr(
        syson_mod,
        "SysONClient",
        lambda url, token=None, timeout=30.0: real_cls(url, token=token, timeout=timeout, transport=state.transport),
    )
    assert cli.main(["syson-projects", "--url", base_url, "--json"]) == 0
    out_ls = json.loads(capsys.readouterr().out)
    assert len(out_ls["projects"]) == 2
    assert cli.main(
        ["syson-pull", "--url", base_url, "--project-id", "proj-ha", "--destination", "cli-pulled", "--project-root", str(tmp_path), "--json"]
    ) == 0
    out_pull = json.loads(capsys.readouterr().out)
    assert out_pull["workcopy"] == "cli-pulled"
    assert out_pull["quality_score"] == 100

    # 7. Refuses to push a broken/syntax-invalid workcopy!
    broken_file = tmp_path / "work/syson-pulled/project/model.sysml"
    broken_file.write_text("package Broken { ??? }\n", encoding="utf-8")
    st_path = tmp_path / "work/syson-pulled/state.json"
    st = json.loads(st_path.read_text(encoding="utf-8"))
    st["hashes"] = inspection.hashes(tmp_path / "work/syson-pulled/project")
    st_path.write_text(json.dumps(st), encoding="utf-8")
    with pytest.raises(InspectionError, match="Refusing to push workcopy"):
        push_workcopy(
            tmp_path,
            client,
            "proj-ha",
            "syson-pulled",
            expected_base_commit_id="commit-002",
            confirm_remote_write=True,
        )


def test_sysmlv2_lsp_stdio_diagnostics_symbols_hover_and_cross_file_definition(tmp_path: Path) -> None:
    types_uri = (tmp_path / "types.sysml").as_uri()
    dsp_uri = (tmp_path / "dsp.sysml").as_uri()

    types_text = (
        "package AudioTypes {\n"
        "    item def AudioFramePCM;\n"
        "    port def AudioInPort {\n"
        "        in item pcm : AudioFramePCM;\n"
        "    }\n"
        "}\n"
    )
    dsp_text = (
        "package AudioDSP {\n"
        "    private import AudioTypes::*;\n"
        "    #hardware part audioDspNode {\n"
        '        @seh::id { value = "sysml::dsp_node"; }\n'
        "        attribute compute_mmac_s = 90 [MMAC/s];\n"
        "    }\n"
        "    part audioDsp {\n"
        "        port pcm_in : AudioInPort;\n"
        "    }\n"
        "}\n"
    )
    dsp_text_broken = dsp_text + "action orphanAct;\n"

    # Build a full Content-Length framed JSON-RPC 2.0 LSP conversation!
    incoming = io.BytesIO()
    for msg in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": tmp_path.as_uri()}},
        {"jsonrpc": "2.0", "method": "initialized", "params": {}},
        {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": types_uri, "languageId": "sysml", "version": 1, "text": types_text}}},
        {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": dsp_uri, "languageId": "sysml", "version": 1, "text": dsp_text}}},
        {"jsonrpc": "2.0", "id": 2, "method": "textDocument/documentSymbol", "params": {"textDocument": {"uri": dsp_uri}}},
        # Hover on `audioDspNode` (line 2, char 22)
        {"jsonrpc": "2.0", "id": 3, "method": "textDocument/hover", "params": {"textDocument": {"uri": dsp_uri}, "position": {"line": 2, "character": 22}}},
        # Cross-file go-to-definition on `AudioInPort` in `port pcm_in : AudioInPort;` (line 7, char 24)
        {"jsonrpc": "2.0", "id": 4, "method": "textDocument/definition", "params": {"textDocument": {"uri": dsp_uri}, "position": {"line": 7, "character": 24}}},
        # Edit dsp.sysml to introduce an unallocated action (SYS-003)!
        {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {"textDocument": {"uri": dsp_uri, "version": 2}, "contentChanges": [{"text": dsp_text_broken}]}},
        {"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": None},
        {"jsonrpc": "2.0", "method": "exit", "params": None},
    ):
        write_lsp_message(incoming, msg)
    incoming.seek(0)

    outgoing = io.BytesIO()
    rc = serve_stdio(root=tmp_path, stdin=incoming, stdout=outgoing)
    assert rc == 0

    outgoing.seek(0)
    responses: list[dict[str, Any]] = []
    while True:
        item = read_lsp_message(outgoing)
        if item is None:
            break
        responses.append(item)

    by_id = {r["id"]: r for r in responses if "id" in r}
    # 1. Initialize capabilities
    caps = by_id[1]["result"]["capabilities"]
    assert caps["hoverProvider"] is True
    assert caps["definitionProvider"] is True
    assert caps["documentSymbolProvider"] is True

    # 2. Document symbols outline
    sym_names = [s["name"] for s in by_id[2]["result"]]
    assert {"AudioDSP", "audioDspNode", "audioDsp", "pcm_in"} <= set(sym_names)

    # 3. Hover displays qualified name, @seh::id, and unit-tagged capacity attribute!
    hover_md = by_id[3]["result"]["contents"]["value"]
    assert "AudioDSP::audioDspNode" in hover_md
    assert "sysml::dsp_node" in hover_md
    assert "90 [MMAC/s]" in hover_md

    # 4. Cross-file go-to-definition jumps from dsp.sysml straight to types.sysml line 2!
    defn = by_id[4]["result"]
    assert defn["uri"] == types_uri
    assert defn["range"]["start"]["line"] == 2

    # 5. Live diagnostics after didChange catch SYS-003 on orphanAct!
    diag_notifs = [r for r in responses if r.get("method") == "textDocument/publishDiagnostics" and r["params"]["uri"] == dsp_uri]
    assert diag_notifs[0]["params"]["diagnostics"] == []  # Clean on didOpen!
    last_diags = diag_notifs[-1]["params"]["diagnostics"]
    assert any(d["code"] == "SYS-003" for d in last_diags)
