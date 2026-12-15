"""Check the optional installer without redistributing an Eclipse sample."""
import hashlib
import importlib.util
from pathlib import Path
import zipfile

import pytest


@pytest.fixture
def installer():
    script = Path(__file__).resolve().parents[2] / "scripts/fetch_ife_example.py"
    spec = importlib.util.spec_from_file_location("fetch_ife", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.EXPECTED_FILES = {name: hashlib.sha256(name.encode()).hexdigest()
                             for name in module.EXPECTED_FILES}
    return module


@pytest.mark.parametrize("change", ["extra", "missing", "corrupt"])
def test_installer_requires_complete_model_and_preserves_edits(installer, tmp_path, change):
    archive = tmp_path / "sample.zip"
    target = tmp_path / "example"
    files = {name: name.encode() for name in installer.EXPECTED_FILES}

    def write_sample():
        with zipfile.ZipFile(archive, "w") as bundle:
            for name, content in files.items():
                bundle.writestr(name, content)

    write_sample()
    for _ in range(2):
        assert installer.install_ife(target, zip_path=archive)["hashes_verified"]
    edited = target / installer.PROJECT / ".project"
    edited.write_bytes(b"manual edit")
    with pytest.raises(FileExistsError):
        installer.install_ife(target, zip_path=archive)
    if change == "extra":
        files["extra.txt"] = b"unexpected"
    elif change == "missing":
        del files[(installer.PROJECT / ".project").as_posix()]
    else:
        files[next(iter(files))] = b"corrupt"
    write_sample()
    with pytest.raises(ValueError):
        installer.install_ife(target, zip_path=archive)
    assert edited.read_bytes() == b"manual edit"
