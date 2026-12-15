import shutil

import pytest

from seh import live, lifecycle, evidence, native, workflow
from seh.inspection import hashes, InspectionError


@pytest.fixture
def pair(tmp_path):
    root = tmp_path / "seh"
    (root / "config").mkdir(parents=True)
    (root / "config/model.toml").write_text(
        '[reference_model]\nname="Demo"\n[workspace]\nwork_directory="work"\n')
    project = tmp_path / "workspace/Demo"
    project.mkdir(parents=True)
    (project.parent / ".metadata").mkdir()
    (project.parent / ".metadata/.lock").touch()
    (project / ".project").write_text("<projectDescription><name>Demo</name></projectDescription>")
    (project / "Demo.aird").write_text('<root uid="layout"/>')
    (project / "Demo.capella").write_text('<root id="stable"/>')
    lifecycle.publish(root, "first", project, "Demo.aird", hashes(project), "test")
    return root, project


def test_manual_capture_and_identity_guard(pair, monkeypatch):
    root, project = pair
    monkeypatch.setattr(evidence, "model_context", lambda *args: {"nodes": {}, "base_digest": "test"})
    live.capture(root, project, "first")
    (project / "Demo.aird").write_text('<root uid="layout" name="mine"/>')
    with pytest.raises(InspectionError, match="capture-model"):
        live.current(root)
    live.capture(root)
    name = live.current(root)
    assert name != "first"
    assert live.capture(root)["workcopy"] == name
    assert hashes(root / "work" / name / "project") == hashes(project)
    (project / "Demo.capella").write_text('<root id="replacement"/>')
    with pytest.raises(InspectionError, match="identities"):
        live.capture(root)
    assert not live.status(root)["passed"]


def test_wrong_initial_project(pair):
    root, project = pair
    (project / "Demo.capella").write_text('<root id="other"/>')
    with pytest.raises(InspectionError, match="differences"):
        live.capture(root, project, "first")
    assert not (root / live.CONFIG).exists()


@pytest.mark.parametrize("case", ["success", "stale", "tamper", "rollback", "errors"])
def test_update(pair, monkeypatch, case):
    root, project = pair
    before = hashes(project)
    revision = live.capture(root, project, "first")["revision"]
    stage = root / "stage"
    shutil.copytree(project, stage)
    (stage / "Demo.capella").write_text('<root id="stable" name="added"/>')
    lifecycle.publish(root, "next", stage, "Demo.aird", hashes(stage), "test")
    receipt = dict(base_digest=revision)
    lifecycle.write_json(root / "work/next/application.json", receipt)
    report = root / "comparison.json"
    lifecycle.write_json(report, {"status": "no_errors"})
    record = dict(passed=True, destination="next", workcopy="first", input_revision=revision,
                  application_digest=evidence.digest(receipt), native_report=report.name,
                  native_validation="existing_errors" if case == "errors" else "no_errors",
                  native_report_sha256=native.sha(report.read_bytes()))
    monkeypatch.setattr(workflow, "read_run", lambda *args: (None, record))
    monkeypatch.setattr(native, "verify_report", lambda *args: None)
    if case == "success":
        live.update(root, "run")
        assert hashes(project) == hashes(stage)
        assert live.current(root) == "next"
        with pytest.raises(InspectionError):
            live.update(root, "run")
    else:
        if case == "stale":
            (project / "Demo.aird").write_text('<root uid="manual"/>')
        if case == "tamper":
            report.write_text("{}")
        if case == "rollback":
            def fail(*args):
                raise InspectionError("failed to update pointer")
            monkeypatch.setattr(live, "save", fail)
        saved = hashes(project)
        with pytest.raises(InspectionError):
            live.update(root, "run")
        assert hashes(project) == saved
        assert live.status(root)["workcopy"] == "first"
    assert hashes(root / "work/first/project") == before


def test_multifragment_capture_and_atomic_update(pair, monkeypatch):
    root, project = pair
    live.capture(root, project, "first")

    # 1. Subsequent capture allows simultaneous .capella, .aird, new fragment, and .afm changes.
    (project / "Demo.capella").write_text('<root id="stable" name="edited"/>')
    (project / "Demo.aird").write_text('<root uid="layout-2"/>')
    (project / "fragments").mkdir()
    (project / "fragments/la.capellafragment").write_text('<frag id="frag-1" name="LAFrag"/>')
    (project / "Demo.afm").write_text('<afm/>')
    captured = live.capture(root)
    assert captured["passed"] is True
    assert live.status(root)["passed"] is True

    # Non-model files are still rejected on capture.
    (project / "notes.txt").write_text("stray")
    with pytest.raises(InspectionError, match="Unexpected project differences"):
        live.capture(root)
    (project / "notes.txt").unlink()

    # 2. Multi-file atomic update: simultaneously change .capella + .aird + add a new fragment + update existing fragment.
    cur_wc = live.current(root)
    cur_rev = live.status(root)["revision"]
    stage = root / "stage-mf"
    shutil.copytree(project, stage)
    (stage / "Demo.capella").write_text('<root id="stable" name="updated-2"/>')
    (stage / "Demo.aird").write_text('<root uid="layout-3"/>')
    (stage / "fragments/la.capellafragment").write_text('<frag id="frag-1" name="LAFrag-v2"/>')
    (stage / "fragments/sub").mkdir()
    (stage / "fragments/sub/pa.capellafragment").write_text('<frag id="frag-2" name="PAFrag"/>')
    lifecycle.publish(root, "mf-next", stage, "Demo.aird", hashes(stage), "test-mf")

    receipt = dict(base_digest=cur_rev)
    lifecycle.write_json(root / "work/mf-next/application.json", receipt)
    report = root / "mf-comparison.json"
    lifecycle.write_json(report, {"status": "no_errors"})
    record = dict(
        passed=True,
        destination="mf-next",
        workcopy=cur_wc,
        input_revision=cur_rev,
        application_digest=evidence.digest(receipt),
        native_report=report.name,
        native_validation="no_errors",
        native_report_sha256=native.sha(report.read_bytes()),
    )
    monkeypatch.setattr(workflow, "read_run", lambda *args: (None, record))
    monkeypatch.setattr(native, "verify_report", lambda *args: None)

    # First verify multi-file rollback restores EVERY changed file AND deletes newly added fragment + empty subdir!
    saved_before = hashes(project)
    real_save = live.save

    def fail_save(*args):
        raise InspectionError("simulated pointer failure")

    monkeypatch.setattr(live, "save", fail_save)
    with pytest.raises(InspectionError, match="simulated pointer failure"):
        live.update(root, "mf-run")
    assert hashes(project) == saved_before
    assert not (project / "fragments/sub/pa.capellafragment").exists()
    assert not (project / "fragments/sub").exists()

    # Now let multi-file atomic update succeed.
    monkeypatch.setattr(live, "save", real_save)
    res = live.update(root, "mf-run")
    assert res["passed"] is True
    assert hashes(project) == hashes(stage)
    assert live.current(root) == "mf-next"
