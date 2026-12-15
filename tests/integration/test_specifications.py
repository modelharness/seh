import json
from pathlib import Path

from seh.specifications import generate
from seh.inspection import hashes

ROOT=Path(__file__).resolve().parents[2]


def test_specification_reproduces_without_model_changes(tmp_path):
    import shutil
    from seh.inspection import InspectionError
    import pytest
    shutil.copytree(ROOT/"config",tmp_path/"config")
    shutil.copytree(ROOT/"model",tmp_path/"model")
    records=json.loads((ROOT/"needs/generic-system.json").read_text())
    study=json.loads((ROOT/"decisions/generic-system-trade-study.json").read_text())
    before=hashes(tmp_path/"model")
    generate(tmp_path,records,tmp_path/"reports/one",study=study)
    generate(tmp_path,records,tmp_path/"reports/two",study=study)
    assert hashes(tmp_path/"reports/one")==hashes(tmp_path/"reports/two")
    content=(tmp_path/"reports/one/specification.md").read_text(encoding="utf-8")
    assert "DRAFT" in content and "REQ-001" in content and "ASM-001" in content
    assert "native" in content.lower() and "not run" in content
    assert hashes(tmp_path/"model")==before
    with pytest.raises(FileExistsError): generate(tmp_path,records,tmp_path/"reports/one")
    with pytest.raises(InspectionError): generate(tmp_path,records,tmp_path/"model/bad")
