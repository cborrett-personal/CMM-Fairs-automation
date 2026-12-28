"""A scoped TEST ONLY offset copy remains distinct from Profile evaluation."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.packet_models import SourceRef,TargetBinding,TransferOptions
from am_cmm.service import transfer_package
from tools.generate_fixtures import make_pdf,make_workbook


def inputs(tmp_path,layout='candidate'):
    col=3 if layout=='candidate' else 2
    def edit(_,sheet):
        for row in (17,18):
            sheet.cell(row,col+2).value='Profile'
            sheet.cell(row,col+3).value='Drawing profile requirement pending'
            sheet.cell(row,col+4).value=None;sheet.cell(row,col+7).value=None
    form=make_workbook(tmp_path/'form.xlsx',layout,mutate=edit)
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides={
        0:{'element_name':'PROFILE','characteristic':'Distance','nominal':'0.0000','actual':'-0.01230'},
        1:{'element_name':'PROFILE','characteristic':'Distance','nominal':'0.0000','actual':'-0.04560'},
        2:{'dim':'999'}})
    digest=sha256(pdf.read_bytes()).hexdigest()
    refs=tuple(SourceRef(digest,'machine',i,'Actual',role='profile_offset',transform='magnitude',
        mapping_evidence=f'SYNTHETIC inspector approval OFFSET-{i}: positive offset magnitude copy; evaluation pending')
        for i in (1,2))
    options=TransferOptions(test_only=True,bindings=tuple(TargetBinding(key,(ref,)) for key,ref in zip(('12','13'),refs)))
    return form,pdf,options


@pytest.mark.parametrize('layout,result_col,tool_col,sheet_name',[
    ('candidate','G','J','AS9102 Form 3'),('v512','F','I','Sheet1'),
])
def test_approved_profile_offsets_reopen_as_magnitudes_with_pending_review(tmp_path,layout,result_col,tool_col,sheet_name):
    form,pdf,options=inputs(tmp_path,layout)
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    result=transfer_package(form,(pdf,),tmp_path/'TEST_ONLY-draft.xlsx',options=options)
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book[sheet_name]
        assert [sheet[f'{result_col}{r}'].value for r in (17,18)]==['0.01230','0.04560']
        assert all(sheet[f'{tool_col}{r}'].value=='CMM' for r in (17,18))
        assert all(sheet[f'{result_col}{r}'].fill.fgColor.rgb=='FFFFF2CC' for r in (17,18))
        review=book[book.sheetnames[-1]];headers=[c.value for c in review[8]]
        rows=[dict(zip(headers,row)) for row in review.iter_rows(min_row=9,values_only=True)]
        copied=[row for row in rows if row.get('Char No.') in ('12','13')]
        assert [r['Source Actual'] for r in copied]==['-0.01230','-0.04560']
        assert all(r['Status']=='TRANSFERRED_REVIEW_REQUIRED' for r in copied)
        assert all(r['Transform']=='magnitude' and r['Mapping evidence'] for r in copied)
        assert all(r['PDF page'] and r['CMM line'] and r['Destination'] for r in copied)
        assert all('PROFILE_EVALUATION_PENDING' in r['Validation'] and 'TOLERANCE_NOT_VERIFIED' in r['Validation'] for r in copied)
        assert 'TEST ONLY' in review['A1'].value
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}


@pytest.mark.parametrize('change',[
    'production','no-evidence','unbound','nonzero-nominal','coordinate','axis-detail',
    'wrong-column','wrong-role','wrong-transform','multiple-sources',
])
def test_approval_cannot_bypass_other_profile_meaning_checks(change):
    from test_packet_planner import form,target,report,reading,plan,machine_ref
    first=reading('31',2,'-0.01230','Distance',element_name='PROFILE',nominal='0.0000')
    if change=='nonzero-nominal':first=replace(first,nominal='3.0')
    if change=='coordinate':first=replace(first,characteristic='Distance X')
    if change=='axis-detail':first=replace(first,detail_axis='Y',detail_actual='0.02')
    source=report('invented',first,reading('31',5,'-0.04560','Distance',nominal='0.0000'),reading('39',9))
    ref=machine_ref(source,1,role='profile_points' if change=='wrong-role' else 'profile_offset',
        transform='identity' if change=='wrong-transform' else 'magnitude',
        mapping_evidence='' if change=='no-evidence' else 'Synthetic inspector approval OFFSET-01')
    if change=='wrong-column':ref=replace(ref,column='Deviation')
    refs=(ref,replace(ref,source_index=2)) if change=='multiple-sources' else (ref,)
    bindings=() if change=='unbound' else (TargetBinding('31',refs),)
    result=plan(form(target('31',17,'Profile'),target('39',18)),source,
        test_only=change!='production',bindings=bindings,scalar_magnitude=True)
    assert not result.blocked and 'G17' not in dict(result.writes)
    assert dict(result.writes)['G18']=='3.0120'
    assert any('PROFILE_' in reason for reason in result.decisions[0].reasons)


def test_only_evidenced_source_reuses_the_rule_through_automatic_entry(tmp_path):
    from am_cmm.desktop import transfer_automatic
    from am_cmm.guided import register_local_rule
    from am_cmm.workbook import read_form3
    form,pdf,options=inputs(tmp_path)
    approved,other=options.bindings
    unapproved=replace(other,sources=(replace(other.sources[0],mapping_evidence=''),))
    options=replace(options,bindings=(approved,unapproved),
        workbook_sha256=read_form3(form,reporting_groups=True).sha256,
        report_sha256s=(sha256(pdf.read_bytes()).hexdigest(),))
    register_local_rule(form,(pdf,),options,label='Synthetic scoped profile copy',store_dir=tmp_path/'rules')
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert sheet['G17'].value=='0.01230' and sheet['J17'].value=='CMM'
        assert sheet['G18'].value is sheet['J18'].value is None
    # A changed report must not inherit the approval for the old source hash.
    make_pdf(pdf,record_overrides={0:{'element_name':'PROFILE','characteristic':'Distance',
        'nominal':'0.0000','actual':'-0.02230'},1:{'characteristic':'Distance','nominal':'0.0000'},2:{'dim':'999'}})
    changed=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    with closing(load_workbook(changed.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value is None
        assert book['AS9102 Form 3']['G18'].value is None
