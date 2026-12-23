"""Equivalent XLSX style tables must not revoke checked input decisions."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_automatic
from test_automatic_transfer import install,slot_form
from tools.generate_fixtures import make_pdf,make_workbook

NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'


def reindex_styles(source,copy,*,font_change=None,number_format=None):
    """Append equivalent styles/fonts and redirect cell style references only."""
    with ZipFile(source) as before,ZipFile(copy,'w') as after:
        styles=ET.fromstring(before.read('xl/styles.xml'))
        fonts=styles.find('{'+NS+'}fonts');font_count=len(fonts)
        for font in list(fonts):
            duplicate=deepcopy(font)
            if font_change:
                tag,value=font_change
                node=duplicate.find('{'+NS+'}'+tag)
                if node is None:node=ET.SubElement(duplicate,'{'+NS+'}'+tag)
                node.set('val',value)
            fonts.append(duplicate)
        fonts.set('count',str(len(fonts)))
        xfs=styles.find('{'+NS+'}cellXfs');count=len(xfs)
        for xf in list(xfs):
            duplicate=deepcopy(xf);duplicate.set('fontId',str(int(xf.get('fontId','0'))+font_count))
            if number_format is not None:duplicate.set('numFmtId',str(number_format))
            xfs.append(duplicate)
        xfs.set('count',str(len(xfs)))
        for info in before.infolist():
            content=before.read(info.filename)
            if info.filename=='xl/styles.xml':content=ET.tostring(styles)
            elif info.filename.startswith('xl/worksheets/') and info.filename.endswith('.xml'):
                root=ET.fromstring(content)
                for cell in root.iter('{'+NS+'}c'):
                    cell.set('s',str(int(cell.get('s','0'))+count))
                content=ET.tostring(root)
            after.writestr(info,content)
    return copy


@pytest.mark.parametrize('layout,col,tool',[('candidate','G','J'),('v512','F','I')])
def test_equivalent_reindexed_copy_reuses_checked_rules_through_normal_importer(tmp_path,layout,col,tool):
    form=slot_form(tmp_path/'setup.xlsx',layout,missing=True);pdf=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,pdf,store)
    copy=reindex_styles(form,tmp_path/'copy.xlsx')
    protected={p:sha256(p.read_bytes()).hexdigest() for p in (form,pdf,copy)}
    result=transfer_automatic(copy,(pdf,),store_dir=store)
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        sheet=book['AS9102 Form 3' if layout=='candidate' else 'Sheet1']
        assert (sheet[col+'17'].value,sheet[col+'18'].value,sheet[col+'22'].value)==('10.0042','5.0060','5.0040')
        assert sheet[tool+'17'].value==sheet[tool+'18'].value==sheet[tool+'22'].value=='CMM'
    assert protected=={p:sha256(p.read_bytes()).hexdigest() for p in protected}


@pytest.mark.parametrize('change',[{'font_change':('name','Other Synthetic Font')},
                                {'font_change':('charset','2')},{'number_format':1}])
def test_changed_font_definition_or_format_cannot_inherit_confirmations(tmp_path,change):
    form=slot_form(tmp_path/'setup.xlsx',missing=True);pdf=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,pdf,store)
    copy=reindex_styles(form,tmp_path/'changed.xlsx',**change)
    result=transfer_automatic(copy,(pdf,),store_dir=store)
    assert result.blocked and result.transferred==0
    assert any('SAVED_RULE_FORM_MISMATCH' in m for m in result.messages)
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G18'].value is None


def rich_requirement(path,font):
    data=path.read_bytes()
    with ZipFile(BytesIO(data)) as before,ZipFile(path,'w') as after:
        for info in before.infolist():
            payload=before.read(info.filename)
            if info.filename=='xl/worksheets/sheet2.xml':
                root=ET.fromstring(payload);cell=root.find('.//{'+NS+'}c[@r="F18"]')
                for child in list(cell):cell.remove(child)
                cell.set('t','inlineStr');inline=ET.SubElement(cell,'{'+NS+'}is')
                run=ET.SubElement(inline,'{'+NS+'}r');props=ET.SubElement(run,'{'+NS+'}rPr')
                ET.SubElement(props,'{'+NS+'}rFont',{'val':font})
                ET.SubElement(run,'{'+NS+'}t').text='Ø5.000 ±0.010'
                payload=ET.tostring(root)
            after.writestr(info,payload)


def test_changed_rich_run_font_with_same_text_and_cell_style_cannot_reuse_rule(tmp_path):
    form=slot_form(tmp_path/'setup.xlsx',missing=True);rich_requirement(form,'Arial')
    pdf=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules';install(form,pdf,store)
    rich_requirement(form,'IMS')
    result=transfer_automatic(form,(pdf,),store_dir=store)
    assert result.blocked and result.transferred==0


def test_version_one_records_remain_strict_after_table_reindexing(tmp_path):
    from am_cmm.guided import _form_signature
    from am_cmm.workbook import read_form3
    form=slot_form(tmp_path/'setup.xlsx',missing=True);pdf=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    path=install(form,pdf,store);record=json.loads(path.read_text())
    record.update(version=1,form_signature=_form_signature(read_form3(form,reporting_groups=True)))
    path.write_text(json.dumps(record))
    original=transfer_automatic(form,(pdf,),store_dir=store)
    assert not original.blocked
    copy=reindex_styles(form,tmp_path/'copy.xlsx')
    copied=transfer_automatic(copy,(pdf,),store_dir=store)
    assert copied.blocked and copied.transferred==0


def test_updated_requirement_text_remains_part_of_stable_signature(tmp_path):
    form=slot_form(tmp_path/'setup.xlsx',missing=True);pdf=make_pdf(tmp_path/'report.pdf');store=tmp_path/'rules'
    install(form,pdf,store);copy=reindex_styles(form,tmp_path/'copy.xlsx')
    with closing(load_workbook(copy)) as book:
        book['AS9102 Form 3']['F18']='Ø6.000 ±0.010';book.save(copy)
    result=transfer_automatic(copy,(pdf,),store_dir=store)
    assert result.blocked and result.transferred==0


def test_blank_shared_string_requirement_still_allows_independent_numbered_transfer(tmp_path):
    form=make_workbook(tmp_path/'job.xlsx');pdf=make_pdf(tmp_path/'report.pdf')
    raw=form.read_bytes()
    with ZipFile(BytesIO(raw)) as before,ZipFile(form,'w') as after:
        for info in before.infolist():
            content=before.read(info.filename)
            if info.filename=='xl/worksheets/sheet2.xml':
                root=ET.fromstring(content);cell=root.find('.//{'+NS+'}c[@r="F19"]')
                for child in list(cell):cell.remove(child)
                cell.set('t','s');content=ET.tostring(root)
            after.writestr(info,content)
    result=transfer_automatic(form,(pdf,),store_dir=tmp_path/'rules')
    assert not result.blocked
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value=='10.0042'
