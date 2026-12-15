from pathlib import Path
import shutil

from seh import lifecycle as lc
from seh.inspection import hashes

ROOT = Path(__file__).resolve().parents[2]


def test_real_model_noop_and_recovery(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config/model.toml", tmp_path / "config/model.toml")
    source = ROOT / "model/Generic System"
    before = hashes(source)
    entry = "Generic System.aird"
    lc.publish(tmp_path, "generic", source, entry, before, "reference")
    result = lc.verify_noop(tmp_path, "generic")
    assert result["passed"] is True
    assert result["identities_preserved"] is True
    assert result["files"] == {"added": [], "removed": [], "changed": {}}
    lc.checkpoint(tmp_path, "generic", "baseline")
    lc.restore(tmp_path, "baseline", "recovered")
    assert hashes(tmp_path / "work/recovered/project") == before
    assert hashes(source) == before
