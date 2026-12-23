"""Saved-cell acceptance for automatic reuse and review without questions."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from am_cmm import desktop
from am_cmm.guided import register_local_rule
from am_cmm.packet_models import ControlColumn, SourceRef, TargetBinding, TransferOptions
from tools.generate_fixtures import make_pdf, make_workbook
from test_guided_transfer import unprinted_units_report


def slot_form(path,layout='candidate',*,missing=False):
    col=3 if layout=='candidate' else 2
    def edit(_,sheet):
        if missing:sheet['B3']=None;sheet['B6']=None
        sheet.cell(18,col).value='13A';sheet.cell(22,col).value='13B'
        sheet.cell(22,col+2).value='Diameter';sheet.cell(22,col+3).value='Ø5.000 ±0.010'
    return make_workbook(path,layout,mutate=edit)


def install(form,report,store,*,label='Checked synthetic rule',**changes):
    digest=sha256(report.read_bytes()).hexdigest()
    options=TransferOptions(pairing_confirmed=True,dimensional_units='mm',test_only=True,
        reference='SYN-AUTO-001',workbook_sha256=sha256(form.read_bytes()).hexdigest(),
        report_sha256s=(digest,),bindings=(
            TargetBinding('13A',(SourceRef(digest,'machine',3,'Actual'),)),
            TargetBinding('13B',(SourceRef(digest,'machine',2,'Actual'),)),
        ))
    return register_local_rule(form,(report,),replace(options,**changes),label=label,store_dir=store)


def readback(path,layout='candidate'):
    with closing(load_workbook(path,data_only=False)) as book:
        sheet=book['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        values={c.coordinate:c.value for row in sheet for c in row}
        review=' '.join(str(c.value) for row in book[book.sheetnames[-1]] for c in row if c.value is not None)
    return values,review


def test_default_cli_automatically_applies_checked_rules_with_no_stdin(tmp_path):
    form=slot_form(tmp_path/'job.xlsx',missing=True)
    report=unprinted_units_report(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,report,store)
    output=tmp_path/'draft.xlsx'
    run=subprocess.run([sys.executable,'-m','am_cmm','transfer','--form3',str(form),
        '--report',str(report),'--output',str(output)],stdin=subprocess.DEVNULL,
        capture_output=True,text=True,cwd=Path(__file__).resolve().parents[1],
        env={**os.environ,'AM_CMM_DECISION_STORE':str(store)},timeout=20)
    assert run.returncode==0,run.stdout+run.stderr
    values,review=readback(output)
    assert (values['G17'],values['G18'],values['G22'])==('10.0042','5.0060','5.0040')
    assert values['J17']==values['J18']==values['J22']=='CMM'
    assert 'AUTOMATIC_RULE_APPLIED' in review and 'SYN-AUTO-001' in review
    assert 'TEST ONLY' in review


@pytest.mark.parametrize('layout,col,tool',[('candidate','G','J'),('v512','F','I')])
def test_automatic_saved_rule_fills_both_layouts_without_answers(tmp_path,layout,col,tool):
    form=slot_form(tmp_path/'job.xlsx',layout,missing=True)
    report=unprinted_units_report(tmp_path/'report.pdf');store=tmp_path/'rules'
    key=install(form,report,store).stem
    protected={p:sha256(p.read_bytes()).hexdigest() for p in (form,report)}
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    assert not result.blocked and result.test_only
    values,review=readback(result.output_path,layout)
    assert (values[col+'17'],values[col+'18'],values[col+'22'])==('10.0042','5.0060','5.0040')
    assert values[tool+'17']==values[tool+'18']==values[tool+'22']=='CMM'
    assert key in review and 'AUTOMATIC_RULE_APPLIED' in review
    assert 'TEST_ONLY' in result.output_path.name
    assert protected=={p:sha256(p.read_bytes()).hexdigest() for p in protected}


def test_no_saved_rule_copies_independent_matches_and_reviews_unassigned_group(tmp_path):
    form=slot_form(tmp_path/'job.xlsx');report=make_pdf(tmp_path/'report.pdf')
    result=desktop.transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    values,review=readback(result.output_path)
    assert not result.blocked
    assert (values['G17'],values['J17'])==('10.0042','CMM')
    assert values['G18'] is values['G22'] is values['J18'] is values['J22'] is None
    assert 'REPORTING_SLOT_OR_EXPLICIT_BINDING_REQUIRED' in review
    assert '5.0040' in review and '5.0060' in review
    assert 'AUTOMATIC_BASELINE' in review


@pytest.mark.parametrize('reason',['identity','units','printed-conflict','malformed'])
def test_unresolved_global_checks_save_zero_write_review_without_questions(tmp_path,reason):
    def edit(_,sheet):
        if reason=='identity':sheet['B3']=None
        if reason=='units':sheet['B6']=None
    form=make_workbook(tmp_path/'job.xlsx',mutate=edit)
    report=make_pdf(tmp_path/'report.pdf',**({'header_overrides':{'drawing':'Drawing No.: OTHER-SYNTHETIC-JOB'}} if reason=='printed-conflict' else {'record_overrides':{0:{'actual':'INVALID'}}} if reason=='malformed' else {}))
    result=desktop.transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    assert result.blocked and result.transferred==0
    values,review=readback(result.output_path)
    assert values['G17'] is values['J17'] is None
    assert values['G19']=='25.0500' and values['G20']==0
    assert {'identity':'IDENTITY_MISSING','units':'UNITS_MISSING','printed-conflict':'IDENTITY_CONFLICT','malformed':'INVALID'}[reason] in review


def test_equivalent_rule_records_do_not_create_a_false_choice(tmp_path):
    form=slot_form(tmp_path/'job.xlsx',missing=True);report=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    one=install(form,report,store)
    two=install(form,report,store,label='Same checked decisions',reference='SYN-AUTO-002')
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    assert not result.blocked and values['G18']=='5.0060' and values['G22']=='5.0040'
    assert one.stem in review and two.stem in review
    assert 'SAVED_RULES_AMBIGUOUS' not in review


def test_competing_rules_are_not_selected_by_file_order_and_baseline_still_transfers(tmp_path):
    form=slot_form(tmp_path/'job.xlsx');report=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,report,store)
    install(form,report,store,label='Conflicting assignments',bindings=())
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    assert not result.blocked and values['G17']=='10.0042'
    assert values['G18'] is values['G22'] is None
    assert 'SAVED_RULES_AMBIGUOUS' in review
    assert any('SAVED_RULES_AMBIGUOUS' in message for message in result.messages)


@pytest.mark.parametrize('change',['report','requirement','identifier'])
def test_changed_evidence_cannot_inherit_missing_fact_confirmations(tmp_path,change):
    form=slot_form(tmp_path/'job.xlsx',missing=True);report=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,report,store)
    if change=='report':make_pdf(report,record_overrides={0:{'actual':'10.0050'}})
    else:
        with closing(load_workbook(form)) as book:
            book['AS9102 Form 3']['F18' if change=='requirement' else 'B4']='Ø6.000 ±0.010' if change=='requirement' else 'B'
            book.save(form)
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    assert result.blocked and result.transferred==0
    assert values['G17'] is values['G18'] is values['G22'] is None
    assert 'AUTOMATIC_RULE_APPLIED' not in review


def test_invalid_rule_is_visible_and_does_not_stop_supported_baseline(tmp_path):
    form=make_workbook(tmp_path/'job.xlsx');report=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules';store.mkdir()
    (store/'broken.json').write_text('{')
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    assert not result.blocked and values['G17']=='10.0042'
    assert 'could not be validated' in review


@pytest.mark.parametrize('has_header_serial',[False,True])
def test_articles_are_selected_only_by_established_header_identity(tmp_path,has_header_serial):
    form=make_workbook(tmp_path/'job.xlsx',mutate=lambda _,s:setattr(s['B5'],'value','702' if has_header_serial else None))
    first=make_pdf(tmp_path/'first.pdf',header_overrides={'serial':'Serial No.: 701'})
    second=make_pdf(tmp_path/'second.pdf',header_overrides={'serial':'Serial No.: 702'},record_overrides={0:{'actual':'10.0071'}})
    result=desktop.transfer_automatic(form,(first,second),store_dir=tmp_path/'rules')
    values,review=readback(result.output_path)
    if has_header_serial:
        assert not result.blocked and values['G17']=='10.0071' and values['J17']=='CMM'
    else:
        assert result.blocked and values['G17'] is values['J17'] is None
        assert 'ARTICLE_SELECTION_REQUIRED' in review


@pytest.mark.parametrize('changed',['workbook','report'])
def test_input_change_during_rule_resolution_does_not_publish(tmp_path,monkeypatch,changed):
    from am_cmm import guided
    form=slot_form(tmp_path/'job.xlsx');report=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,report,store)
    discover=guided._saved_rules
    def mutate(*args,**kwargs):
        answer=discover(*args,**kwargs)
        if changed=='report':make_pdf(report,record_overrides={0:{'actual':'10.0050'}})
        else:
            with closing(load_workbook(form)) as book:
                book['AS9102 Form 3']['F18']='Ø6.000 ±0.010';book.save(form)
        return answer
    monkeypatch.setattr(guided,'_saved_rules',mutate)
    with pytest.raises(ValueError,match='changed'):
        desktop.transfer_automatic(form,(report,),store_dir=store)
    assert list(tmp_path.glob('*draft*'))==[]


@pytest.mark.parametrize('approved',[False,True])
def test_control_column_requires_an_existing_recorded_rule(tmp_path,approved):
    from test_reporting_conventions import _component_inputs
    form,report=_component_inputs(tmp_path,'Position');store=tmp_path/'rules'
    if approved:
        install(form,report,store,bindings=(),control_columns=(ControlColumn('12','Deviation'),))
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    if approved:
        assert (values['G17'],values['J17'])==('0.0017','CMM')
        assert 'Deviation' in review and result.test_only
    else:
        assert values['G17'] is values['J17'] is None
        assert 'RESULT_COLUMN_UNRESOLVED' in review


def test_recorded_scalar_magnitude_is_applied_without_a_sign_question(tmp_path):
    form=slot_form(tmp_path/'job.xlsx');report=make_pdf(tmp_path/'report.pdf',record_overrides={
        0:{'nominal':'-10.000','actual':'-10.0042','deviation':'-0.0042','upper':'+0.000','lower':'-0.010'}})
    store=tmp_path/'rules';install(form,report,store,scalar_magnitude=True)
    result=desktop.transfer_automatic(form,(report,),store_dir=store)
    values,review=readback(result.output_path)
    assert (values['G17'],values['J17'])==('10.0042','CMM')
    assert '-10.0042' in review and 'magnitude' in review
