import pytest

from seh import lifecycle as lc
from seh.inspection import InspectionError, hashes


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/model.toml").write_text('[workspace]\nwork_directory = "work"\n')
    source = tmp_path / "seed"
    source.mkdir()
    (source / "test.aird").write_text('<root uid="diagram"/>')
    (source / "test.capella").write_text('<root id="root"><component id="a" name="A"/><component id="b" name="B"/><link id="link" target="a"/></root>')
    (source / "image.png").write_bytes(b"image data")
    lc.publish(tmp_path, "one", source, "test.aird", hashes(source), "test")
    return tmp_path


def test_checkpoint_and_restore_preserve_complete_project(workspace):
    lc.checkpoint(workspace, "one", "baseline")
    original = hashes(workspace / "work/one/project")
    (workspace / "work/one/project/image.png").write_bytes(b"damaged")
    with pytest.raises(InspectionError, match="Stale"):
        lc.checkpoint(workspace, "one", "bad-checkpoint")
    lc.restore(workspace, "baseline", "recovered")
    assert hashes(workspace / "work/recovered/project") == original
    assert (workspace / "work/one/project/image.png").read_bytes() == b"damaged"


def test_diff_detects_attributes_relationships_and_add_remove(workspace):
    path = workspace / "work/one/project/test.capella"
    path.write_text('<root id="root"><component id="a" name="Renamed"/><component id="c"/><link id="link" target="c"/></root>')
    delta = lc.diff_workcopy(workspace, "one")["model"]["semantic"]
    assert "test.capella#c" in delta["added"]
    assert "test.capella#b" in delta["removed"]
    assert delta["changed"]["test.capella#a"]["after"]["attributes"]["name"] == "Renamed"
    assert delta["changed"]["test.capella#link"]["after"]["attributes"]["target"] == "c"


def test_copy_failure_does_not_publish(workspace, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("simulated copy failure")
    monkeypatch.setattr(lc.shutil, "copytree", fail)
    with pytest.raises(OSError, match="simulated"):
        lc.checkpoint(workspace, "one", "failed")
    assert not (workspace / "work/failed").exists()
    assert not list((workspace / "work").glob(".seh-stage-*"))
    lc.load_state(workspace, "one")


def test_existing_destination_is_never_overwritten(workspace):
    before = hashes(workspace / "work/one")
    with pytest.raises(InspectionError, match="already exists"):
        lc.restore(workspace, "one", "one")
    assert hashes(workspace / "work/one") == before


@pytest.mark.parametrize("name", ["../model", "a/b", "..", "C:/tmp", ""])
def test_unsafe_destinations_rejected(workspace, name):
    with pytest.raises(InspectionError):
        lc.directory(workspace, name)


def test_snapshot_ignores_formatting_but_preserves_text(workspace):
    project = workspace / "work/one/project"
    before = lc.snapshot(project)
    path = project / "test.capella"
    path.write_text('<root id="root">\n <component name="A" id="a"/>\n<component id="b" name="B"/><link target="a" id="link"/>\n</root>')
    assert lc.snapshot(project) == before
    path.write_text(path.read_text().replace('name="A"', 'name="Changed"'))
    assert lc.snapshot(project) != before
