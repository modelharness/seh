from pathlib import Path
import shutil
import zipfile
import hashlib

from seh import ci
from seh.inspection import hashes

ROOT = Path(__file__).resolve().parents[2]


def test_package_contains_all_resources_with_matching_hashes(tmp_path):
    archive = tmp_path / "model.zip"
    metadata = ci.package(ROOT, archive)
    assert metadata["status"] == "experimental_not_accepted"
    with zipfile.ZipFile(archive) as bundle:
        for relative, digest in metadata["files"].items():
            assert hashlib.sha256(bundle.read("model/" + relative)).hexdigest() == digest
        assert metadata["entrypoint"] in bundle.namelist()
        assert "model/.project" in bundle.namelist()
        bundle.extractall(tmp_path / "extracted")
    assert hashes(tmp_path / "extracted/model") == metadata["files"]
    for document in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        assert (tmp_path / "extracted" / document).read_bytes() == (ROOT / document).read_bytes()
    repeat = tmp_path / "repeat.zip"
    ci.package(ROOT, repeat)
    assert archive.read_bytes() == repeat.read_bytes()


def test_package_failure_leaves_no_partial_archive(tmp_path):
    import pytest
    for name in ("config", "model"):
        shutil.copytree(ROOT / name, tmp_path / name)
    archive = tmp_path / "missing-evidence.zip"
    with pytest.raises(FileNotFoundError):
        ci.package(tmp_path, archive)
    assert not archive.exists()


def test_broken_reference_fails_ci_and_keeps_error_report(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "model", tmp_path / "model")
    path = tmp_path / "model/Generic System/Generic System.capella"
    path.write_bytes(path.read_bytes() + b"\n<!-- deliberate test modification -->")
    result = ci.check(tmp_path, tmp_path / "reports")
    assert not result["passed"]
    assert not result["steps"][0]["passed"]
    assert "integrity mismatch" in result["steps"][0]["error"]
    assert (tmp_path / "reports/checks.json").exists()
