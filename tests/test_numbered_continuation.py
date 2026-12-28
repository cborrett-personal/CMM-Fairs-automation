"""Synthetic full-width CMM entries continue a complete numbered sequence."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.desktop import transfer_automatic
from tools.generate_fixtures import make_workbook
from test_geopak_layout import _DETAIL_HEADINGS,_HEADINGS,_HEIGHT,_text


def inputs(tmp_path,layout='candidate',*,first=41,tokens=('3.125','60°','0.62 X 30','1.27 X 30'),
           kinds=('Distance','Angle','Chamfer','Chamfer'),gap=None):
    gap=len(kinds) if gap is None else gap
    col=3 if layout=='candidate' else 2
    def edit(_,sheet):
        sheet['B5']=None
        for row in range(17,23):
            for offset in (0,2,3,4,7):sheet.cell(row,col+offset).value=None
        rows=[(first,'Distance','33 ±0.1'),*((first+i,k,'R1 MAX' if k=='Radius' else '1 X 30°' if k=='Chamfer' else '60°' if k=='Angle' else '3.1') for i,k in enumerate(kinds,1)),(first+gap+1,'Diameter','Ø8 ±0.1')]
        for row,(key,kind,req) in enumerate(rows,17):
            sheet.cell(row,col).value=key;sheet.cell(row,col+2).value=kind;sheet.cell(row,col+3).value=req
    form=make_workbook(tmp_path/'form.xlsx',layout,mutate=edit)
    pdf=tmp_path/'report.pdf';c=Canvas(str(pdf),pagesize=(595,_HEIGHT),invariant=True);c.setFont('Helvetica',9)
    c.drawCentredString(298,_HEIGHT-35,'Measurement Report')
    for top,parts in ((53,[(31,'Date / time: 2033-02-03'),(300,'Customer: Sample Works')]),(70,[(31,'Drawing No.: AM-SYN-001'),(300,'Serial No.: 41')]),(87,[(31,'Issue No.: A'),(300,'Inspector: Example Operator')]),(104,[(31,'Title: Sample flange'),(300,'Notes:')]),(121,[(31,'Units: mm')]),(132,_HEADINGS),(142,_DETAIL_HEADINGS)):
        _text(c,top,parts)
    def machine(top,dim,kind,nom,actual):
        _text(c,top,[(68,str(dim)),(92,str(dim+300)),(117,'Synthetic feature'),(303,nom),(358,'+0.100'),(411,actual),(463,'+0.001')])
        _text(c,top+10,[(92,str(dim+100)),(117,kind),(358,'-0.100'),(463,'0.002')])
    machine(165,first,'Distance','33.000','33.0010')
    for i,token in enumerate(tokens):_text(c,198+i*20,[(43,token)])
    machine(230+len(tokens)*20,first+gap+1,'Diameter','8.000','8.0010')
    _text(c,805,[(43,'GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2'),(480,'- Page 1 of 1 -')]);c.save()
    return form,pdf


@pytest.mark.parametrize('layout,col,tool',[('candidate','G','J'),('v512','F','I')])
@pytest.mark.parametrize('first',[41,201])
def test_complete_continuation_is_generic_and_reopens_actual_cells(tmp_path,layout,col,tool,first):
    form,pdf=inputs(tmp_path,layout,first=first)
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as b:
        s=b['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert [s[col+str(r)].value for r in range(18,22)]==['3.125','60°','0.62 X 30','1.27 X 30']
        assert all(s[tool+str(r)].value=='CMM' for r in range(18,22))
        review=b[b.sheetnames[-1]];heads=[c.value for c in review[8]]
        rows=[dict(zip(heads,row)) for row in review.iter_rows(min_row=9,values_only=True)]
        selected=[r for r in rows if r.get('Rule')=='NUMBERED_CONTINUATION']
        assert len(selected)==4
        assert all(r['Source column']=='annotation' and r['PDF page']=='1' and r['Visual lines'] for r in selected)
        assert all(r['CMM line'] is None and r['CMM Dim No.'] is None for r in selected)
        assert all(str(first) in r['Mapping proposal'] and str(first+5) in r['Mapping proposal'] for r in selected)
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}


def test_single_radius_continues_without_hardcoded_characteristic(tmp_path):
    form,pdf=inputs(tmp_path,first=81,tokens=('R0.650',),kinds=('Radius',))
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as b:
        assert b['AS9102 Form 3']['G18'].value=='R0.650'
        assert b['AS9102 Form 3']['J18'].value=='CMM'


@pytest.mark.parametrize('tokens,kinds,gap',[
    (('3.125',),('Distance','Angle'),2),
    (('3.125','60°','0.62 X 30'),('Distance','Angle'),2),
    (('3.125','60°'),('Angle','Chamfer'),2),
])
def test_count_or_type_conflicts_do_not_shift_the_continuation(tmp_path,tokens,kinds,gap):
    form,pdf=inputs(tmp_path,tokens=tokens,kinds=kinds,gap=gap)
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as b:
        assert b['AS9102 Form 3']['G18'].value is b['AS9102 Form 3']['G19'].value is None


def test_explicit_mapping_has_priority_and_cannot_be_duplicated_by_continuation():
    from test_packet_planner import form,target,report,reading,annotation,plan,manual_ref
    from am_cmm.packet_models import TargetBinding
    f=form(target('1',17),target('2',18,'Radius'),target('3',19),target('8',20,'Radius'))
    r=report('synthetic',reading('1',2),reading('3',9),annotations=(annotation(6,'R0.650'),))
    bound=TargetBinding('8',(manual_ref(r,1),))
    result=plan(f,r,bindings=(bound,))
    assert dict(result.writes)['G20']=='R0.650'
    assert 'G18' not in dict(result.writes)
    assert result.decisions[-1].selections[0].rule=='EXPLICIT_SOURCE_BINDING'


@pytest.mark.parametrize('scenario',['unbounded','different-reports','different-articles','missing-target','reversed','explicit-label'])
def test_unverified_contexts_do_not_infer_numbers(scenario):
    from test_packet_planner import form,target,report,reading,annotation,plan
    f=form(target('1',17),target('2',18,'Radius'),target('3',19))
    if scenario=='missing-target':f=form(target('1',17),target('3',19))
    a=annotation(6,'R0.650','BUB_8' if scenario=='explicit-label' else '')
    if scenario=='different-reports':
        sources=(report('left',reading('1',2),annotations=(a,)),report('right',reading('3',9)))
    elif scenario=='different-articles':
        sources=(report('left',reading('1',2),annotations=(a,)),report('right',reading('3',9),serial='42'))
    else:
        records=(reading('3',2),reading('1',9)) if scenario=='reversed' else (reading('1',2),) if scenario=='unbounded' else (reading('1',2),reading('3',9))
        sources=(report('synthetic',*records,annotations=(a,)),)
    result=plan(f,*sources,**({'selected_article':'41'} if scenario=='different-articles' else {}))
    assert not any(d.target_key=='2' and d.rendered_value is not None for d in result.decisions)


def test_page_boundary_keeps_order_and_original_page_provenance():
    from test_packet_planner import form,target,report,reading,plan
    from am_cmm.models import ReportAnnotation
    f=form(target('7',17),target('8',18,'Radius'),target('9',19))
    r=report('synthetic',reading('7',2),reading('9',9,page=2),
             annotations=(ReportAnnotation(2,(3,),'R0.650','','synthetic unnumbered row'),))
    result=plan(f,r)
    assert dict(result.writes)['G18']=='R0.650'
    assert result.sources[-1].page==2
    assert 'page 1' in result.sources[-1].mapping_proposals[0] and 'page 2' in result.sources[-1].mapping_proposals[0]
