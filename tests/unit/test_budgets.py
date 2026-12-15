import pytest

from seh import budgets
from seh.inspection import InspectionError


@pytest.fixture
def study():
    def mode(power, share, scratch):
        return dict(power_mw=power, share_pct=share, scratch_kib=scratch, latency_ms=5, compute_mmac_s=60)
    product = dict(id="Example",configuration_digest="revision",family_digest="test",
                   modes={"A":[],"B":[]})
    spec = dict(schema_version=1,family_digest="test",basis="Unit test",
                products={"Example":dict(resident_kib=128,usable_mwh=64,
                    modes=dict(A=mode(2,50,64),B=mode(6,50,128)),
                    limits=dict(power_mw=6,runtime_h=16,latency_ms=5,ram_kib=256,compute_mmac_s=60))})
    return spec,dict(products=[product])


def test_template_keeps_unknowns(study):
    family = study[1]
    family["products"][0]["default"] = "A"
    spec = budgets.template(family)
    assert spec["products"]["Example"]["modes"]["A"]["share_pct"] == 100
    result = budgets.evaluate(spec,family)
    assert not result["within_limits"]
    assert result["products"]["Example"]["status"] == "unknown"


def test_exact_bounds(study):
    report = budgets.evaluate(*study)
    assert report["within_limits"] and report["verification"] == "not_run"
    row = report["products"]["Example"]
    assert row["average_mw"] == 4
    assert all(v["margin"] == 0 for v in row["checks"].values())


def test_zero_usage_still_checked(study):
    s = study[0]["products"]["Example"]
    s["modes"]["A"]["share_pct"] = 100
    s["modes"]["B"].update(share_pct=0,power_mw=9,scratch_kib=129)
    checks = budgets.evaluate(*study)["products"]["Example"]["checks"]
    assert checks["power_mw"]["margin"] == -3
    assert checks["ram_kib"]["margin"] == -1
    assert checks["runtime_h"]["value"] == 32


def test_unknown_propagates(study):
    study[0]["products"]["Example"]["modes"]["A"].update(power_mw=None,latency_ms=None)
    report = budgets.evaluate(*study)
    row = report["products"]["Example"]
    assert not report["within_limits"] and row["status"] == "unknown"
    assert row["average_mw"] is None
    for key in ("runtime_h","power_mw","latency_ms"):
        assert row["checks"][key]["status"] == "unknown"


@pytest.mark.parametrize("field,invalid",[("power_mw",0),("power_mw",False),("share_pct",40),
    ("share_pct",None),("compute_mmac_s",-1),("latency_ms",float("inf")),("scratch_kib",float("nan"))])
def test_invalid_values(study,field,invalid):
    study[0]["products"]["Example"]["modes"]["A"][field] = invalid
    with pytest.raises(InspectionError):
        budgets.evaluate(*study)


def test_stale_family_or_missing_mode(study):
    study[0]["family_digest"] = "different"
    with pytest.raises(InspectionError,match="stale"):
        budgets.evaluate(*study)
    study[0]["family_digest"] = "test"
    del study[0]["products"]["Example"]["modes"]["B"]
    with pytest.raises(InspectionError,match="modes"):
        budgets.evaluate(*study)
