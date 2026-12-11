import os
from pathlib import Path
from xml.dom import minidom
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.workbook.properties import CalcProperties


HEADINGS = {
    'C': '5. Char No.', 'E': '7. Characteristic Designator',
    'F': '8. Requirement', 'G': '9. Results',
    'J': '10. Designed / Qualified Tooling',
}


def _input(path: Path, mutate=lambda _: None):
    workbook = Workbook()
    workbook.active.title = 'First sheet'
    sheet = workbook.create_sheet('Renamed form')
    meta = workbook.create_sheet("Job's data")
    meta['A2'] = '00123'
    meta['B2'] = '=A2'
    for row, (label, value) in enumerate((
        ('Drawing No.', "='Job''s data'!$B$2"), ('Part Number', 'PART-00123'),
        ('Drawing Revision Level', 'A'), ('Serial No.', 'SYN-001'), ('Units', 'mm'),
    ), start=3):
        sheet[f'A{row}'] = label
        sheet[f'B{row}'] = value
    for col, value in HEADINGS.items():
        sheet[f'{col}22'] = value
    for code, row, result in [('0012', 23, None), ('13A', 30, 0), ('14', 31, ' '), ('15', 32, '=IF(1=1,"","x")')]:
        sheet[f'C{row}'] = code
        sheet[f'E{row}'] = 'Diameter'
        sheet[f'F{row}'] = 'Ø10.000 +0.010/-0.000'
        sheet[f'G{row}'] = result
    sheet.merge_cells('G23:I23')
    sheet.merge_cells('J23:L23')
    sheet['G23'].fill = PatternFill('solid', fgColor='AA2244')
    sheet['J23'].number_format = '@'
    sheet.print_title_rows = '1:22'
    sheet.freeze_panes = 'A23'
    workbook.calculation = CalcProperties(calcMode='manual', fullCalcOnLoad=False)
    mutate(workbook)
    workbook.save(path)
    return path


def _patch(path, member, transform):
    with ZipFile(path) as old:
        contents = {entry: old.read(entry) for entry in old.namelist()}
    contents[member] = transform(contents.get(member, b''))
    with ZipFile(path, 'w') as new:
        for entry, payload in contents.items():
            new.writestr(entry, payload)


def test_finds_shifted_reordered_form_and_preserves_nonempty_result_kinds(tmp_path):
    from am_cmm.workbook import read_form3

    form = read_form3(_input(tmp_path / 'form.xlsx'))
    assert form.sheet_name == 'Renamed form'
    assert form.sheet_path == 'xl/worksheets/sheet2.xml'
    assert form.issues == ()
    assert form.identities == {'drawing': '00123', 'part': 'PART-00123', 'revision': 'A', 'serial': 'SYN-001'}
    assert form.units == 'mm'
    assert [target.char_no for target in form.targets] == ['0012', '13A', '14', '15']
    blank, zero, space, formula = form.targets
    assert (blank.results_cell, blank.tooling_cell, blank.results_present, blank.tooling_present) == ('G23', 'J23', False, False)
    assert zero.existing_result == 0 and zero.results_present
    assert space.existing_result == ' ' and space.results_present
    assert formula.existing_result == '=IF(1=1,"","x")' and formula.results_present


@pytest.mark.parametrize('defect', ['missing', 'duplicate', 'another_table', 'shared_results', 'overlap', 'duplicate_char'])
def test_suppresses_ambiguous_destinations(tmp_path, defect):
    from am_cmm.workbook import read_form3

    def mutate(workbook):
        form = workbook['Renamed form']
        if defect == 'missing':
            form['J22'] = 'Tooling'
        elif defect == 'duplicate':
            form['M22'] = '9. Results'
        elif defect == 'another_table':
            for col, title in HEADINGS.items():
                workbook.active[f'{col}5'] = title
        elif defect == 'shared_results':
            form.unmerge_cells('G23:I23')
            form['C24'] = '17'
            form.merge_cells('G23:G24')
        elif defect == 'overlap':
            form.unmerge_cells('G23:I23')
            form.unmerge_cells('J23:L23')
            form.merge_cells('G23:J23')
        elif defect == 'duplicate_char':
            form['C25'] = '0012'

    form = read_form3(_input(tmp_path / 'form.xlsx', mutate))
    assert form.sheet_path == ''
    assert form.issues


def test_validates_row_level_tooling_and_characteristic_labels(tmp_path):
    from am_cmm.workbook import read_form3

    def mutate(workbook):
        form = workbook['Renamed form']
        form.unmerge_cells('J23:L23')
        form['C24'] = 'BOGUS'
        form.merge_cells('J23:J24')

    form = read_form3(_input(tmp_path / 'form.xlsx', mutate))
    assert form.issues == ()
    first, unsupported, *rest = form.targets
    assert first.tooling_cell == unsupported.tooling_cell == 'J23'
    assert first.issue and unsupported.issue
    assert all(not target.issue for target in rest)


def test_unverified_identity_never_uses_a_formula_cache_or_display_number_format(tmp_path):
    from am_cmm.workbook import read_form3

    def mutate(workbook):
        form = workbook['Renamed form']
        form['B3'] = '=CONCAT("FORGED","-ID")'
        form['B4'] = 123
        form['B4'].number_format = '000000'

    source = _input(tmp_path / 'form.xlsx', mutate)
    _patch(source, 'xl/worksheets/sheet2.xml', lambda xml: xml.replace(
        b'<f>CONCAT("FORGED","-ID")</f><v></v>',
        b'<f>CONCAT("FORGED","-ID")</f><v>FORGED-ID</v>',
    ))
    form = read_form3(source)
    assert form.identities == {'revision': 'A', 'serial': 'SYN-001'}
    assert len(form.issues) == 2
    assert all('WORKBOOK_METADATA_UNVERIFIED' in issue for issue in form.issues)


def test_discovers_merged_heading_and_reads_horizontal_metadata_label(tmp_path):
    from am_cmm.workbook import read_form3

    def mutate(workbook):
        form = workbook['Renamed form']
        form['D3'] = form['B3'].value
        form['B3'] = None
        form.merge_cells('A3:C3')
        form.merge_cells('C22:D22')
        form.merge_cells('G22:I22')
        form.merge_cells('J22:L22')

    form = read_form3(_input(tmp_path / 'merged.xlsx', mutate))
    assert form.issues == ()
    assert form.identities['drawing'] == '00123'
    assert form.targets[0].results_cell == 'G23'


def _plan(source, writes, *, status='DRAFT', expected_hash=None):
    from am_cmm.workbook import DraftPlan, read_form3

    form = read_form3(source)
    return DraftPlan(
        sheet_path=form.sheet_path, sheet_name=form.sheet_name, writes=writes,
        review_rows=({'Status': 'WRITTEN', 'Char No.': '0012', 'Value written': '10.0042',
                      'Source value': '=2+2', 'Existing value': '  '},),
        metadata={'report': 'report.pdf', 'report_sha256': 'report-hash',
                  'workbook_sha256': expected_hash or form.sha256, 'rule': 'diameter-v1',
                  'identity': '00123', 'status': status, 'summary': '1 written'},
        messages=('First diagnostic',),
    )


def test_writes_only_approved_cells_and_appends_literal_review(tmp_path):
    from am_cmm.workbook import read_form3, write_draft

    def mutate(workbook):
        prior = workbook.create_sheet('CMM Review')
        prior['A1'] = 'Existing ledger'

    source = _input(tmp_path / 'form.xlsx', mutate)
    output = tmp_path / 'draft.xlsx'
    before = source.read_bytes()
    assert write_draft(source, _plan(source, {'G23': '10.0042', 'J23': 'CMM'}), output) == output
    assert source.read_bytes() == before
    with ZipFile(source) as original, ZipFile(output) as draft:
        changed = {member for member in original.namelist() if original.read(member) != draft.read(member)}
        assert changed == {'[Content_Types].xml', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', 'xl/worksheets/sheet2.xml'}
        source_form = minidom.parseString(original.read('xl/worksheets/sheet2.xml'))
        draft_form = minidom.parseString(draft.read('xl/worksheets/sheet2.xml'))
        for dom in (source_form, draft_form):
            for cell in dom.getElementsByTagName('c'):
                if cell.getAttribute('r') in {'G23', 'J23'}:
                    cell.parentNode.removeChild(cell)
        assert draft_form.documentElement.toxml() == source_form.documentElement.toxml()
    book = load_workbook(output)
    form = book['Renamed form']
    assert form['G23'].value == '10.0042' and form['G23'].data_type == 's'
    assert form['G23'].fill.fgColor.rgb == '00AA2244'
    assert form['J23'].value == 'CMM' and form['J23'].number_format == '@'
    assert book.calculation.fullCalcOnLoad and book.calculation.calcMode == 'auto'
    assert book['CMM Review']['A1'].value == 'Existing ledger'
    review = book['CMM Review 2']
    assert review['A1'].value == 'DRAFT — A&M review required'
    assert review['A8'].value == 'Status' and review['P8'].value == 'Existing value'
    assert review['K9'].value == '=2+2' and review['K9'].data_type == 's'
    assert review['P9'].value == '  '
    assert read_form3(output).sheet_path == 'xl/worksheets/sheet2.xml'


def test_review_only_draft_leaves_ambiguous_sheet_bytes_unchanged(tmp_path):
    from am_cmm.workbook import write_draft

    def mutate(workbook):
        workbook['Renamed form']['G22'] = 'Results'

    source = _input(tmp_path / 'form.xlsx', mutate)
    output = tmp_path / 'review.xlsx'
    write_draft(source, _plan(source, {}, status='BLOCKED'), output)
    with ZipFile(source) as original, ZipFile(output) as draft:
        assert original.read('xl/worksheets/sheet2.xml') == draft.read('xl/worksheets/sheet2.xml')
    assert load_workbook(output)['CMM Review']['A1'].value == 'DRAFT — A&M review required'


@pytest.mark.parametrize('writes', [{'E23': '10.0042'}, {'G30': '10.0042'}, {'J23': 'CMM'}])
def test_writer_refuses_writes_outside_blank_approved_pairs(tmp_path, writes):
    from am_cmm.workbook import write_draft

    source = _input(tmp_path / 'form.xlsx')
    output = tmp_path / 'draft.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, _plan(source, writes), output)
    assert not output.exists()


def test_writer_refuses_changed_source_and_blocked_writes(tmp_path):
    from am_cmm.workbook import write_draft

    source = _input(tmp_path / 'form.xlsx')
    output = tmp_path / 'draft.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, _plan(source, {'G23': '10.0042'}, expected_hash='other hash'), output)
    with pytest.raises(ValueError):
        write_draft(source, _plan(source, {'G23': '10.0042'}, status='BLOCKED'), output)
    assert not output.exists()


def test_writer_never_overwrites_or_aliases_source(tmp_path):
    from am_cmm.workbook import write_draft

    source = _input(tmp_path / 'form.xlsx')
    plan = _plan(source, {'G23': '10.0042'})
    before = source.read_bytes()
    output = tmp_path / 'existing.xlsx'
    output.write_bytes(b'keep')
    alias = tmp_path / 'source alias.xlsx'
    os.link(source, alias)
    for collision in (source, output, alias):
        with pytest.raises(ValueError):
            write_draft(source, plan, collision)
    assert output.read_bytes() == b'keep'
    assert source.read_bytes() == before


@pytest.mark.parametrize('member', ['_xmlsignatures/sig1.xml', 'xl/vbaProject.bin'])
def test_rejects_signed_and_macro_packages(tmp_path, member):
    from am_cmm.workbook import read_form3

    source = _input(tmp_path / 'form.xlsx')
    _patch(source, member, lambda _: b'unsupported')
    with pytest.raises(ValueError, match='unsupported|macro|signed'):
        read_form3(source)


def test_merge_into_numbered_nonconformance_field_holds_characteristic(tmp_path):
    from am_cmm.workbook import read_form3, write_draft

    def mutate(workbook):
        form = workbook['Renamed form']
        form['M22'] = '11. Nonconformance Number'
        form.unmerge_cells('J23:L23')
        form.merge_cells('J23:M23')

    source = _input(tmp_path / 'form.xlsx', mutate)
    form = read_form3(source)
    assert not form.issues and form.targets[0].issue
    with pytest.raises(ValueError):
        write_draft(source, _plan(source, {'G23': '10.0042', 'J23': 'CMM'}), tmp_path / 'draft.xlsx')


def test_publishes_to_an_explicit_new_output_directory(tmp_path):
    from am_cmm.workbook import write_draft

    source = _input(tmp_path / 'form.xlsx')
    output = tmp_path / 'new output' / 'inspection 00123' / 'draft.xlsx'
    assert write_draft(source, _plan(source, {'G23': '10.0042', 'J23': 'CMM'}), output) == output
    assert load_workbook(output)['Renamed form']['G23'].value == '10.0042'
