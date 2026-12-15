"""Native deltas, isolated refactoring and revision-bound verification."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from seh import architecture, changes, evidence, native, verification, viewpoints, workflow
from seh.cli import main
from seh.inspection import InspectionError, hashes

REPO = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("quality") / "project"
    subprocess.run([sys.executable, str(REPO / "scripts/prepare_reporting_demo.py"), str(root)], check=True)
    return root


@pytest.fixture
def root(fixture, tmp_path):
    return shutil.copytree(fixture, tmp_path / "project")


def html(*rows):
    header = "".join(f"<th>{x}</th>" for x in ("Message","Level","Rule id","Origin","Resource","Time"))
    return ("<html><tr>"+header+"</tr>"+"".join(
        "<tr><td>"+"</td><td>".join([msg,level,"RULE","Scope","path",time])+"</td></tr>"
        for msg,level,time in rows)).encode()


def test_marker_counts_and_regressions():
    old = ("Old","Error","01")
    new = ("New","Error","02")
    result = native.compare(html(old,old), html(("Old","Error","02"),new))
    assert result["added"]["Error"] == result["removed"]["Error"] == result["unchanged"]["Error"] == 1
    assert result["introduced"][0]["message"] == "New"
    for bad in [b"",html(old)[:-5],html(("wrong","Unknown","01"))]:
        with pytest.raises(InspectionError):
            native.parse(bad)


def test_isolated_native_reports_and_integrity(root, monkeypatch):
    before = hashes(root / "work")
    def fake(command, **kwargs):
        copy = Path(command[command.index("-import")+1])
        assert not copy.is_relative_to(root / "work")
        assert (copy / ".project").is_file()
        current = b"Retain observation LA" in next(copy.glob("*.capella")).read_bytes()
        (copy / "validation-results.html").write_bytes(html(("New","Error","01")) if current else html())
        return subprocess.CompletedProcess(command, 0, stdout=b"Constraint ABC disabled")
    monkeypatch.setattr(native.subprocess, "run", fake)
    result = native.generate(root, "reports/test", workcopy="demo", capella=sys.executable)
    assert not result["passed"] and result["added"]["Error"] == 1
    assert result["disabled_constraints"]["after"]
    assert hashes(root / "work") == before
    report = root / result["output"]
    doc = read(report)
    native.verify_report(report,doc,doc["before_digest"],doc["after_digest"])
    with pytest.raises(InspectionError,match="Stale"):
        native.verify_report(report,doc,doc["before_digest"],"wrong")
    (report.parent / "after/validation-results.html").write_bytes(html())
    with pytest.raises(InspectionError,match="differs"):
        native.verify_report(report,doc,doc["before_digest"],doc["after_digest"])


def test_session_extension_evidence(root, monkeypatch):
    exe = root / "capellac.exe"
    exe.write_bytes(b"test validator")
    plugin = root / "plugins/seh.validation.session_1.0.0.jar"
    plugin.parent.mkdir()
    plugin.write_bytes(b"test plugin")
    def fake(command, **kwargs):
        assert command[command.index("-appid")+1] == "seh.validation.session"
        copy = Path(command[command.index("-import")+1])
        (copy / "validation-results.html").write_bytes(html())
        return subprocess.CompletedProcess(command, 0, stdout=b"SEH Sirius session opened for test.aird")
    monkeypatch.setattr(native.subprocess, "run", fake)
    result = native.generate(root,"reports/session",workcopy="demo",capella=exe,open_session=True)
    assert result["passed"] and result["session_extension_sha256"]==native.sha(plugin.read_bytes())
    path = root / result["output"]
    native.verify_report(path,read(path),result["before_digest"],result["after_digest"])
    (path.parent/"before/console.log").write_bytes(b"")
    with pytest.raises(InspectionError,match="Missing session"):
        native.verify_report(path,read(path),result["before_digest"],result["after_digest"])


def operations(root):
    return {o["operation"]:o for o in read(root/"work/demo/application.json")["outcomes"]}


@pytest.mark.parametrize("upper,lower", [("OA","SA"), ("SA","LA"), ("LA","PA")])
def test_native_exchange_refinement(root, upper, lower):
    objects = operations(root)
    records = read(root/"needs/records.json")
    source = objects["OP-" + lower]
    target = objects["OP-OUT" + lower]
    upstream = objects["OP-E" + upper]["id"]
    mapping = dict(id="MAP", action="add_realization", realizing_id=target["id"],
                   realized_id=objects["OP-OUT" + upper]["id"])
    exchange = dict(id="FLOW", action="add_exchange", name="Reviewed observation",
                    parent_id=source["parent_id"], description="Synthetic refinement.",
                    source_function_id=source["id"], target_function_id=target["id"],
                    realizes_exchange_id=upstream)
    scope = sorted({value for op in [mapping,exchange] for key,value in op.items() if key.endswith("_id")})
    for uid in scope:
        records["links"].append(dict(id="REF-"+uid,record_id="REQ-DEMO",model_id=uid,
                                    relation="placement",status="draft",rationale="Fixture refinement"))
    prop = dict(schema_version=1,id="PROP-REFINE",status="draft",review_required=True,
                base_digest=evidence.model_context(root,"demo")["base_digest"],
                evidence_digest=evidence.digest(records),requirement_ids=["REQ-DEMO"],
                affected_ids=scope,operations=[mapping,exchange],rationale="Test explicit refinement",
                expected_checks=["Reload new exchange and check port direction"])
    manual = hashes(root/"work/demo/project")
    exchange["realizes_exchange_id"] = source["id"]
    assert not evidence.validate_proposal(prop,records,evidence.model_context(root,"demo"))["passed"]
    exchange["realizes_exchange_id"] = upstream
    exchange["source_function_id"],exchange["target_function_id"] = target["id"],source["id"]
    with pytest.raises(InspectionError,match="Unaligned"):
        changes.apply_change(root,records,prop,"reversed","demo",True)
    assert not (root/"work/reversed").exists()
    exchange["source_function_id"],exchange["target_function_id"] = source["id"],target["id"]
    receipt = changes.apply_change(root,records,prop,"refined","demo",True)
    links = receipt["outcomes"][-1]["realization_ids"]
    assert set(links) == ({"exchange"} if upper=="OA" else {"exchange","source","target"})
    assert receipt["checks"]["existing_elements_preserved"]
    _, relations, issues = architecture.project(evidence.model_context(root,"refined"))
    assert not issues
    by_id = {r["id"]:r for r in relations}
    created = receipt["outcomes"][-1]["id"]
    assert by_id[created]["realizes"] == [{"id": links["exchange"], "exchange": upstream}]
    assert {"id": links["exchange"], "exchange": created} in by_id[upstream]["realized_by"]
    assert hashes(root/"work/demo/project")==manual
    assert changes.apply_change(root,records,prop,"refined","demo",True)["status"]=="already_applied"


def plan(root, action, *options):
    return main(["plan-refactor","refine","--project-root",str(root),"--workcopy","demo",
        "--records","needs/records.json","--action",action,"--target",operations(root)["OP-LA"]["id"],
        "--request","Synthetic engineering check","--rationale","Exercise a bounded edit",
        "--name","Read observation","--requirement","REQ-DEMO",*options])


@pytest.mark.parametrize("action",["rename_function","split_leaf"])
def test_refactor_reload_preservation_retry_restore_and_stale_base(root,action):
    original = hashes(root / "work/demo/project")
    ops = operations(root)
    port = ops["OP-ELA"]["source_port_id"]
    options = ["--second-name","Publish observation","--second-port",port] if action=="split_leaf" else []
    assert plan(root,action,*options)==0
    frozen = root / "runs/refine/inputs"
    records,proposal = read(frozen/"evidence.json"),read(frozen/"proposal.json")
    assert not (root/"work/out").exists()
    stale = dict(proposal,base_digest="0"*64)
    with pytest.raises(InspectionError,match="Stale"):
        changes.apply_change(root,records,stale,"out","demo",True)
    run = workflow.run(root,"act","Test change",records,proposal,"out","demo",True)
    assert run["passed"] and run["human_review"]=="pending"
    assert hashes(root / "work/demo/project")==original
    result = changes.apply_change(root,records,proposal,"out","demo",True)
    assert result["status"]=="already_applied"
    before,after = (evidence.model_context(root,n) for n in ("demo","out"))
    assert before["nodes"].keys() <= after["nodes"].keys()
    assert before["nodes"][ops["OP-ELA"]["id"]]==after["nodes"][ops["OP-ELA"]["id"]]
    item, = result["outcomes"]
    if action=="split_leaf":
        data = architecture.build(after,read(root/"work/out/linked-evidence.json"))
        assert data["elements"][item["id"]]["group"]
        assert not any(g.get("model_id")==item["id"] for g in data["gaps"])
        assert all(any(g.get("model_id")==item[k] for g in data["gaps"]) for k in ("first_id","second_id"))
        assert dict(source=item["second_id"],target=port,relation="contains") in after["edges"]
        assert dict(source=ops["OP-ELA"]["id"],target=port,relation="source") in after["edges"]
        assert item["allocation_id"]==ops["OP-ALA"]["id"]
        assert dict(source=item["allocation_id"],target=item["first_id"],relation="targetElement") in after["edges"]
    else:
        assert after["nodes"][item["id"]]["name"]=="Read observation"
        assert before["edges"]==after["edges"]
    changes.restore_change(root,"out","recovered")
    assert hashes(root/"work/recovered/project")==original


def test_refactor_rejects_missing_ports_and_dependency(root,monkeypatch):
    assert plan(root,"split_leaf","--second-name","More")==1
    context = evidence.model_context(root,"demo")
    ops = operations(root)
    context["edges"].append(dict(source=ops["OP-ELA"]["id"],target=ops["OP-LA"]["id"],relation="involved"))
    monkeypatch.setattr(evidence,"model_context",lambda *args:context)
    assert plan(root,"split_leaf","--second-name","More","--first-port",ops["OP-ELA"]["source_port_id"])==1
    assert not (root/"runs/refine").exists()


def test_refactor_detects_unplanned_manual_content_change(root, monkeypatch):
    assert plan(root,"rename_function")==0
    real = changes.execute_operations
    def unexpected(model,proposal):
        result = real(model,proposal)
        model.by_uuid(operations(root)["OP-PA"]["id"]).description = "Unexpected unrelated modification"
        return result
    monkeypatch.setattr(changes,"execute_operations",unexpected)
    frozen = root / "runs/refine/inputs"
    with pytest.raises(InspectionError,match="Unexpected modification"):
        changes.apply_change(root,read(frozen/"evidence.json"),read(frozen/"proposal.json"),"out","demo",True)
    assert not (root/"work/out").exists()


def test_test_evidence_cli_and_staleness(root):
    args = ["--project-root",str(root),"--records","needs/records.json","--workcopy","demo"]
    assert main(["explore",*args,"--output","reports/start","--require-verified"])==1
    summary = read(root/"reports/start/verification-plan.json")
    criterion = next(c for c in summary["criteria"] if c["requirement_id"]=="REQ-DEMO")
    (root/"test.log").write_text("Synthetic result fixture only")
    flags = ["record-test",*args,"--test-id","TEST-READ","--method","Simulation","--observed","Fixture output",
             "--criterion-id",criterion["criterion_id"],"--requirement","REQ-DEMO","--artifact","test.log",
             "--executed-at","2026-12-13T12:00:00+01:00","--status","passed","--model-digest",summary["model_digest"],
             "--evidence-digest",summary["evidence_digest"],"--output","verification/test.json"]
    assert main([*flags,"--scenario","invalid"])==1
    assert main(flags)==0
    inspect = ["explore",*args,"--results","verification/test.json","--output","reports/review"]
    assert main(inspect)==0
    report = read(root/"reports/review/architecture.json")
    assert report["verification"]["requirements"]=={"REQ-DEMO":"passed","REQ-MODEL":"not_run"}
    assert (root/"reports/review/inputs/test.log").read_text()=="Synthetic result fixture only"
    assert main([*inspect[:-1],"reports/duplicate","--results","verification/test.json"])==1
    result = read(root/"verification/test.json")
    for k in ("model_digest","evidence_digest","criterion_id","requirement_ids","status"):
        (root/"verification/test.json").write_text(json.dumps(dict(result,**{k:"invalid"})))
        assert main([*inspect[:-1],"reports/invalid"])==1
    (root/"verification/test.json").write_text(json.dumps(result))
    (root/"test.log").write_text("Tampered")
    assert main([*inspect[:-1],"reports/modified"])==1
    assert not (root/"reports/modified").exists()


def test_failed_case_cannot_be_hidden_by_later_pass():
    records=dict(requirements=[dict(id="REQ", status="draft", acceptance_criteria=["one","two"], need_ids=[], source_ids=[])])
    a,b=verification.criteria(records)
    passed=dict(criterion_id=a,test_id="TEST",executed_at="2026-01-01",status="passed")
    failed=dict(passed,executed_at="2025-01-01",status="failed")
    assert verification.matrix(records,[passed])["status"]=="not_run"
    assert verification.matrix(records,[failed,passed,dict(passed,criterion_id=b)])["status"]=="failed"
    assert verification.matrix(records,[passed,dict(passed,criterion_id=b)])["status"]=="passed"


def test_generic_system_behavior_extraction_clean():
    data, issues = viewpoints.extract(evidence.model_context(REPO))
    assert not issues
    assert set(data) >= {"capabilities", "machines", "scenarios"}


@pytest.mark.skipif(
    not (
        REPO
        / "examples"
        / "ife"
        / "model"
        / "IFE_samplemodel"
        / "In-Flight Entertainment System"
        / "In-Flight Entertainment System.aird"
    ).exists(),
    reason="Optional IFE sample not present; run scripts/fetch_ife_example.py to enable",
)
def test_ife_behavior_uses_native_endpoints():
    data, issues = viewpoints.extract(evidence.model_context(REPO / "examples" / "ife"))
    assert not issues
    assert len(data["capabilities"]) == 39 and len(data["machines"]) == 5 and len(data["scenarios"]) == 13
    assert sum(len(m["transitions"]) for m in data["machines"].values()) == 85
    assert sum(len(s["messages"]) for s in data["scenarios"].values()) == 80
    for sid, s in data["scenarios"].items():
        assert sid in data["capabilities"][s["capability"]]["scenarios"]
        for message in s["messages"]:
            assert message["sender"] in s["roles"] and message["receiver"] in s["roles"]
            assert message["operation"] and message["operation"] == message["received_operation"]


def test_criterion_evidence_reaches_sss(root):
    pytest.importorskip("jinja2")
    from seh.reporting.service import generate
    profile = read(root/"config/reporting.json")
    context = evidence.model_context(root,"demo")
    records = read(root/"needs/records.json")
    cid, = [i for i,c in verification.criteria(records).items() if c["requirement_id"]=="REQ-DEMO"]
    (root/"log.txt").write_text("Simulated discrepancy for automated testing only")
    assert main(["record-test","--project-root",str(root),"--workcopy","demo","--records","needs/records.json",
                 "--model-digest",context["base_digest"],"--evidence-digest",evidence.digest(records),
                 "--requirement","REQ-DEMO","--criterion-id",cid,"--test-id","TEST-FIXTURE",
                 "--method","Simulated observation","--observed","Mismatch","--artifact","log.txt",
                 "--executed-at","2026-12-13T09:00:00Z","--status","failed","--output","verification/result.json"]) == 0
    profile.update(figures=False,formats=["md","json"],verification_evidence=[
        dict(path="verification/result.json",kind="criterion_result",requirement_ids=["REQ-DEMO"])])
    (root/"profile.json").write_text(json.dumps(profile))
    generate(root,Path("profile.json"),root/"reports/sss")
    doc = (root/"reports/sss/SSS.md").read_text(encoding="utf-8")
    assert "TEST-FIXTURE" in doc and "failed" in doc and (root/"reports/sss/inputs/log.txt").is_file()
    assert read(root/"reports/sss/report-data.json")["behavioral_verification"] == "failed"


def test_native_failure_stops_audited_workflow(root,monkeypatch):
    assert plan(root,"rename_function")==0
    frozen=root/"runs/refine/inputs"
    def fail(*args, **kwargs):
        raise InspectionError("Native command unavailable")
    monkeypatch.setattr(native,"generate",fail)
    run=workflow.run(root,"checked","Fixture",read(frozen/"evidence.json"),read(frozen/"proposal.json"),
                     "out","demo",True,capella=sys.executable)
    assert not run["passed"] and run["native_validation"]=="execution_failed"
    assert run["steps"][-1]["tool"]=="native_compare" and (root/"work/out/checkpoint").exists()
    assert "Native command unavailable" in (root/"runs/checked/explanation.md").read_text(encoding="utf-8")
