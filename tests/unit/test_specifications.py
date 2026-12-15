import json
from pathlib import Path

import pytest

from seh.specifications import trade_study
from seh.inspection import InspectionError

ROOT=Path(__file__).resolve().parents[2]
TARGET="1f1c01c1-52ae-5e71-ac6b-30954315dcee"


@pytest.fixture
def inputs():
    records=json.loads((ROOT/"needs/generic-system.json").read_text())
    study=json.loads((ROOT/"decisions/generic-system-trade-study.json").read_text())
    nodes={link["model_id"]:{} for link in records["links"]}
    nodes[TARGET]={}
    return study,records,{"base_digest":"a"*64,"nodes":nodes,"edges":[],"unresolved_references":[]}


def test_independent_weighted_scores_and_sensitivity(inputs):
    study,records,context=inputs
    result=trade_study(study,records,context)
    assert result["rankings"]==[{"alternative_id":"ALT-1","score":68.0},{"alternative_id":"ALT-2","score":62.0}]
    assert not result["approved_for_decision"]
    assert not result["decision_updated"]
    clarity=[row for row in result["sensitivity"] if row["criterion"]=="clarity"]
    assert clarity[0]["leaders"]==["ALT-2"]
    assert clarity[2]["leaders"]==["ALT-1","ALT-2"]
    assert clarity[-1]["leaders"]==["ALT-1"]
    assert trade_study(study,records,context)==result


@pytest.mark.parametrize("fault",["weight","source","duplicate","score","criteria","decision","model","nan"])
def test_invalid_analysis_rejected(inputs,fault):
    study,records,context=inputs
    if fault=="weight": study["criteria"][0]["weight"]=0.9
    elif fault=="source": study["criteria"][0]["source_id"]="MISSING"
    elif fault=="duplicate": study["alternatives"][1]["id"]="ALT-1"
    elif fault=="score": study["alternatives"][0]["scores"]["clarity"]["value"]=200
    elif fault=="criteria": del study["alternatives"][0]["scores"]["clarity"]
    elif fault=="decision": study["decision_id"]="MISSING"
    elif fault=="model": study["model_ids"]=["MISSING"]
    else: study["criteria"][0]["weight"]=float("nan")
    with pytest.raises(InspectionError): trade_study(study,records,context)


def test_missing_score_remains_unknown(inputs):
    study,records,context=inputs
    study["alternatives"][0]["scores"]["clarity"]["value"]=None
    result=trade_study(study,records,context)
    assert result["status"]=="incomplete"
    assert not result["rankings"]
    assert result["missing_scores"]==["ALT-1:clarity"]
