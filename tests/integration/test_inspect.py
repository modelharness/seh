import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from seh.inspection import InspectionError, verify_reference

ROOT = Path(__file__).resolve().parents[2]


def invoke(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "seh", "inspect", *args], cwd=cwd, capture_output=True, text=True)


def test_real_model_deterministic_read_only(tmp_path):
    manifest = json.loads((ROOT / "config/model-manifest.json").read_text())
    first = invoke("--json")
    assert first.returncode == 0, first.stderr
    second = invoke("--project-root", str(ROOT), "--json", cwd=tmp_path)
    assert second.returncode == 0, second.stderr
    assert first.stdout == second.stdout
    report = json.loads(first.stdout)
    assert report["model"]["id"] == "de110e2f-dda2-446c-915b-e65bec220376"
    assert set(report["layers"]) == {"OA", "SA", "LA", "PA", "EPBS"}
    assert all(report["layers"].values())
    assert report["diagram_count"] == 8
    assert report["checks"]["source_unchanged"] is True
    assert report["checks"]["native_capella_validation"] == "not_run"
    assert any(e["type"].endswith(":LogicalComponent") for e in report["elements"])
    for item in manifest["files"]:
        assert hashlib.sha256((ROOT/item["path"]).read_bytes()).hexdigest() == item["sha256"]


@pytest.mark.parametrize("change", ["modified", "missing", "extra"])
def test_integrity_rejects_changes(tmp_path, change):
    model = tmp_path / "model"
    model.mkdir()
    entry = model / "test.aird"
    entry.write_bytes(b"original")
    resource = model / "test.capella"
    resource.write_bytes(b"resource")
    manifest = {"files": [{"path": p.relative_to(tmp_path).as_posix(), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in (entry, resource)]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    if change == "modified":
        resource.write_bytes(b"changed")
    elif change == "missing":
        resource.unlink()
    else:
        (model / "unexpected.txt").write_text("extra")
    with pytest.raises(InspectionError, match="integrity mismatch"):
        verify_reference(tmp_path, {"entrypoint": "model/test.aird", "manifest": "manifest.json"})


def test_missing_project_has_clean_error(tmp_path):
    result = invoke("--project-root", str(tmp_path), "--json")
    assert result.returncode == 1
    assert result.stdout == ""
    assert "seh:" in result.stderr
    assert "Traceback" not in result.stderr


def test_config_cannot_escape_project(tmp_path):
    with pytest.raises(InspectionError, match="escapes project root"):
        verify_reference(tmp_path, {"entrypoint": "../outside.aird", "manifest": "manifest.json"})
