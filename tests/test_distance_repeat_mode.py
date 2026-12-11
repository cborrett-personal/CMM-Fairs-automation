"""A positive-distance write through the repeat-mode parser and normal service."""
from copy import copy
from hashlib import sha256
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.service import transfer
from tools.generate_template_demo import seed_workbook, _header, _text


@pytest.mark.parametrize('component, annotation', [(False, False), (True, False), (False, True)])
def test_repeat_mode_distance_saves_scalar_actual_and_withholds_uncertainty(tmp_path, component, annotation):
    seeded = seed_workbook(tmp_path / 'seed.xlsx')
    source = tmp_path / 'distance.xlsx'
    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with ZipFile(seeded) as original, ZipFile(source, 'x') as fixture:
        for entry in original.infolist():
            contents = original.read(entry)
            if entry.filename == 'xl/worksheets/sheet5.xml':
                root = ET.fromstring(contents)
                for address, text in {'E17': 'Distance', 'F17': '14.250 ±0.040'}.items():
                    cell = root.find(f'.//{ns}c[@r="{address}"]')
                    for child in list(cell):
                        cell.remove(child)
                    cell.set('t', 'inlineStr')
                    ET.SubElement(ET.SubElement(cell, ns + 'is'), ns + 't').text = text
                contents = ET.tostring(root, encoding='utf-8')
            fixture.writestr(copy(entry), contents)
    pdf = tmp_path / 'repeat.pdf'
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=1)
    top = _header(canvas, 1, serial='SYN-SN-614', units='mm')
    canvas.drawCentredString(75, 842 - top, '1')
    canvas.drawCentredString(101, 842 - top, '470')
    _text(canvas, top, ((116, 'SYN_SLOT_SPAN'),))
    if component:
        _text(canvas, top, ((281, 'Z'),))
    for right, value in ((340, '14.250'), (391, '+0.040'), (448, '+14.2730'), (498, '+0.0230')):
        canvas.drawRightString(right, 842 - top, value)
    canvas.drawCentredString(101, 842 - top - 9.3, '87')
    _text(canvas, top + 9.3, ((116, 'Distance Z'),))
    canvas.drawRightString(392, 842 - top - 9.3, '-0.040')
    if annotation:
        _text(canvas, top + 32, ((43, '#BUB_1'),))
        _text(canvas, top + 48, ((43, 'PASS'),))
    _text(canvas, 805, ((43, 'GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2'), (480, '- Page 1 of 1 -')))
    canvas.showPage(); canvas.save()
    hashes = [sha256(p.read_bytes()).hexdigest() for p in (source, pdf)]

    outcome = transfer(source, pdf, tmp_path / 'draft.xlsx')

    held = component or annotation
    assert outcome.transferred == (0 if held else 1), outcome.messages
    book = load_workbook(outcome.output_path)
    assert book['AS9102 Form 3']['G17'].value == (None if held else '+14.2730')
    assert book['AS9102 Form 3']['J17'].value == (None if held else 'CMM')
    review = book['CMM Review']
    headers = [c.value for c in review[8]]
    rows = [dict(zip(headers, values, strict=True)) for values in review.iter_rows(min_row=9, values_only=True) if values[0]]
    row, = [r for r in rows if str(r['Char No.']) == '1' and r['Source kind'] == 'Machine record']
    assert str(row['PDF page']) == '1' and str(row['CMM line']) == '470'
    assert row['Source column'] == 'Actual' and row['Source value'] == '+14.2730'
    if held:
        reason = 'MULTI_COMPONENT_UNSUPPORTED' if component else 'ANNOTATED_CHARACTERISTIC_REVIEW'
        assert row['Status'] == 'NEEDS_REVIEW' and reason in row['Reason']
        assert row['Value written'] in (None, '')
        if annotation:
            assert any(r['Status'] == 'ANNOTATION' and r['Source value'] == 'PASS' for r in rows)
            assert any(r['Source kind'] == 'Balloon text' and r['Destination'] == "'AS9102 Form 3'!G17" for r in rows)
    else:
        assert book['AS9102 Form 3']['G17'].data_type == 's'
        assert row['Status'] == 'TRANSFERRED'
        assert 'LOCAL_DISTANCE_VERIFIED' in row['Validation']
        assert 'SIGN_VERIFIED' in row['Validation']
    assert row['Report SHA256'] == hashes[1]
    assert hashes == [sha256(p.read_bytes()).hexdigest() for p in (source, pdf)]
    book.close()
