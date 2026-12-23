"""Normal-app replacement policy: sourced output replaces prior draft Results."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from am_cmm import desktop, packet_writer, workbook
from am_cmm.packet_models import ControlColumn, TransferOptions
from am_cmm.service import transfer_package
from tools.generate_fixtures import FORMULA, make_pdf, make_workbook

MAIN='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/package/2006/relationships'
DOCREL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
CONTENT='http://schemas.openxmlformats.org/package/2006/content-types'


def inputs(tmp_path,old,layout='candidate',*,method=None,actual='5.0031'):
    result_col,tool_col=('G','J') if layout=='candidate' else ('F','I')
    req='F17' if layout=='candidate' else 'E17'
    def edit(_,sheet):
        sheet[req]='Ø5.000 ±0.010'
        sheet[result_col+'17']=old
        sheet[tool_col+'17']=method
    form=make_workbook(tmp_path/'input.xlsx',layout,mutate=edit)
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides={0:{'nominal':'5.000','actual':actual,'upper':'+0.010','lower':'-0.010','deviation':'0.0031'}})
    return form,pdf,result_col,tool_col


def review(book,characteristic='12'):
    sheet=book[book.sheetnames[-1]]
    headers=[c.value for c in sheet[8]]
    return [dict(zip(headers,row)) for row in sheet.iter_rows(min_row=9,values_only=True)
            if str(row[headers.index('Char No.')])==characteristic and row[headers.index('Target disposition')]]


@pytest.mark.parametrize('layout',['candidate','v512'])
@pytest.mark.parametrize('old',['5.0024',0,FORMULA,'5.0031',5.0031])
def test_guided_transfer_replaces_existing_results_and_records_previous_value(tmp_path,layout,old):
    form,pdf,col,tool=inputs(tmp_path,old,layout)
    hashes={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf)}
    def unexpected(question):pytest.fail('No missing facts in this fixture: '+question.key)

    result=desktop.transfer_guided(form,(pdf,),unexpected,store_dir=tmp_path/'rules')

    with closing(load_workbook(result.output_path,data_only=False)) as book,closing(load_workbook(form,data_only=False)) as original:
        sheet=book['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert sheet[col+'17'].value=='5.0031' and sheet[col+'17'].data_type=='s'
        assert sheet[tool+'17'].value=='CMM'
        row,=review(book)
        assert str(row['Existing value'])==str(old)
        assert row['Value written']==row['Source value']=='5.0031'
        assert row['Source column']=='Actual' and str(row['PDF page'])=='1' and str(row['CMM line'])=='100'
        assert 'EXISTING_RESULT_REPLACED' in row['Reason']
        for address in ('C17','D17','E17','F17') if layout=='candidate' else ('B17','C17','D17','E17'):
            assert sheet[address].value==original[sheet.title][address].value
    assert result.coverage['replaced_targets']>=1
    assert hashes=={p:sha256(p.read_bytes()).hexdigest() for p in hashes}


def test_replacement_preserves_existing_tooling_and_flags_method_disagreement(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024',method='Comparator')
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0031'
        assert book['AS9102 Form 3']['J17'].value=='Comparator'
        row,=review(book)
        assert 'EXISTING_TOOLING_CONFLICT' in row['Target validation']


def test_cli_replacement_summary_and_saved_workbook_agree(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024')
    output=tmp_path/'cli-draft.xlsx'
    run=subprocess.run([sys.executable,'-m','am_cmm','transfer','--form3',str(form),
                        '--report',str(pdf),'--output',str(output)],
                       cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True)
    assert run.returncode==0,run.stderr
    assert 'Results replaced previous entries' in run.stdout
    with closing(load_workbook(output)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0031'
        assert book['AS9102 Form 3']['J17'].value=='CMM'
        assert review(book)[0]['Existing value']=='5.0024'
        assert any('replaced)' in str(c.value) for row in book[book.sheetnames[-1]].iter_rows(min_row=1,max_row=7) for c in row)


def test_changed_pdf_replaces_the_previous_draft_in_another_saved_copy(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024')
    first=transfer_package(form,(pdf,),tmp_path/'first.xlsx')
    fingerprint=sha256(first.output_path.read_bytes()).hexdigest()
    make_pdf(pdf,record_overrides={0:{'nominal':'5.000','actual':'5.0040','upper':'+0.010','lower':'-0.010'}})
    second=transfer_package(first.output_path,(pdf,),tmp_path/'second.xlsx')
    with closing(load_workbook(second.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0040'
        row,=review(book)
        assert row['Existing value']=='5.0031' and row['Value written']=='5.0040'
    assert sha256(first.output_path.read_bytes()).hexdigest()==fingerprint


def test_blocked_identity_never_replaces_existing_value(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024')
    make_pdf(pdf,header_overrides={'drawing':'Drawing No.: DIFFERENT-SYNTHETIC-JOB'})
    result=transfer_package(form,(pdf,),tmp_path/'blocked.xlsx')
    assert result.blocked and result.transferred==0
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0024'
        assert review(book)[0]['Value written'] is None


def test_ambiguous_existing_rows_stay_for_review_without_order_confirmation(tmp_path):
    def edit(_,sheet):
        for row,key,value in ((18,'13A','8.1000'),(22,'13B','8.2000')):
            sheet[f'C{row}']=key;sheet[f'E{row}']='Diameter';sheet[f'F{row}']='Ø5.000 ±0.010';sheet[f'G{row}']=value
    form=make_workbook(tmp_path/'input.xlsx',mutate=edit);pdf=make_pdf(tmp_path/'report.pdf')
    result=desktop.transfer_guided(form,(pdf,),lambda q:'hold' if q.key=='instances' else pytest.fail(q.key),store_dir=tmp_path/'rules')
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3']
        assert (sheet['G18'].value,sheet['G22'].value)==('8.1000','8.2000')
        assert 'REPORTING_SLOT_OR_EXPLICIT_BINDING_REQUIRED' in review(book,'13A')[0]['Reason']
        assert 'EXISTING_RESULT_NOT_REPLACED' in review(book,'13A')[0]['Reason']


def test_forged_previous_value_audit_never_publishes(tmp_path,monkeypatch):
    form,pdf,_,_=inputs(tmp_path,'5.0024')
    output=tmp_path/'forged.xlsx'
    def corrupt(source,draft,destination):
        rows=tuple(row|{'Existing value':'FAKE PRIOR VALUE'} if row.get('Char No.')=='12' else row for row in draft.review_rows)
        return workbook.write_draft(source,replace(draft,review_rows=rows),destination)
    monkeypatch.setattr(packet_writer,'write_draft',corrupt)
    with pytest.raises(ValueError,match='canonical|proof'):
        transfer_package(form,(pdf,),output)
    assert not output.exists()


def add_calc_chain(form,result_cell,*,sheet_path='xl/worksheets/sheet2.xml'):
    data=form.read_bytes()
    with ZipFile(BytesIO(data)) as original,ZipFile(form,'w') as saved:
        book=ET.fromstring(original.read('xl/workbook.xml'))
        sheet=next(x for x in book.find('{'+MAIN+'}sheets') if x.get('name')=='AS9102 Form 3')
        calc_path='xl/measurementCalcChain.xml'
        for part in original.infolist():
            content=original.read(part.filename)
            if part.filename=='xl/_rels/workbook.xml.rels':
                root=ET.fromstring(content);ET.SubElement(root,'{'+REL+'}Relationship',{'Id':'rIdSyntheticCalc','Type':DOCREL+'/calcChain','Target':'measurementCalcChain.xml'});content=ET.tostring(root)
            elif part.filename=='[Content_Types].xml':
                root=ET.fromstring(content);ET.SubElement(root,'{'+CONTENT+'}Override',{'PartName':'/'+calc_path,'ContentType':'application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml'});content=ET.tostring(root)
            saved.writestr(part,content)
        root=ET.Element('{'+MAIN+'}calcChain')
        ET.SubElement(root,'{'+MAIN+'}c',{'r':result_cell,'i':sheet.get('sheetId')})
        ET.SubElement(root,'{'+MAIN+'}c',{'r':'D3','i':'1'})
        saved.writestr(calc_path,ET.tostring(root))


def test_replaced_formula_removes_stale_calculation_chain_and_keeps_other_formulas(tmp_path):
    form,pdf,_,_=inputs(tmp_path,FORMULA)
    add_calc_chain(form,'G17')
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path,data_only=False)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0031'
        assert book['Metadata']['D3'].value=='=D2*2'
    with ZipFile(result.output_path) as saved,ZipFile(form) as original:
        assert 'xl/measurementCalcChain.xml' not in saved.namelist()
        assert b'/calcChain' not in saved.read('xl/_rels/workbook.xml.rels')
        assert b'/xl/measurementCalcChain.xml' not in saved.read('[Content_Types].xml')
        assert saved.read('xl/worksheets/sheet1.xml')==original.read('xl/worksheets/sheet1.xml')


def test_selected_control_column_is_not_changed_to_actual_when_replacing(tmp_path):
    from test_reporting_conventions import _component_inputs
    form,pdf=_component_inputs(tmp_path,'Position')
    with closing(load_workbook(form)) as book:
        book['AS9102 Form 3']['G17']='9.9999';book.save(form)
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx',options=TransferOptions(control_columns=(ControlColumn('12','Deviation'),)))
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='0.0017'
        row,=review(book)
        assert row['Source column']=='Deviation' and row['Source Actual']=='13.1250'


def test_manual_only_source_preserves_existing_entry_for_review(tmp_path):
    from test_packet_writer import _form,_pdf
    form=_form(tmp_path/'input.xlsx');pdf=_pdf(tmp_path/'report.pdf')
    with closing(load_workbook(form)) as book:
        book['AS9102 Form 3']['G22']='Prior thread entry';book.save(form)
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx',options=TransferOptions(pairing_confirmed=True))
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G22'].value=='Prior thread entry'
        row,=review(book,'17')
        assert 'NO_MACHINE_REPLACEMENT_SOURCE' in row['Reason']
        assert 'EXISTING_RESULT_NOT_REPLACED' in row['Reason']


def test_out_of_tolerance_actual_replaces_without_adjustment(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024',actual='5.0120')
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0120'
        assert 'OUT_OF_TOLERANCE' in review(book)[0]['Target validation']


def test_missing_source_keeps_existing_value_unverified(tmp_path):
    form,pdf,_,_=inputs(tmp_path,'5.0024')
    with closing(load_workbook(form)) as book:
        book['AS9102 Form 3']['C17']=999;book.save(form)
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='5.0024'
        row,=review(book,'999')
        assert 'SOURCE_ABSENT' in row['Reason'] and 'EXISTING_RESULT_NOT_REPLACED' in row['Reason']
        assert row['Value written'] is None
    assert result.kept_existing>=1 and result.review_count>=1


def test_array_formula_and_its_calculation_cache_are_retained_without_partial_writes(tmp_path):
    form,pdf,_,_=inputs(tmp_path,FORMULA)
    with closing(load_workbook(form)) as book:
        book['AS9102 Form 3']['G21']=None;book.save(form)
    add_calc_chain(form,'G17')
    source=form.read_bytes()
    with ZipFile(BytesIO(source)) as original,ZipFile(form,'w') as saved:
        for info in original.infolist():
            content=original.read(info.filename)
            if info.filename=='xl/worksheets/sheet2.xml':
                root=ET.fromstring(content)
                formula=root.find('.//{'+MAIN+'}c[@r="G17"]/{'+MAIN+'}f')
                formula.set('t','array');formula.set('ref','G17:I18');content=ET.tostring(root)
            saved.writestr(info,content)
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with ZipFile(result.output_path) as saved,ZipFile(form) as original:
        assert saved.read('xl/measurementCalcChain.xml')==original.read('xl/measurementCalcChain.xml')
        root=ET.fromstring(saved.read('xl/worksheets/sheet2.xml'))
        formula=root.find('.//{'+MAIN+'}c[@r="G17"]/{'+MAIN+'}f')
        assert formula is not None and formula.get('t')=='array' and formula.get('ref')=='G17:I18'


def test_calc_chain_relationship_cannot_delete_an_unrelated_worksheet(tmp_path):
    form,pdf,_,_=inputs(tmp_path,FORMULA)
    add_calc_chain(form,'G17')
    source=form.read_bytes()
    with ZipFile(BytesIO(source)) as original,ZipFile(form,'w') as saved:
        for info in original.infolist():
            content=original.read(info.filename)
            if info.filename=='xl/_rels/workbook.xml.rels':
                root=ET.fromstring(content)
                next(r for r in root if r.get('Id')=='rIdSyntheticCalc').set('Target','worksheets/sheet1.xml')
                content=ET.tostring(root)
            saved.writestr(info,content)
    output=tmp_path/'bad-chain.xlsx'
    with pytest.raises(ValueError,match='Unsupported XLSX XML'):
        transfer_package(form,(pdf,),output)
    assert not output.exists()
