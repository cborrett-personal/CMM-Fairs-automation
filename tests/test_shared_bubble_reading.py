"""One parent-associated source can supply multiple lettered Result cells."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_automatic
from tools.generate_fixtures import make_workbook
from test_packet_writer import _pdf


def inputs(tmp_path,layout,*,kind='Chamfer',manual=('0.82 X 30°',),measurements=()):
    col=3 if layout=='candidate' else 2
    def edit(_,sheet):
        sheet['B5']=None
        for row,key in ((17,'30a'),(18,'30B')):
            sheet.cell(row,col).value=key
            sheet.cell(row,col+2).value=kind
            sheet.cell(row,col+3).value='1 X 30° TYP' if kind=='Chamfer' else 'Ø5 ±0.1'
    form=make_workbook(tmp_path/'input.xlsx',layout,mutate=edit)
    report=_pdf(tmp_path/'report.pdf',measurements=measurements,
                manual_entries=('#BUB_30',*manual) if manual else ())
    return form,report


@pytest.mark.parametrize('layout,col,tool',[('candidate','G','J'),('v512','F','I')])
def test_one_chamfer_repeats_to_both_lettered_rows_through_automatic_importer(tmp_path,layout,col,tool):
    form,report=inputs(tmp_path,layout)
    protected={p:sha256(p.read_bytes()).hexdigest() for p in (form,report)}
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert sheet[col+'17'].value==sheet[col+'18'].value=='0.82 X 30°'
        assert sheet[tool+'17'].value is sheet[tool+'18'].value is None
        review=book[book.sheetnames[-1]];headers=[c.value for c in review[8]]
        rows=[dict(zip(headers,row)) for row in review.iter_rows(min_row=9,values_only=True)]
        shared=[r for r in rows if r['Char No.'] in ('30A','30B') and r['Component value']]
        assert len(shared)==2
        assert {r['Component value'] for r in shared}=={'0.82 X 30°'}
        assert len({r['Source ID'] for r in shared})==1
        assert all(r['PDF page']=='1' and r['Visual lines'] and r['Source column']=='annotation' for r in shared)
        assert all('SHARED_PARENT_READING' in r['Rule'] for r in shared)
    assert result.coverage['selected_readings']==2
    assert result.coverage['unique_selected_sources']==1
    assert protected=={p:sha256(p.read_bytes()).hexdigest() for p in protected}


@pytest.mark.parametrize('layout,col,tool',[('candidate','G','J'),('v512','F','I')])
def test_one_machine_actual_repeats_with_cmm_tooling_and_one_unique_source(tmp_path,layout,col,tool):
    form,report=inputs(tmp_path,layout,kind='Diameter',manual=(),
        measurements=(('30','301','1','Diameter','5.000','5.003100'),))
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert sheet[col+'17'].value==sheet[col+'18'].value=='5.003100'
        assert sheet[tool+'17'].value==sheet[tool+'18'].value=='CMM'
    assert result.coverage['selected_readings']==2 and result.coverage['unique_selected_sources']==1


def test_changed_shared_source_updates_both_saved_cells_without_editing_prior_draft(tmp_path):
    form,report=inputs(tmp_path,'candidate')
    first=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    digest=sha256(first.output_path.read_bytes()).hexdigest()
    _pdf(report,measurements=(),manual_entries=('#BUB_30','0.87 X 30°'))
    second=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(second.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value==book['AS9102 Form 3']['G18'].value=='0.87 X 30°'
    assert sha256(first.output_path.read_bytes()).hexdigest()==digest


@pytest.mark.parametrize('values',[('0.82 X 30°','0.87 X 30°'),('0.82 X 30°','0.82 X 30°')])
def test_two_manual_readings_never_use_the_single_reading_rule(tmp_path,values):
    form,report=inputs(tmp_path,'candidate',manual=values)
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value is book['AS9102 Form 3']['G18'].value is None
    assert result.coverage['unique_selected_sources']==0


def test_shared_reading_does_not_cross_incompatible_characteristic_types(tmp_path):
    form,report=inputs(tmp_path,'candidate')
    with closing(load_workbook(form)) as book:
        book['AS9102 Form 3']['E18']='Diameter';book.save(form)
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value is book['AS9102 Form 3']['G18'].value is None


@pytest.mark.parametrize('printed,expected',[('PASS','CONFORMS'),('PASS X2','CONFORMS'),('PASS X3',None)])
def test_one_parent_pass_can_repeat_but_printed_quantity_cannot_conflict(tmp_path,printed,expected):
    form,report=inputs(tmp_path,'candidate',kind='Thread',manual=(printed,))
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert sheet['G17'].value==sheet['G18'].value==expected
        assert sheet['J17'].value==sheet['J18'].value==('Thread Gauge' if expected else None)


def test_explicit_individual_source_suffix_is_not_expanded_to_other_instances():
    from test_packet_planner import form,target,report,reading,plan
    result=plan(form(target('30A',17),target('30B',18)),
                report('synthetic',reading('30',10,element_name='30A')))
    assert dict(result.writes)=={'G17':'3.0120','J17':'CMM'}
    assert result.decisions[1].rendered_value is None


def test_shared_group_cannot_select_different_control_fields_for_the_same_reading():
    from test_packet_planner import form,target,report,reading,plan
    from am_cmm.packet_models import ControlColumn
    result=plan(form(target('30A',17,'Position'),target('30B',18,'Position')),
        report('synthetic',reading('30',10,'0.050','Position',axis='Ryz',detail_axis='PH',
                                  detail_actual='0.030',deviation='0.010',error='0.020')),
        control_columns=(ControlColumn('30A','Deviation'),ControlColumn('30B','Error')))
    assert not result.writes
    assert all('SHARED_READING_CONFLICTING_FIELDS' in d.reasons for d in result.decisions)


def test_shared_machine_replaces_existing_zero_and_formula_and_keeps_tooling(tmp_path):
    form,report=inputs(tmp_path,'candidate',kind='Diameter',manual=(),
        measurements=(('30','301','1','Diameter','5.000','5.003100'),))
    with closing(load_workbook(form)) as book:
        sheet=book['AS9102 Form 3'];sheet['G17']=0;sheet['G18']='=IF(1=1,"",0)'
        sheet['J18']='Comparator';book.save(form)
    result=transfer_automatic(form,(report,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert sheet['G17'].value==sheet['G18'].value=='5.003100'
        assert (sheet['J17'].value,sheet['J18'].value)==('CMM','Comparator')
    assert result.coverage['replaced_targets']==2
