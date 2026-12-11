"""Verify that the public layout can carry an invented job without changing its package."""

from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from am_cmm.workbook import read_form3


_TEMPLATE = Path(__file__).resolve().parents[1] / 'templates' / 'am-fair-form3.xlsx'
_XML = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_RELEASE = 'xl/worksheets/sheet1.xml'
_OTHER = 'xl/worksheets/sheet2.xml'
_FORM1 = 'xl/worksheets/sheet3.xml'
_FORM3 = 'xl/worksheets/sheet5.xml'
_STYLES = 'xl/styles.xml'


def _cell(sheet, address, kind, value):
    cell = sheet.find(f'.//{_XML}c[@r="{address}"]')
    assert cell is not None, address
    for child in list(cell):
        cell.remove(child)
    if kind == 'inlineStr':
        ET.SubElement(ET.SubElement(cell, _XML + 'is'), _XML + 't').text = value
    elif kind == 'formula':
        ET.SubElement(cell, _XML + 'f').text = value
        kind = 'n'
    elif value is not None:
        ET.SubElement(cell, _XML + 'v').text = value
    cell.set('t', kind)
    return cell


def _scratch(path, changes=(), transforms=None):
    edits = {
        _RELEASE: {'H20': ('inlineStr', '00127-DWG')},
        _FORM1: {'I10': ('inlineStr', 'SER-0004'), 'I13': ('inlineStr', 'Q7')},
        _FORM3: {'E44': ('inlineStr', 'Diameter'), 'F44': ('inlineStr', 'Ø8.090 ±0.005')},
    }
    for member, address, kind, value in changes:
        edits.setdefault(member, {})[address] = (kind, value)
    transforms = transforms or {}
    with ZipFile(_TEMPLATE) as original, ZipFile(path, 'w') as scratch:
        for info in original.infolist():
            contents = original.read(info)
            if info.filename in edits or info.filename in transforms:
                root = ET.fromstring(contents)
                for address, args in edits.get(info.filename, {}).items():
                    _cell(root, address, *args)
                if info.filename in transforms:
                    transforms[info.filename](root)
                contents = ET.tostring(root, encoding='utf-8')
            scratch.writestr(info, contents)
    return path


def test_template_resolves_numbered_headers_and_linked_identity(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx'))

    assert form.issues == ()
    assert form.sheet_name == 'AS9102 Form 3'
    assert form.identities == {
        'part': '00127-DWG', 'drawing': '00127-DWG', 'revision': 'Q7', 'serial': 'SER-0004',
    }
    assert len(form.targets) == 149
    target, = (target for target in form.targets if target.char_no == '11')
    assert (target.results_cell, target.tooling_cell) == ('G44', 'J44')
    assert not target.issue
    assert not target.results_present and not target.tooling_present


def test_linked_release_revision_is_explicit_conflict_evidence(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_RELEASE, 'K20', 'inlineStr', 'Q8'),
    ]))

    assert 'revision' not in form.identities
    assert any('WORKBOOK_METADATA_AMBIGUOUS' in issue and 'Page 1!K20' in issue
               and 'AS9102 Form 1!I13' in issue for issue in form.issues)


def test_form1_process_rows_and_unlinked_sheet_do_not_supply_identity(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_RELEASE, 'H20', 'n', None),
        (_FORM1, 'I13', 'n', None),
        (_FORM1, 'I26', 'inlineStr', '7. Drawing Revision Level'),
        (_FORM1, 'I27', 'inlineStr', 'BODY-REV'),
        (_OTHER, 'C9', 'inlineStr', 'Drawing Number'),
        (_OTHER, 'C10', 'inlineStr', 'UNRELATED-DRAWING'),
        (_FORM3, 'F8', 'inlineStr', 'LOCAL-PART'),
        (_FORM1, 'C10', 'n', None),
        (_FORM1, 'F13', 'n', None),
    ]))

    assert form.issues == ()
    assert form.identities == {'part': 'LOCAL-PART', 'serial': 'SER-0004'}


def test_equal_unlinked_part_and_drawing_values_do_not_supply_drawing(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'F8', 'inlineStr', '00127-DWG'),
        (_FORM3, 'F12', 'inlineStr', 'SER-0004'),
    ]))

    assert form.issues == ()
    assert form.identities == {'part': '00127-DWG', 'serial': 'SER-0004'}


def test_link_to_nonidentity_slot_does_not_authorize_sibling_metadata(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'F8', 'formula', "'Page 1'!I22"),
        (_RELEASE, 'I22', 'inlineStr', '00127-DWG'),
        (_FORM3, 'F12', 'inlineStr', 'SER-0004'),
    ]))

    assert form.issues == ()
    assert form.identities == {'part': '00127-DWG', 'serial': 'SER-0004'}


def test_known_blank_linked_serial_slot_is_absent(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM1, 'I10', 'n', None),
    ]))

    assert form.issues == ()
    assert 'serial' not in form.identities
    assert form.identities['revision'] == 'Q7'


def test_unsupported_adjacent_formula_is_not_discarded_as_form_label(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C10', 'formula', '"2. Part Name:"'),
    ]))

    assert any('WORKBOOK_METADATA_UNVERIFIED' in issue and 'AS9102 Form 3!C10' in issue
               for issue in form.issues)


def test_numeric_tokens_preserve_text_leading_zeros(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_RELEASE, 'H20', 'n', '127.000'),
        (_FORM3, 'C17', 'inlineStr', '0011'),
    ]))

    assert form.issues == ()
    assert form.identities['drawing'] == form.identities['part'] == '127'
    assert form.targets[0].char_no == '0011'
    assert any(target.char_no == '11' for target in form.targets[1:])


def test_integral_decimal_participates_in_duplicate_characteristic_check(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C17', 'inlineStr', '11'),
    ]))

    assert 'DUPLICATE_CHAR_NO: 11' in form.issues
    assert form.sheet_path == ''


@pytest.mark.parametrize('token', ['11.1', 'NaN', 'Infinity', '4_0.0', '４０.０', '1E1000000'])
def test_nonintegral_or_nonfinite_numeric_characteristic_blocks_writes(tmp_path, token):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C44', 'n', token),
    ]))

    assert form.sheet_path == ''
    assert any('UNVERIFIED_CHAR_NO_FORMAT' in issue and 'C44' in issue for issue in form.issues)


@pytest.mark.parametrize('token', ['9007199254740993.0', '9007199254740993', '1000000000000000'])
def test_numeric_characteristics_beyond_excel_precision_cannot_conceal_duplicates(tmp_path, token):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C44', 'n', token),
    ]))

    assert form.sheet_path == ''
    assert any('UNVERIFIED_CHAR_NO_FORMAT' in issue and 'C44' in issue for issue in form.issues)


def test_long_text_characteristic_and_fifteen_digit_integer_remain_distinct(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C17', 'inlineStr', '9007199254740993'),
        (_FORM3, 'C44', 'n', '999999999999999.0'),
    ]))

    assert form.issues == ()
    assert form.targets[0].char_no == '9007199254740993'
    assert any(target.char_no == '999999999999999' for target in form.targets)


def test_exact_scientific_numeric_identifier_is_supported(tmp_path):
    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'C44', 'n', '4.0E1'),
    ]))

    assert form.issues == ()
    assert any(target.char_no == '40' for target in form.targets)


def test_formula_range_covering_an_unstored_characteristic_blocks_cleanly(tmp_path):
    def cover_missing_char(sheet):
        char = sheet.find(f'.//{_XML}c[@r="C17"]')
        for row in sheet.findall(f'./{_XML}sheetData/{_XML}row'):
            if char in list(row):
                row.remove(char)
        anchor = _cell(sheet, 'B17', 'formula', '1')
        formula = anchor.find(_XML + 'f')
        formula.set('t', 'array')
        formula.set('ref', 'B17:C17')

    form = read_form3(_scratch(tmp_path / 'fixture.xlsx', transforms={_FORM3: cover_missing_char}))

    assert form.sheet_path == ''
    assert any('UNVERIFIED_CHAR_NO_FORMULA' in issue and 'C17' in issue for issue in form.issues)


def test_custom_padding_blocks_an_integral_decimal_characteristic(tmp_path):
    def pad_char(sheet):
        char = sheet.find(f'.//{_XML}c[@r="C44"]')
        char.set('s', '0')

    def add_padding_format(styles):
        formats = ET.Element(_XML + 'numFmts')
        styles.insert(0, formats)
        ET.SubElement(formats, _XML + 'numFmt', numFmtId='190', formatCode='0000')
        formats.set('count', str(len(formats)))
        styles.find(f'{_XML}cellXfs/{_XML}xf').set('numFmtId', '190')

    form = read_form3(_scratch(tmp_path / 'fixture.xlsx',
                               transforms={_FORM3: pad_char, _STYLES: add_padding_format}))

    assert form.sheet_path == ''
    assert any('UNVERIFIED_CHAR_NO_FORMAT' in issue and 'C44' in issue for issue in form.issues)


@pytest.mark.parametrize(('designator', 'use_ims', 'expected'), [
    ('Diameter', True, 'Ø8.090 ±0.005'),
    ('Length', True, '¡8.090 ±0.005'),
    ('Diameter', False, '¡8.090 ±0.005'),
])
def test_legacy_glyph_requires_diameter_designation_and_ims_font(tmp_path, designator, use_ims, expected):
    def set_font(sheet):
        if not use_ims:
            requirement = sheet.find(f'.//{_XML}c[@r="F44"]')
            requirement.set('s', '0')

    source = _scratch(tmp_path / 'fixture.xlsx', [
        (_FORM3, 'E44', 'inlineStr', designator),
        (_FORM3, 'F44', 'inlineStr', '¡8.090 ±0.005'),
    ], transforms={_FORM3: set_font})
    before = source.read_bytes()
    form = read_form3(source)

    target, = (target for target in form.targets if target.results_cell == 'G44')
    assert target.requirement == expected
    if expected.startswith('Ø'):
        assert 'IMS' in target.requirement_evidence
    assert source.read_bytes() == before
