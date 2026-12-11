"""Normalize only proven numeric serialization noise, never printed measurements."""
from copy import copy
from pathlib import Path
from xml.etree import ElementTree as E
from zipfile import ZipFile
from openpyxl import load_workbook
import pytest
from am_cmm.workbook import read_form3
from am_cmm.service import transfer
from tools.generate_distance_demo import make_distance_workbook,make_distance_pdf
NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def numeric_job(tmp_path,raw,*,kind='n',fmt=None):
    def edit(_book,form):
        form['F22']=14.6
        if fmt:form['F22'].number_format=fmt
    seed=make_distance_workbook(tmp_path/'seed.xlsx',mutate=edit)
    source=tmp_path/'job.xlsx'
    with ZipFile(seed)as old,ZipFile(source,'x')as new:
        for entry in old.infolist():
            value=old.read(entry)
            if entry.filename=='xl/worksheets/sheet2.xml':
                root=E.fromstring(value);cell=root.find(f'.//{NS}c[@r="F22"]')
                cell.set('t',kind);cell.find(NS+'v').text=raw
                value=E.tostring(root,encoding='utf-8')
            new.writestr(copy(entry),value)
    return source


def test_normal_importer_uses_proven_numeric_artifact_nominal_and_preserves_input(tmp_path):
    source=numeric_job(tmp_path,'17.600000000000001')
    pdf=make_distance_pdf(tmp_path/'report.pdf',record_overrides={3:{'nominal':'17.6000','actual':'17.6148','deviation':'+0.0148'}})
    before=source.read_bytes()
    outcome=transfer(source,pdf,tmp_path/'draft.xlsx')
    assert outcome.transferred==2
    book=load_workbook(outcome.output_path)
    assert book['AS9102 Form 3']['G22'].value=='17.6148'
    assert book['AS9102 Form 3']['J22'].value=='CMM'
    assert any('NUMERIC_SERIALIZATION_CANONICALIZED' in str(row) and '17.600000000000001' in str(row) for row in book['CMM Review'].values)
    assert source.read_bytes()==before
    book.close()


@pytest.mark.parametrize('raw',['14.600000000000001','123456789012345.6','1.234567890123456','NaN','Infinity','1e-320','1e309','1.79769313486232e308','2.2250738585072e-308','4_0.0'])
def test_numeric_values_without_proven_representation_are_held(tmp_path,raw):
    source=numeric_job(tmp_path,raw)
    form=read_form3(source)
    target,=[t for t in form.targets if t.char_no=='45']
    assert 'UNVERIFIED_NUMERIC_REQUIREMENT' in target.issue


def test_typed_high_precision_nominal_is_not_normalized(tmp_path):
    def edit(_book,form):form['F22']='14.600000000000001'
    source=make_distance_workbook(tmp_path/'job.xlsx',mutate=edit)
    pdf=make_distance_pdf(tmp_path/'report.pdf',record_overrides={3:{'nominal':'14.6000','actual':'14.6148','deviation':'+0.0148'}})
    out=transfer(source,pdf,tmp_path/'draft.xlsx')
    assert out.transferred==1
    target,=[t for t in read_form3(source).targets if t.char_no=='45']
    assert target.requirement=='14.600000000000001' and 'CANONICALIZED'not in target.requirement_evidence


def test_numeric_material_precision_boundary_cannot_round_to_a_source_nominal(tmp_path):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    source=numeric_job(tmp_path,'123456789012345.6')
    pdf=tmp_path/'report.pdf';c=Canvas(str(pdf),pagesize=A4,invariant=1)
    def line(top,xs,values,size=9):
        c.setFont('Helvetica',size)
        for x,t in zip(xs,values,strict=True):c.drawString(x,A4[1]-top,t)
    line(35,(30,),('GEOPAK',));line(55,(30,),('Measurement Report',))
    line(75,(30,),('Drawing No.: AM-SYN-001  Issue No.: A  Serial No.: SYN-001',))
    line(95,(30,),('Units: mm  Page 1 of 1',))
    xs=(30,65,100,280,350,420,490)
    line(114,xs,('Dim','Line','Element name','Nominal','Upper tol.','Actual','Deviation'))
    line(126,xs,('No.','El.no.','Characteristic','','Lower tol.','','Error'))
    line(154,xs,('45','260','SYN_DISTANCE','123456789012346','+0.050','123456789012346.0000','0.0000'),4)
    line(166,(65,100,350,490),('4','Distance Y','-0.000',''),4)
    c.showPage();c.save()
    out=transfer(source,pdf,tmp_path/'draft.xlsx')
    assert not out.blocked
    assert out.transferred==0
    book=load_workbook(out.output_path)
    assert book['AS9102 Form 3']['G22'].value is book['AS9102 Form 3']['J22'].value is None
    assert any('UNVERIFIED_NUMERIC_REQUIREMENT' in str(row)for row in book['CMM Review'].values)
    book.close()


@pytest.mark.parametrize('raw',['17.600000000000001','17.6'])
@pytest.mark.parametrize('sqref',['F22','Z1:Z2 F22'])
def test_conditional_number_format_cannot_hide_a_tolerance(tmp_path,raw,sqref):
    from openpyxl.formatting.rule import Rule
    from openpyxl.styles.differential import DifferentialStyle
    from openpyxl.styles.numbers import NumberFormat
    def edit(_book,form):
        form['F22']=17.6
        dxf=DifferentialStyle(numFmt=NumberFormat(numFmtId=164,formatCode='0.00" ±0.001"'))
        form.conditional_formatting.add(sqref,Rule(type='cellIs',operator='greaterThan',formula=['0'],dxf=dxf))
    seed=make_distance_workbook(tmp_path/'seed.xlsx',mutate=edit)
    source=tmp_path/'job.xlsx'
    with ZipFile(seed)as old,ZipFile(source,'x')as new:
        for entry in old.infolist():
            value=old.read(entry)
            if entry.filename=='xl/worksheets/sheet2.xml':
                root=E.fromstring(value);root.find(f'.//{NS}c[@r="F22"]/{NS}v').text=raw
                value=E.tostring(root,encoding='utf-8')
            new.writestr(copy(entry),value)
    pdf=make_distance_pdf(tmp_path/'report.pdf',record_overrides={3:{'nominal':'17.6000','actual':'17.6148','deviation':'+0.0148'}})
    out=transfer(source,pdf,tmp_path/'draft.xlsx')
    assert out.transferred==1
    book=load_workbook(out.output_path)
    assert book['AS9102 Form 3']['G22'].value is book['AS9102 Form 3']['J22'].value is None
    assert any('CONDITIONAL_REQUIREMENT_FORMAT' in str(row)for row in book['CMM Review'].values)
    book.close()


def test_decimal_exponent_outside_constructor_range_is_a_row_review_case(tmp_path):
    source=numeric_job(tmp_path,'1e999999999999999999999999999999999999')
    form=read_form3(source)
    target,=[t for t in form.targets if t.char_no=='45']
    assert 'UNVERIFIED_NUMERIC_REQUIREMENT' in target.issue


@pytest.mark.parametrize('raw',['0e-20000','-0e-20000'])
def test_scaled_zero_does_not_expand_a_huge_requirement_string(tmp_path,raw):
    source=numeric_job(tmp_path,raw)
    target,=[t for t in read_form3(source).targets if t.char_no=='45']
    assert target.requirement=='0'


def test_inherited_number_format_cannot_masquerade_as_general(tmp_path):
    from copy import deepcopy
    source=numeric_job(tmp_path,'17.600000000000001')
    patched=tmp_path/'inherited.xlsx'
    with ZipFile(source)as old:
        styles=E.fromstring(old.read('xl/styles.xml'))
        formats=styles.find(NS+'numFmts')
        if formats is None:formats=E.Element(NS+'numFmts');styles.insert(0,formats)
        E.SubElement(formats,NS+'numFmt',numFmtId='190',formatCode='0.00" ±0.001"');formats.set('count',str(len(formats)))
        bases=styles.find(NS+'cellStyleXfs');base=deepcopy(bases[0]);base.set('numFmtId','190');bases.append(base);bases.set('count',str(len(bases)))
        xfs=styles.find(NS+'cellXfs');style=deepcopy(xfs[0]);style.set('numFmtId','0');style.set('xfId',str(len(bases)-1));style.set('applyNumberFormat','0');xfs.append(style);xfs.set('count',str(len(xfs)))
        sheet=E.fromstring(old.read('xl/worksheets/sheet2.xml'));sheet.find(f'.//{NS}c[@r="F22"]').set('s',str(len(xfs)-1))
        with ZipFile(patched,'x')as new:
            for entry in old.infolist():
                value=E.tostring(styles,encoding='utf-8')if entry.filename=='xl/styles.xml'else E.tostring(sheet,encoding='utf-8')if entry.filename=='xl/worksheets/sheet2.xml'else old.read(entry)
                new.writestr(copy(entry),value)
    pdf=make_distance_pdf(tmp_path/'report.pdf',record_overrides={3:{'nominal':'17.6000','actual':'17.6148','deviation':'+0.0148'}})
    out=transfer(patched,pdf,tmp_path/'draft.xlsx')
    assert out.transferred==1
    book=load_workbook(out.output_path);assert book['AS9102 Form 3']['G22'].value is book['AS9102 Form 3']['J22'].value is None;book.close()
