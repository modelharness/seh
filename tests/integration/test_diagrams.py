"""Deterministic checks for the diagram workflow, independent of a native installation."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from seh import diagrams, evidence, workflow
from seh.cli import main
from seh.inspection import InspectionError, hashes

REPO = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    root = tmp_path_factory.mktemp("diagrams") / "project"
    subprocess.run([sys.executable, str(REPO / "scripts/prepare_reporting_demo.py"), str(root)], check=True)
    op = {i["operation"]:i for i in read(root/"work/demo/application.json")["outcomes"]}
    views = [dict(key="report"+layer, layer=layer, title="Recording", root=op["OP-"+layer]["parent_id"],
                  exchanges=[op["OP-E"+layer]["id"]]) for layer in ("OA","SA","LA","PA")]
    (root/"spec.json").write_text(json.dumps(dict(requirement_ids=["REQ-DEMO"],views=views)))
    before = hashes(root/"work")
    assert main(["plan-diagrams","views","--project-root",str(root),"--workcopy","demo","--request","Review",
                 "--records","needs/records.json","--spec","spec.json"]) == 0
    assert hashes(root/"work") == before
    return root


def inputs(root):
    folder = root / "runs/views/inputs"
    return read(folder/"proposal.json"), read(folder/"evidence.json"), evidence.model_context(root,"demo")


def test_scope_and_identity(example):
    proposal, records, context = inputs(example)
    assert read(example/"runs/views/run.json")["human_review"] == "pending"
    layout = diagrams.design(proposal,records,context)
    assert all(x in layout for x in ("OAIB","SDFB","LDFB","PDFB"))
    for view in proposal["views"]:
        assert sorted(view["nodes"].values()) == [[60,60],[720,60]]
    for change in [dict(title="x\ny"),dict(key="../out"),dict(layer="PA"),dict(layer="bad"),
                   dict(descriptor_id=""),dict(exchanges=["invalid"]),dict(nodes={}),dict(root="missing")]:
        bad = copy.deepcopy(proposal)
        bad["views"][0].update(change)
        with pytest.raises(InspectionError):
            diagrams.design(bad,records,context)
    for bad in [dict(base_digest="old"),dict(evidence_digest="old"),dict(affected_ids=[]),
                dict(views=proposal["views"]*2),dict(requirement_ids=["missing"])]:
        with pytest.raises(InspectionError):
            diagrams.design({**proposal,**bad},records,context)


def test_failed_application_does_not_publish(example,tmp_path,monkeypatch):
    root = shutil.copytree(example,tmp_path/"repo")
    proposal, records, _ = inputs(root)
    before = hashes(root/"work")
    exe = root/"capellac.exe"
    exe.touch()
    (root/"plugins").mkdir()
    (root/"plugins/seh.diagrams_1.0.0.jar").write_bytes(b"fixture")
    (root/"plugins/seh.validation.session_1.0.0.jar").touch()
    def tamper(exe,project,entry,job,mode):
        assert mode == "write"
        (project/".project").write_bytes(b"changed")
    monkeypatch.setattr(diagrams,"run_command",tamper)
    for name,session,expected in [("closed",False,"--open-session"),("tamper",True,"outside the AIRD")]:
        result = workflow.run(root,name,"Review",records,proposal,"next","demo",True,capella=exe,open_session=session)
        assert not result["passed"] and expected in result["steps"][-1]["error"]
        assert hashes(root/"work") == before
        assert not (root/"work/next").exists()


def test_preserve_identity_layout_and_unrelated_diagrams(monkeypatch):
    items = {"shape":("diagram","box",{"x":"25"},["target"],set())}
    before = {"one":("My diagram","original","first",items),"two":("Manual","other","second",{})}
    current = copy.deepcopy(before)
    monkeypatch.setattr(diagrams,"representation_inventory",lambda path,*args: path)
    def check():
        return diagrams.verify_preservation(before,current,[dict(id="one",action="update_diagram")])
    assert check()["unchanged"] == 1
    current["one"] = ("My diagram","original","third",copy.deepcopy(items))
    assert check()["updated"] == 1
    current["one"][3]["shape"][2]["x"] = "100"
    with pytest.raises(InspectionError,match="layout"):
        check()
    current.update(before)
    current["two"] = ("Manual","other","different",{})
    with pytest.raises(InspectionError,match="Unplanned"):
        check()
    del current["two"]
    with pytest.raises(InspectionError,match="descriptor"):
        check()


def test_reject_unknown_descriptor_and_unrelated_receipt(example,tmp_path):
    root = shutil.copytree(example,tmp_path/"repo")
    args = ["plan-diagrams","bad","--project-root",str(root),"--workcopy","demo","--request","Review",
            "--records","needs/records.json","--spec","spec.json"]
    assert main([*args,"--extend"]) == 1
    spec = read(root/"spec.json")
    spec["views"][0]["descriptor_id"] = "_unknown"
    (root/"spec.json").write_text(json.dumps(spec))
    assert main(args) == 1
    assert not (root/"runs/bad").exists()


def test_gallery_contains_semantic_ids_and_escaped_titles(example,tmp_path):
    proposal, _, context = inputs(example)
    outcomes = []
    for view in proposal["views"]:
        key = view["key"]
        view["title"] = "A & B"
        (tmp_path/(key+".png")).write_bytes(b"fixture")
        outcomes.append(dict(operation=key,id="_"+key))
    diagrams.diagram_gallery.render(tmp_path,proposal,outcomes,context)
    html = (tmp_path/"index.html").read_text(encoding="utf-8")
    assert html.count("data:image/png;base64,") == 4
    assert "A &amp; B" in html and "A & B" not in html
    assert all(v["exchanges"][0] in html for v in proposal["views"])


def test_replan_only_accepts_layout_drift(monkeypatch):
    state = dict(hashes={"entry":"old","semantic":"original"},entrypoint="entry")
    actual = dict(entry="manual",semantic="original")
    monkeypatch.setattr(diagrams.lifecycle,"load_state",lambda *args,**kw: (None,state,actual))
    assert diagrams.source_state(None,"test")[2]["entry"] == "manual"
    actual["semantic"] = "modified"
    with pytest.raises(InspectionError,match="non-AIRD"):
        diagrams.source_state(None,"test")
