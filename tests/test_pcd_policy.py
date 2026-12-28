"""Invented PCD jobs prove measurement meaning before applying any scale factor."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.packet_models import SourceRef, TargetBinding, TransferOptions
from am_cmm.service import transfer_package
from tools.generate_fixtures import make_pdf, make_workbook


def journey(tmp_path, *, feature='Ø94_pcd', kind='Diameter', actual='94.0204',
            nominal='94.0000', requirement='Ø94 ±0.1000', mapping=None, layout='candidate', extra=None, shared=False):
    char_col=3 if layout=='candidate' else 2
    def edit(_,sheet):
        sheet.cell(17,char_col+2).value='PCD'
        sheet.cell(17,char_col+3).value=requirement
        if shared:
            for row,key in ((17,'12A'),(18,'12B')):
                sheet.cell(row,char_col).value=key
                sheet.cell(row,char_col+2).value='PCD'
                sheet.cell(row,char_col+3).value=requirement
    form=make_workbook(tmp_path/'form.xlsx',layout,mutate=edit)
    overrides={0:{'element_name':feature,'characteristic':kind,'nominal':nominal,
                  'actual':actual,'upper':'+0.1000','lower':'-0.1000'}}
    if extra:
        overrides[1]={'dim':'12','element_name':'Ø94_pcd','characteristic':'Diameter',
                      'nominal':'94.0000','actual':'94.0204','upper':'+0.1000','lower':'-0.1000',**extra}
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides=overrides)
    source_hash=sha256(pdf.read_bytes()).hexdigest()
    ref=SourceRef(source_hash,'machine',1,'Actual',role='length',
        transform='pcd_radius_to_diameter',mapping_evidence=mapping) if mapping is not None else None
    options=TransferOptions(bindings=(TargetBinding('12',(ref,)),) if ref else ())
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx',options=options)
    sheet_name='AS9102 Form 3' if layout=='candidate' else 'Sheet1'
    result_col='G' if layout=='candidate' else 'F';tool_col='J' if layout=='candidate' else 'I'
    with closing(load_workbook(result.output_path)) as book:
        sheet=book[sheet_name]
        values=(sheet[result_col+'17'].value,sheet[tool_col+'17'].value)
        assert sheet.cell(17,char_col+3).value==requirement
        review=book[book.sheetnames[-1]];headers=[c.value for c in review[8]]
        rows=[dict(zip(headers,row)) for row in review.iter_rows(min_row=9,values_only=True)]
        target_keys=('12A','12B') if shared else ('12',)
        target_rows=[r for r in rows if r.get('Char No.') in target_keys]
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}
    return result,values,target_rows


@pytest.mark.parametrize('layout',['candidate','v512'])
def test_explicit_pcd_diameter_is_not_doubled_and_has_saved_trace(tmp_path,layout):
    result,values,rows=journey(tmp_path,layout=layout)
    assert not result.blocked and values==('94.0204','CMM')
    row=rows[0]
    assert row['Source Actual']=='94.0204' and row['Element name']=='Ø94_pcd'
    assert row['Source characteristic']=='Diameter' and row['Conversion factor']=='1'
    assert row['Value written']=='94.0204' and row['Mapping evidence']
    assert row['PDF page'] and row['CMM line'] and row['Destination']


@pytest.mark.parametrize('kind,feature,mapping',[
    ('Radius','Pitch circle radius',None),
    ('Radius','R73','Reviewed program definition SYN-RAD-01: this feature is the required pitch-circle radius'),
    ('Position X','PITCH_COORD','Reviewed program definition SYN-X-01: X is the required pitch-circle radius'),
    ('Position Y','PITCH_COORD','Reviewed program definition SYN-Y-01: Y is the required pitch-circle radius'),
])
def test_confirmed_pitch_radius_doubles_actual_with_mapping_trace(tmp_path,kind,feature,mapping):
    result,values,rows=journey(tmp_path,kind=kind,feature=feature,nominal='73.0000',actual='72.9768',
        requirement='Ø146 ±0.2000',mapping=mapping)
    assert not result.blocked and values==('145.9536','CMM')
    row=rows[0]
    assert row['Source Actual']=='72.9768' and row['Conversion factor']=='2'
    assert row['Value written']=='145.9536' and row['Mapping evidence']
    assert 'PROGRAM_REQUIREMENT_NOMINAL_CONFLICT' not in (row['Validation'] or '')
    assert 'PROGRAM_REQUIREMENT_TOLERANCE_CONFLICT' not in (row['Validation'] or '')


@pytest.mark.parametrize('kind,feature',[
    ('Position X','PCD coordinate'),('Position Y','PCD coordinate'),
    ('Radius','R73'),('Diameter','HOLE_1'),('Radius','HOLE_1'),
])
def test_unconfirmed_coordinate_or_unrelated_hole_does_not_supply_pcd(tmp_path,kind,feature):
    result,values,rows=journey(tmp_path,kind=kind,feature=feature,nominal='73.0000',actual='72.9768',
        requirement='Ø146 ±0.2000')
    assert not result.blocked and values==(None,None)
    assert rows[0]['Status']=='NEEDS_REVIEW' and 'PCD_' in rows[0]['Reason']


def test_competing_pcd_diameters_are_reviewed_not_listed(tmp_path):
    result,values,rows=journey(tmp_path,extra={'element_name':'Ø94_pcd_SECOND','actual':'94.0304'})
    assert not result.blocked and values==(None,None)
    assert 'PCD_FEATURE_MATCH_AMBIGUOUS' in rows[0]['Reason']


@pytest.mark.parametrize('mapped',[False,True])
def test_explicit_pcd_diameter_is_preferred_over_a_derived_radius(tmp_path,mapped):
    result,values,rows=journey(tmp_path,feature='Pitch circle radius' if not mapped else 'R47',
        kind='Radius',nominal='47.0000',actual='47.0001',extra={'actual':'94.0204'},
        mapping='SYN-R47 reviewed as required pitch-circle radius' if mapped else None)
    assert not result.blocked and values==('94.0204','CMM')
    assert rows[0]['Rule']=='PCD_DIAMETER_ACTUAL' and rows[0]['Conversion factor']=='1'
    assert rows[0]['Source record']=='2'


def test_unrelated_hole_does_not_compete_with_a_named_pcd_diameter(tmp_path):
    result,values,rows=journey(tmp_path,extra={'element_name':'HOLE_DIAMETER','actual':'93.9100'})
    assert not result.blocked and values==('94.0204','CMM')
    assert len(rows)==1 and rows[0]['Source record']=='1'


@pytest.mark.parametrize('kind,evidence,actual',[
    ('Radius','','72.9768'),('Position X','','72.9768'),
    ('Position X','SYN-REVIEWED','-72.9768'),('Position Z','SYN-REVIEWED','72.9768'),
    ('Diameter','SYN-REVIEWED','72.9768'),
])
def test_invalid_radius_mappings_hold_only_their_target(tmp_path,kind,evidence,actual):
    result,values,rows=journey(tmp_path,feature='UNDEFINED_FEATURE',kind=kind,nominal='73.0000',
        actual=actual,requirement='Ø146 ±0.2000',mapping=evidence)
    assert not result.blocked and values==(None,None)
    assert 'PCD_' in rows[0]['Reason']
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G19'].value=='25.0600'


@pytest.mark.parametrize('actual,expected',[
    ('73.0000','146.0000'),('+72.97680','+145.95360'),
])
def test_converted_result_keeps_decimal_precision_without_float_rounding(tmp_path,actual,expected):
    result,values,_=journey(tmp_path,kind='Radius',feature='PCD_RADIUS',nominal='73.0000',
        actual=actual,requirement='146 ±0.2000')
    assert not result.blocked and values==(expected,'CMM')


def test_long_decimal_source_is_not_rounded_by_the_planner():
    from test_packet_planner import form,target,report,reading,plan
    f=form(target('31',17,'PCD','146 ±0.2'))
    r=report('invented',reading('31',2,'72.976812345678901234567890123456789','Radius',
        element_name='PCD_RADIUS',nominal='73.0000',upper='0.1',lower='-0.1'))
    assert dict(plan(f,r).writes)['G17']=='145.953624691357802469135780246913578'


def test_out_of_tolerance_radius_transfers_the_unchanged_conversion_and_flags_it(tmp_path):
    result,values,rows=journey(tmp_path,kind='Radius',feature='PCD_RADIUS',nominal='73.0000',
        actual='73.2000',requirement='146 ±0.2000')
    assert not result.blocked and values==('146.4000','CMM')
    assert 'OUT_OF_TOLERANCE' in rows[0]['Validation']


def test_pcd_definition_cannot_be_inferred_from_a_hole_on_a_pitch_circle(tmp_path):
    result,values,_=journey(tmp_path,feature='HOLE_ON_PCD')
    assert not result.blocked and values==(None,None)


def test_shared_parent_pcd_retains_conversion_trace_for_each_target(tmp_path):
    result,values,rows=journey(tmp_path,feature='PCD_RADIUS',kind='Radius',nominal='73.0000',
        actual='72.9768',requirement='146 ±0.2000',shared=True)
    assert not result.blocked and values==('145.9536','CMM')
    assert len(rows)==2
    assert all(r['Conversion factor']=='2' and r['Mapping evidence'] for r in rows)
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G18'].value=='145.9536'
        assert book['AS9102 Form 3']['J18'].value=='CMM'


def test_reviewed_radius_rule_reuses_automatically_without_options_picker(tmp_path):
    from am_cmm.desktop import transfer_automatic
    from am_cmm.guided import register_local_rule
    from am_cmm.workbook import read_form3
    result,_,_=journey(tmp_path,kind='Position X',feature='PITCH_COORD',actual='72.9768',
        nominal='73.0000',requirement='146 ±0.2000')
    form=tmp_path/'form.xlsx';pdf=tmp_path/'report.pdf';digest=sha256(pdf.read_bytes()).hexdigest()
    evidence='SYNTHETIC program approval RAD-01: this X value is the pitch-circle radius'
    ref=SourceRef(digest,'machine',1,'Actual',role='length',transform='pcd_radius_to_diameter',mapping_evidence=evidence)
    options=TransferOptions(bindings=(TargetBinding('12',(ref,)),),reference='SYNTHETIC-RAD-01',
        workbook_sha256=read_form3(form,reporting_groups=True).sha256,report_sha256s=(digest,))
    register_local_rule(form,(pdf,),options,label='Invented confirmed pitch radius',store_dir=tmp_path/'rules')
    automatic=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules',output_path=tmp_path/'automatic.xlsx')
    assert not automatic.blocked
    with closing(load_workbook(automatic.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='145.9536'
        assert book['AS9102 Form 3']['J17'].value=='CMM'
        review=book[book.sheetnames[-1]]
        assert evidence in str(list(review.values))


def test_changed_pdf_actual_reaches_the_saved_result(tmp_path):
    journey(tmp_path,feature='PCD_RADIUS',kind='Radius',nominal='73.0000',actual='72.9768',requirement='146 ±0.2000')
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides={0:{'element_name':'PCD_RADIUS','characteristic':'Radius',
        'nominal':'73.0000','actual':'73.0010','upper':'+0.1000','lower':'-0.1000'}})
    result=transfer_package(tmp_path/'form.xlsx',(pdf,),tmp_path/'changed-draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='146.0020'
        assert book['AS9102 Form 3']['J17'].value=='CMM'


@pytest.mark.parametrize('case',['gdt','axes','nominal','ambiguous-radius','ambiguous-preference'])
def test_uncertain_pcd_meaning_stays_unwritten_without_blocking_other_measurements(case):
    from test_packet_planner import form,target,report,reading,plan,machine_ref
    kind='Position' if case=='gdt' else 'PCD'
    f=form(target('31',17,kind,'146 ±0.2'),target('39',18,'Distance','3.0'))
    first=reading('31',2,'72.9768','Radius',element_name='PCD_RADIUS',nominal='73.0000',upper='0.1',lower='-0.1')
    bindings=()
    if case=='axes':
        from dataclasses import replace
        first=replace(first,detail_axis='Y',detail_actual='0.1')
    if case=='nominal':
        from dataclasses import replace
        first=replace(first,nominal='74.0000')
    extras=[]
    if case=='ambiguous-radius':
        extras=[reading('31',5,'72.9868','Radius',element_name='PCD_RADIUS_2',nominal='73.0000')]
    if case=='ambiguous-preference':
        extras=[reading('31',5,'146.0100','Diameter',element_name='Ø146_pcd',nominal='146.0'),
                reading('31',8,'146.0200','Diameter',element_name='Ø146_pcd_SECOND',nominal='146.0')]
    source=report('invented',first,*extras,reading('39',15))
    if case in ('gdt','ambiguous-preference'):
        ref=machine_ref(source,1,role='length',transform='pcd_radius_to_diameter',mapping_evidence='SYNTHETIC review R-01')
        bindings=(TargetBinding('31',(ref,)),)
    result=plan(f,source,bindings=bindings)
    assert not result.blocked and 'G17' not in dict(result.writes)
    assert dict(result.writes)['G18']=='3.0120'
    assert any('PCD_' in reason for reason in result.decisions[0].reasons)


@pytest.mark.parametrize('field',['Conversion factor','Mapping evidence'])
def test_canonical_proof_rejects_falsified_conversion_trace(tmp_path,monkeypatch,field):
    from dataclasses import replace
    from am_cmm import packet_writer,workbook
    original=packet_writer.write_draft
    def corrupt(input_path,draft,output_path):
        rows=tuple(dict(row,**{field:'UNVERIFIED'}) if row.get('Char No.')=='12' else row for row in draft.review_rows)
        return original(input_path,replace(draft,review_rows=rows),output_path)
    monkeypatch.setattr(packet_writer,'write_draft',corrupt)
    with pytest.raises(ValueError,match='canonical'):
        journey(tmp_path,kind='Radius',feature='PCD_RADIUS',nominal='73.0000',actual='72.9768',requirement='146 ±0.2')
