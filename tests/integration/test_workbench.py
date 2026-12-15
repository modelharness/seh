"""End-to-end preview isolation, traceability and HTTP boundaries."""
from argparse import Namespace
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import shutil
from threading import Thread

import pytest

from seh import lifecycle, workbench, workflow
from seh.inspection import InspectionError, hashes

REPO = Path(__file__).resolve().parents[2]


def options(workcopy=None):
    return Namespace(records=None, workcopy=workcopy, results=[], native_report=None, port=0)


@pytest.fixture
def project(tmp_path):
    for directory in ("config", "model", "needs", "proposals"):
        shutil.copytree(REPO / directory, tmp_path / directory)
    return tmp_path


def uid(data, name):
    node, = [n for n in data["elements"].values() if n["name"] == name]
    return node["id"]


def request(data):
    return dict(action="refine", requirement="REQ-001", owner=uid(data, "Logical Component 1"),
                name="Review input", rationale="Evaluate the input contract",
                parent=uid(data, "Root Logical Function"), realizes=uid(data, "System Function 1"),
                base=data["model_digest"], evidence=data["evidence_digest"])


def test_preview_service(project):
    before = hashes(project / "model")
    with workbench.server(project, options()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host = f"127.0.0.1:{server.server_port}"
            client = HTTPConnection(host, timeout=20)
            client.request("GET", "/")
            html = client.getresponse().read().decode()
            data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html)[1])
            assert "Run Local Preview" in html and "connect-src 'self'" in html
            headers = {"Content-Type": "application/json", "X-SEH-Session": data["workbench"]["token"],
                       "Origin": "http://" + host}

            def post(path, body, status, **override):
                client.request("POST", path, json.dumps(body), headers | override)
                response = client.getresponse()
                raw = response.read()
                assert response.status == status, raw
                return json.loads(raw) if status == 200 else None

            payload = request(data)
            post("/draft", payload, 403, Origin="https://external.invalid")
            post("/draft", payload, 403, **{"X-SEH-Session": "missing"})
            post("/draft", payload, 403, Host="other.invalid")
            post("/apply", payload, 404)
            post("/draft", dict(payload, destination="model"), 400)
            post("/draft", dict(payload, base="stale"), 400)
            post("/draft", dict(payload, realizes=uid(data, "System Function 2")), 400)
            draft = post("/draft", payload, 200)
            assert draft["proposal"]["status"] == "draft"
            assert not list((project / "work").glob("preview-*"))
            action = dict(plan=draft["plan"])
            post("/preview", dict(action, operations=[]), 400)
            response = post("/preview", action, 200)
            post("/preview", action, 400)
            assert response["diff"]["summary"]["added_elements"] == 1
            assert response["diff"]["summary"]["added_relations"] == 2
            assert any("Missing PA" in g["text"] for g in response["introduced"])
            assert response["review"] == "pending" and response["native"] == "not_run"
            folder, _, _ = lifecycle.load_state(project, response["run"])
            assert hashes(folder / "checkpoint") == hashes(project / "model/Generic System")
            _, run = workflow.read_run(project, response["run"])
            assert any(step["tool"] == "apply_change" for step in run["steps"])
            client.request("GET", "/")
            assert client.getresponse().read().decode() == html
            client.close()
        finally:
            server.shutdown()
            thread.join()
    assert hashes(project / "model") == before


def test_existing_candidate_allocation(project):
    records = json.loads((project / "needs/generic-system.json").read_bytes())
    proposal = json.loads((project / "proposals/generic-system-proposal.json").read_bytes())
    assert workflow.run(project, "demo", "Example", records, proposal, "candidate", allow_draft=True)["passed"]
    session = workbench.Workbench(project, options("candidate"))
    before = hashes(project / "work/candidate")
    data = session.data
    target = uid(data, "Logical Function 4")
    payload = dict(action="allocate", owner=uid(data, "Logical Component 1"), requirement="REQ-001",
                   function=target, base=data["model_digest"], evidence=data["evidence_digest"],
                   rationale="Check component responsibility")
    with pytest.raises(InspectionError):
        session.draft(dict(payload, function=uid(data, "Logical Function 1")))
    with pytest.raises(InspectionError):
        session.draft(dict(payload, owner=uid(data, "Physical Component 1")))
    draft = session.draft(payload)
    result = session.preview(dict(plan=draft["plan"]))
    assert result["resolved"][0]["model_id"] == target
    assert result["diff"]["added_relations"][0]["target"] == target
    assert not result["diff"]["added_elements"]
    assert hashes(project / "work/candidate") == before


def test_tamper_and_stale_evidence(project):
    session = workbench.Workbench(project, options())
    payload = request(session.data)
    draft = session.draft(payload)
    (project / "runs" / draft["plan"] / "inputs/proposal.json").write_text("{}")
    with pytest.raises(InspectionError, match="changed"):
        session.preview(dict(plan=draft["plan"]))
    draft = session.draft(payload)
    (project / "needs/generic-system.json").write_text("{}")
    with pytest.raises(InspectionError, match="changed"):
        session.preview(dict(plan=draft["plan"]))
    assert not list((project / "work").glob("preview-*"))
