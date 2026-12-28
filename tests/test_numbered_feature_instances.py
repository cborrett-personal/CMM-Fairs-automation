"""Complete numbered features map generically; no private rule store is required."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_automatic
from tools.generate_fixtures import make_pdf,make_workbook


def inputs(tmp_path,layout='candidate',*,parent=47,shifted=False):
    col=(3 if layout=='candidate' else 2)+(2 if shifted else 0)
    row=21 if shifted else 17
    def edit(_,sheet):
        for r,label in enumerate((f'{parent}a','b','C','d'),row):
            for offset in (0,2,3,4,7):sheet.cell(r,col+offset).value=None
            sheet.cell(r,col).value=label
            sheet.unmerge_cells(start_row=r,start_column=col+7,end_row=r,end_column=col+9)
        sheet.cell(row,col+2).value='Diameter'
        sheet.cell(row,col+3).value='4-OFF THRU HOLES\nØ7.25'
        sheet.merge_cells(start_row=row,start_column=col+2,end_row=row+3,end_column=col+2)
        sheet.merge_cells(start_row=row,start_column=col+3,end_row=row+3,end_column=col+3)
        sheet.merge_cells(start_row=row,start_column=col+7,end_row=row+3,end_column=col+9)
    form=make_workbook(tmp_path/'form.xlsx',layout,shifted=shifted,mutate=edit)
    values=('7.2531','7.2542','7.2517','7.2528')
    overrides={i:{'dim':str(parent),'element_name':f'Ø7.25_{i+1}','characteristic':'Diameter',
        'nominal':'7.2500','upper':'+0.2500','lower':'-0.2500','actual':value} for i,value in enumerate(values)}
    overrides.update({4:{'dim':'998'},5:{'dim':'999'}})
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides=overrides)
    return form,pdf,col,row


@pytest.mark.parametrize('layout',['candidate','v512'])
@pytest.mark.parametrize('parent',[47,281])
@pytest.mark.parametrize('shifted',[False,True])
def test_numbered_features_reopen_correct_cells_without_saved_rules(tmp_path,layout,parent,shifted):
    form,pdf,col,row=inputs(tmp_path,layout,parent=parent,shifted=shifted)
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    store=tmp_path/'empty-rules'
    result=transfer_automatic(form,(pdf,),store_dir=store)
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['Inspection lot draft' if shifted else 'AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert [sheet.cell(r,col+4).value for r in range(row,row+4)]==['7.2531','7.2542','7.2517','7.2528']
        assert sheet.cell(row,col+7).value=='CMM'
        assert sheet.cell(row,col+3).value=='4-OFF THRU HOLES\nØ7.25'
        assert [sheet.cell(r,col).value for r in range(row,row+4)]==[f'{parent}a','b','C','d']
        assert sheet.cell(row+1,col+7).value is None
        review=book[book.sheetnames[-1]];headers=[c.value for c in review[8]]
        rows=[dict(zip(headers,r)) for r in review.iter_rows(min_row=9,values_only=True)]
        selected=[r for r in rows if r.get('Rule')=='NUMBERED_FEATURE_INSTANCE']
        assert len(selected)==4
        assert all(r['Mapping evidence'] and r['PDF page'] and r['CMM line'] and r['Destination'] for r in selected)
        assert [r['Source Actual'] for r in selected]==['7.2531','7.2542','7.2517','7.2528']
    assert not store.exists() or not list(store.glob('*.json'))
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}


@pytest.mark.parametrize('case',[
    'missing','excess','duplicate-index','reversed-index','mixed-stem','mixed-type',
    'nominal','tolerance','missing-program','padded-index','fair-nominal','fair-tolerance','fair-quantity','cross-report',
])
def test_ambiguous_numbered_instances_remain_unwritten(case):
    from dataclasses import replace
    from test_packet_planner import form,target,report,reading,plan
    requirement='Ø7.50 ±0.25' if case=='fair-nominal' else 'Ø7.25 ±0.1' if case=='fair-tolerance' else 'Ø7.25 ±0.25'
    if case=='fair-quantity':requirement='3-OFF HOLES\nØ7.25'
    f=form(*(target(f'31{suffix}',17+i,'Diameter',requirement) for i,suffix in enumerate('ABCD')))
    records=[reading('31',2+i*3,value,'Diameter',element_name=f'Ø7.25_{i+1}',nominal='7.2500',upper='0.2500',lower='-0.2500')
             for i,value in enumerate(('7.2531','7.2542','7.2517','7.2528'))]
    if case=='missing':records.pop()
    if case=='excess':records.append(reading('31',20,'7.2510','Diameter',element_name='Ø7.25_5',nominal='7.25',upper='.25',lower='-.25'))
    updates={
        'duplicate-index':{'element_name':'Ø7.25_1'},'reversed-index':{'element_name':'Ø7.25_3'},
        'mixed-stem':{'element_name':'OTHER_2'},'mixed-type':{'characteristic':'Distance'},
        'nominal':{'nominal':'7.5'},'tolerance':{'upper':'.2'},'missing-program':{'nominal':''},
        'padded-index':{'element_name':'Ø7.25_02'},
    }
    if case in updates:records[1]=replace(records[1],**updates[case])
    sources=(report('invented',*records),)
    if case=='cross-report':sources=(report('left',*records[:2]),report('right',*records[2:]))
    result=plan(f,*sources)
    assert not result.blocked and not result.writes
    assert all(d.reasons for d in result.decisions)


@pytest.mark.parametrize('kind,source_kind',[('PCD','Diameter'),('Position','Diameter'),('Profile','Distance')])
def test_instance_ids_cannot_establish_unknown_measurement_meaning(kind,source_kind):
    from test_packet_planner import form,target,report,reading,plan
    f=form(target('31A',17,kind),target('31B',18,kind))
    source=report('invented',*(reading('31',2+i*3,'0.0123',source_kind,
        element_name=f'HOLE_{i+1}',nominal='0.0000') for i in range(2)))
    result=plan(f,source)
    assert not result.blocked and not result.writes


def test_explicit_partial_binding_takes_priority_without_shifting_other_instances():
    from test_packet_planner import form,target,report,reading,plan,machine_ref
    from am_cmm.packet_models import TargetBinding
    f=form(*(target(f'31{suffix}',17+i,'Diameter','7.25') for i,suffix in enumerate('ABCD')))
    r=report('invented',*(reading('31',2+i*3,f'7.25{i+1}0','Diameter',element_name=f'Ø7.25_{i+1}',nominal='7.25') for i in range(4)))
    result=plan(f,r,bindings=(TargetBinding('31A',(machine_ref(r,2),)),))
    assert dict(result.writes)['G17']=='7.2520'
    assert all(f'G{row}' not in dict(result.writes) for row in (18,19,20))


def test_changed_source_actual_reaches_the_saved_numbered_instance(tmp_path):
    form,pdf,col,row=inputs(tmp_path)
    first=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    from am_cmm.parser import parse_cmm
    parsed=parse_cmm(pdf)
    records={i:{'dim':m.dim_no,'element_name':m.element_name,'characteristic':m.characteristic,
                'nominal':m.nominal,'actual':'7.2599' if i==2 else m.actual,'upper':m.upper,'lower':m.lower}
             for i,m in enumerate(parsed.records)}
    make_pdf(pdf,record_overrides=records)
    changed=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    with closing(load_workbook(first.output_path)) as a,closing(load_workbook(changed.output_path)) as b:
        assert a['AS9102 Form 3']['G19'].value=='7.2517'
        assert b['AS9102 Form 3']['G19'].value=='7.2599'
        assert b['AS9102 Form 3']['J17'].value=='CMM'


def test_numbered_distance_features_use_the_same_generic_rule():
    from test_packet_planner import form,target,report,reading,plan
    f=form(target('81A',17,'Distance','12 ±0.1'),target('81B',18,'Distance','12 ±0.1'))
    source=report('invented',reading('81',2,'12.0030','Distance',element_name='SPAN_1',nominal='12',lower='-.1',upper='.1'),
                  reading('81',5,'12.0040','Distance',element_name='SPAN_2',nominal='12.0',lower='-.10',upper='.10'))
    result=plan(f,source)
    assert dict(result.writes)=={'G17':'12.0030','J17':'CMM','G18':'12.0040','J18':'CMM'}
    assert all(d.selections[0].rule=='NUMBERED_FEATURE_INSTANCE' for d in result.decisions)
