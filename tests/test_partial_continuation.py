"""Invented full-width values stop before an explicitly scoped inability range."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_automatic
from test_numbered_continuation import inputs


@pytest.mark.parametrize('layout,result_col,tool_col,sheet_name', [
    ('candidate','G','J','AS9102 Form 3'), ('v512','F','I','Sheet1'),
])
def test_numeric_prefix_transfers_but_missing_reading_stays_blank_and_highlighted(
    tmp_path, layout, result_col, tool_col, sheet_name,
):
    form,pdf=inputs(tmp_path, layout, first=301,
        tokens=('0.85RA','0.65RA','0.95RA','R0.25','R0.45','UNABLE TO CHECK BUB 308-312'),
        kinds=('Surface Finish',)*3+('Radius',)*2+('Distance',)*6)
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book[sheet_name]
        assert [sheet[f'{result_col}{r}'].value for r in range(18,23)] == [
            '0.85RA','0.65RA','0.95RA','R0.25','R0.45']
        assert [sheet[f'{tool_col}{r}'].value for r in range(18,23)] == [None,None,None,'CMM','CMM']
        assert sheet[f'{result_col}23'].value is None
        assert sheet[f'{tool_col}23'].value is None
        assert sheet[f'{result_col}23'].fill.patternType == 'solid'
        assert sheet[f'{result_col}23'].fill.fgColor.rgb == 'FFFFF2CC'
        assert all(sheet[f'{result_col}{r}'].value == 'UNABLE TO CHECK BUB 308-312' for r in range(24,29))
        assert all(sheet[f'{tool_col}{r}'].value is None for r in range(24,29))
        review=book[book.sheetnames[-1]];headers=[c.value for c in review[8]]
        rows=[dict(zip(headers,row)) for row in review.iter_rows(min_row=9,values_only=True)]
        missing=next(r for r in rows if r.get('Char No.')=='307')
        assert missing['Status']=='NEEDS_REVIEW'
        assert 'CONTINUATION_READING_MISSING' in missing['Reason']
        assert '308-312' in missing['Reason'] and 'page 1' in missing['Reason']
        assert pdf.name in missing['Reason'] and hashes[pdf] in missing['Reason']
        selected=[r for r in rows if r.get('Rule')=='NUMBERED_CONTINUATION']
        assert len(selected)==5
        assert all(r['PDF page']=='1' and r['Visual lines'] and r['Source column']=='annotation' for r in selected)
        assert all('TOOLING_METHOD_NOT_STATED' in r['Validation'] for r in selected[:3])
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}


@pytest.mark.parametrize('tokens,kinds,gap,expected', [
    (('R0.250','R0.450','UNABLE TO CHECK BUB 54-55'),
     ('Radius','Radius','Distance','Angle'),4,('R0.250','R0.450')),
    (('R0.250','R0.450','UNABLE TO CHECK BUB 54'),
     ('Radius','Radius','Distance','Angle'),4,(None,None)),
    (('R0.250','R0.450','R0.650','UNABLE TO CHECK BUB 54-55'),
     ('Radius','Radius','Distance','Angle'),4,(None,None)),
    (('R0.250','UNABLE TO CHECK BUB 54','R0.450','UNABLE TO CHECK BUB 55'),
     ('Radius','Radius','Distance','Angle'),4,(None,None)),
    (('R0.250','R0.450','UNABLE TO CHECK BUB 53-55'),
     ('Radius','Radius','Distance','Angle'),4,(None,'UNABLE TO CHECK BUB 53-55')),
    (('0.85RZ','R0.450','UNABLE TO CHECK BUB 54-55'),
     ('Surface Finish','Radius','Distance','Angle'),4,(None,None)),
])
def test_range_bounds_count_and_type_conflicts_do_not_shift_prefix(tmp_path,tokens,kinds,gap,expected):
    form,pdf=inputs(tmp_path,first=51,tokens=tokens,kinds=kinds,gap=gap)
    if tokens[0]=='0.85RZ':
        with closing(load_workbook(form)) as book:
            book['AS9102 Form 3']['F18']='Ra 1.5'
            book.save(form)
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert (sheet['G18'].value,sheet['G19'].value)==expected
        if expected==(None,None):
            assert sheet['J18'].value is sheet['J19'].value is None


def test_surface_parameter_can_continue_a_complete_gap_without_inventing_tooling(tmp_path):
    form,pdf=inputs(tmp_path,first=61,tokens=('Rz 2.350',),kinds=('Surface Finish',))
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G18'].value=='Rz 2.350'
        assert book['AS9102 Form 3']['J18'].value is None


def _highlight_only_inputs(tmp_path):
    form,pdf=inputs(tmp_path,first=51,tokens=('UNABLE TO CHECK BUB 53-54',),
                    kinds=('Distance','Angle','Distance'))
    with closing(load_workbook(form)) as book:
        sheet=book['AS9102 Form 3']
        for row in (17,19,20,21):
            for col in (3,5,6,7,10):sheet.cell(row,col).value=None
        book.save(form)
    return form,pdf


def test_missing_reading_can_produce_a_highlight_only_draft(tmp_path):
    form,pdf=_highlight_only_inputs(tmp_path)
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert sheet['G18'].value is sheet['J18'].value is None
        assert sheet['G18'].fill.fgColor.rgb=='FFFFF2CC'
        review=book[book.sheetnames[-1]]
        assert '0 Results written' in review['A6'].value


def test_highlight_only_output_is_verified_before_publication(tmp_path,monkeypatch):
    from am_cmm import workbook
    form,pdf=_highlight_only_inputs(tmp_path)
    # Simulate a style-writing failure; the real output guard must reject it.
    monkeypatch.setattr(workbook,'_highlight_cells',lambda *_:None)
    with pytest.raises(ValueError,match='highlighted destination'):
        transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')


@pytest.mark.parametrize('existing',[0,'=IF(1=1,"",1)'])
def test_missing_reading_preserves_existing_zero_or_formula(tmp_path,existing):
    form,pdf=inputs(tmp_path,first=51,tokens=('R0.250','UNABLE TO CHECK BUB 54-55'),
                    kinds=('Radius','Distance','Angle','Distance'))
    with closing(load_workbook(form)) as book:
        sheet=book['AS9102 Form 3'];sheet['G19']=existing;sheet['J19']='Existing method'
        original_fill=sheet['G19'].fill.fgColor.rgb;book.save(form)
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert sheet['G18'].value=='R0.250'
        assert sheet['G19'].value==existing and sheet['J19'].value=='Existing method'
        assert sheet['G19'].fill.fgColor.rgb==original_fill


def test_prefix_keeps_explicit_source_mapping_and_missing_target_ownership():
    from test_packet_planner import form,target,report,reading,annotation,plan,manual_ref
    from am_cmm.packet_models import TargetBinding
    f=form(target('31',17),target('32',18,'Radius'),target('33',19),target('34',20),
           target('35',21),target('39',22,'Radius'))
    source=report('invented',reading('31',2),reading('36',18),annotations=(
        annotation(6,'R0.250'),annotation(9,'UNABLE TO CHECK BUB 34-35')))
    result=plan(f,source,bindings=(TargetBinding('39',(manual_ref(source,1),)),))
    assert dict(result.writes)['G22']=='R0.250'
    assert 'G18' not in dict(result.writes) and 'G19' not in dict(result.writes)
    assert not any('CONTINUATION_READING_MISSING' in d.reasons for d in result.decisions)


def test_inability_range_in_another_article_cannot_complete_the_context():
    from test_packet_planner import form,target,report,reading,annotation,plan
    f=form(target('31',17),target('32',18,'Radius'),target('33',19),target('34',20))
    left=report('left',reading('31',2),annotations=(annotation(6,'R0.250'),))
    right=report('right',reading('35',18),serial='42',annotations=(
        annotation(9,'UNABLE TO CHECK BUB 34'),))
    result=plan(f,left,right,selected_article='41')
    assert 'G18' not in dict(result.writes)
    assert not any('CONTINUATION_READING_MISSING' in d.reasons for d in result.decisions)
