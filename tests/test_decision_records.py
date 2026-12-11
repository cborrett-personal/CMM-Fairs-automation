"""Reporting assumptions are explicit, exact-input and never production approval."""
import json
from dataclasses import asdict
import pytest
from am_cmm.quality import QualityDecision,load_quality_decision


def record(**extra):
    return QualityDecision('a'*64,'b'*64,'SYN-TEST-DECISION',dimensional_units='mm',**extra)


def test_test_only_purpose_and_reporting_rules_are_explicit_and_loadable(tmp_path):
    d=record(purpose='test-only',distance_reporting='magnitude',form_result_fallbacks=('parallelism','perpendicularity'),historical_metric_columns=(('position','Deviation'),('concentricity','Deviation')),reference_nominals=True)
    payload=asdict(d);payload['historical_metric_columns']=dict(d.historical_metric_columns)
    p=tmp_path/'record.json';p.write_text(json.dumps(payload))
    assert load_quality_decision(p)==d
    assert d.purpose=='test-only'


@pytest.mark.parametrize('change',[{'distance_reporting':'magnitude'},{'form_result_fallbacks':('parallelism',)},{'historical_metric_columns':(('concentricity','Deviation'),)},{'reference_nominals':True}])
def test_unapproved_reporting_conventions_cannot_be_enabled_by_quality_record(change):
    with pytest.raises(ValueError,match='test-only'):
        record(**change)


@pytest.mark.parametrize('change',[{'purpose':'production-approved'},{'purpose':'test-only','distance_reporting':'guess'},
 {'purpose':'test-only','form_result_fallbacks':('position',)}, {'purpose':'test-only','historical_metric_columns':(('concentricity','Error'),)},
 {'purpose':'test-only','reference_nominals':'yes'}])
def test_unknown_or_malformed_reporting_policies_are_rejected(change):
    with pytest.raises(ValueError):record(**change)


def test_legacy_record_defaults_to_existing_quality_purpose():
    assert record().purpose=='quality'
