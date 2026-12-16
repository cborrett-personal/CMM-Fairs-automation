"""Synthetic boundary tests for reported group PASS inspection destinations."""
from copy import copy
from dataclasses import replace
import json
from xml.dom import minidom
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pytest

from am_cmm.workbook import DraftPlan, read_form3, write_draft
from tools.generate_fixtures import make_workbook


def _source(tmp_path, *, layout='candidate', mutate=None):
    def edit(book, sheet):
        start = 3 if layout == 'candidate' else 2
        for row in range(17, 22):
            sheet.cell(row, start).value = None
        for row, key in ((17, '42A'), (18, '42B')):
            sheet.cell(row, start, key)
        sheet.cell(16, start + 13, '12. Additional / Comments')
        if mutate:
            mutate(book, sheet)
    return make_workbook(tmp_path / 'job.xlsx', layout, mutate=edit)


def _plan(source):
    form = read_form3(source)
    prefix = "'" + form.sheet_name.replace("'", "''") + "'!"
    common = {'Report': 'synthetic.pdf', 'Report SHA256': 'b' * 64,
              'PDF page': 2, 'Source kind': 'Balloon text', 'Source column': 'Balloon text',
              'Balloon label': '#BUB_42', 'CMM line': ''}
    raw = [common | {'Status': 'ANNOTATION', 'Source annotation': 1,
                     'Source value': '#BUB_42', 'Visual lines': '11–11'},
           common | {'Status': 'ANNOTATION', 'Source annotation': 2,
                     'Source value': 'PASS', 'Visual lines': '12–12'}]
    writes, highlights, traces = {}, [], []
    source_book = load_workbook(source)
    for target in form.targets:
        if target.results_present:
            continue
        writes[target.results_cell] = 'PASS'
        highlights.append(target.results_cell)
        # Explicit coordinates keep this builder independent of adapter implementation.
        row = int(''.join(filter(str.isdecimal, target.results_cell)))
        tooling_col = ''.join(filter(str.isalpha, target.tooling_cell))
        nc_col, comments_col = ('M', 'P') if form.sheet_name == 'AS9102 Form 3' else ('L', 'O')
        for cell in (tooling_col + str(row), nc_col + str(row), comments_col + str(row)):
            value = source_book[form.sheet_name][cell].value
            if value is None:
                writes[cell] = 'N/A'
            if value is None or value == 'N/A':
                highlights.append(cell)
        traces.append(raw[1] | {'Status': 'TRANSFERRED_REVIEW_REQUIRED', 'Char No.': target.char_no,
                               'Destination': prefix + target.results_cell,
                               'Tooling destination': prefix + target.tooling_cell,
                               'Value written': 'PASS', 'Group verdict': 'PASS',
                               'Group targets': '42A,42B', 'Reason': 'ENGINEER_REVIEW_REQUIRED'})
    source_book.close()
    return DraftPlan(form.sheet_path, form.sheet_name, writes, tuple(raw + traces),
                     {'workbook_sha256': form.sha256, 'report_sha256': 'b' * 64,
                      'report': 'synthetic.pdf', 'status': 'DRAFT',
                      'group_pass_assignments': json.dumps([{'parent': '42', 'source_index': 2,
                          'targets': ['42A', '42B'], 'policy': 'reported-group-pass'}])}, (),
                     highlights=tuple(highlights))


@pytest.mark.parametrize('layout,expected', [('candidate', ('J17', 'M17', 'P17')), ('v512', ('I17', 'L17', 'O17'))])
def test_optional_fields_are_discovered_only_in_validated_header(tmp_path, layout, expected):
    from am_cmm.workbook import inspection_fields
    source = _source(tmp_path, layout=layout)
    target = read_form3(source).targets[0]
    assert tuple(field.role for field in inspection_fields(target)) == ('tooling', 'nonconformance', 'comments')
    assert tuple(field.cell for field in inspection_fields(target)) == expected
    assert all(not field.issue and not field.present for field in inspection_fields(target))


@pytest.mark.parametrize('defect', ['missing', 'duplicate', 'formula', 'outside', 'cross-field', 'vertical'])
def test_optional_ambiguity_withholds_auxiliary_only(tmp_path, defect):
    from am_cmm.workbook import inspection_fields
    def edit(_, sheet):
        if defect == 'missing': sheet['P16'] = None
        elif defect == 'duplicate': sheet['S16'] = '12. Comments'
        elif defect == 'formula': sheet['P16'].number_format = '"fake"'
        elif defect == 'outside': sheet['P16'] = None; sheet['P15'] = '12. Comments'
        elif defect == 'cross-field': sheet.merge_cells('M17:P17')
        elif defect == 'vertical': sheet.merge_cells('P17:P18')
    source = _source(tmp_path, mutate=edit)
    form = read_form3(source)
    assert not form.issues and form.sheet_path
    comments = inspection_fields(form.targets[0])[-1]
    assert comments.issue
    assert not form.targets[0].issue


def test_group_writer_preserves_styles_and_fills_verified_merged_inspection_cells(tmp_path):
    def edit(_, sheet):
        sheet['G17'].font = Font(name='Courier New', bold=True, italic=True, color='FF123456')
        sheet['G17'].alignment = Alignment(horizontal='right', wrap_text=True)
        sheet['G17'].border = Border(left=Side(style='thin', color='FF102030'))
        sheet['M17'] = 'N/A'
        sheet['J18'] = 0
        sheet['M18'] = '=1+2'
        sheet['P18'] = 'Established comment'
        sheet.merge_cells('P17:R17')
    source = _source(tmp_path, mutate=edit)
    plan = _plan(source)
    output = write_draft(source, plan, tmp_path / 'draft.xlsx')
    original, draft = load_workbook(source), load_workbook(output)
    old, new = original[plan.sheet_name], draft[plan.sheet_name]
    assert new['G17'].value == new['G18'].value == 'PASS'
    assert new['J17'].value == new['P17'].value == 'N/A'
    assert new['J18'].value == 0 and new['M18'].value == '=1+2' and new['P18'].value == 'Established comment'
    for address in ('G17', 'J17', 'M17', 'P17', 'G18'):
        assert new[address].fill.fgColor.rgb == 'FFFFF2CC'
        for name in ('font', 'alignment', 'protection', 'number_format'):
            assert copy(getattr(new[address], name)) == copy(getattr(old[address], name))
    assert copy(new['J18'].fill) == copy(old['J18'].fill)
    assert new['G17'].border.left == old['G17'].border.left
    with ZipFile(source) as before, ZipFile(output) as after:
        a, b = [minidom.parseString(archive.read('xl/styles.xml')) for archive in (before, after)]
        for section in ('fonts', 'borders', 'numFmts', 'cellStyleXfs'):
            assert a.getElementsByTagName(section)[0].toxml() == b.getElementsByTagName(section)[0].toxml()
        for section, child in (('fills', 'fill'), ('cellXfs', 'xf')):
            old_nodes = a.getElementsByTagName(section)[0].getElementsByTagName(child)
            new_nodes = b.getElementsByTagName(section)[0].getElementsByTagName(child)
            assert len(new_nodes) > len(old_nodes)
            assert [n.toxml() for n in old_nodes] == [n.toxml() for n in new_nodes[:len(old_nodes)]]
        def without_fill(xf):
            clone = xf.cloneNode(deep=True)
            for attribute in ('fillId', 'applyFill'):
                if clone.hasAttribute(attribute):
                    clone.removeAttribute(attribute)
            return clone.toxml()
        original_xfs = a.getElementsByTagName('cellXfs')[0].getElementsByTagName('xf')
        output_xfs = b.getElementsByTagName('cellXfs')[0].getElementsByTagName('xf')
        assert all(without_fill(xf) in {without_fill(old) for old in original_xfs}
                   for xf in output_xfs[len(original_xfs):])
        xml = minidom.parseString(after.read('xl/worksheets/sheet2.xml'))
        cells = {c.getAttribute('r'): c for c in xml.getElementsByTagNameNS('*', 'c')}
        xfs = b.getElementsByTagName('cellXfs')[0].getElementsByTagName('xf')
        fills = b.getElementsByTagName('fills')[0].getElementsByTagName('fill')
        for address in ('G17', 'H17', 'I17', 'J17', 'K17', 'L17', 'P17', 'Q17', 'R17'):
            fill = fills[int(xfs[int(cells[address].getAttribute('s'))].getAttribute('fillId'))]
            assert fill.getElementsByTagName('fgColor')[0].getAttribute('rgb') == 'FFFFF2CC'
    original.close(); draft.close()


@pytest.mark.parametrize('corruption', ['missing-metadata', 'partial', 'duplicate', 'source-reused', 'wrong-policy',
    'missing-trace', 'duplicate-trace', 'wrong-source', 'wrong-hash', 'missing-label', 'extra-payload',
    'machine', 'fake-auxiliary', 'fake-highlight', 'existing-highlight', 'partial-writes',
    'wrong-page', 'reversed-label'])
def test_group_writer_rejects_incomplete_corrupt_or_overbroad_proof(tmp_path, corruption):
    source = _source(tmp_path)
    plan = _plan(source)
    metadata, rows, writes = dict(plan.metadata), [dict(row) for row in plan.review_rows], dict(plan.writes)
    groups = json.loads(metadata['group_pass_assignments'])
    highlights = plan.highlights
    if corruption == 'missing-metadata': metadata.pop('group_pass_assignments')
    elif corruption == 'partial': groups[0]['targets'] = ['42A']
    elif corruption == 'duplicate': groups.append(dict(groups[0]))
    elif corruption == 'source-reused': groups.append(groups[0] | {'parent': '13', 'targets': ['13']})
    elif corruption == 'wrong-policy': groups[0]['policy'] = 'explicit'
    elif corruption == 'missing-trace': rows.pop()
    elif corruption == 'duplicate-trace': rows.append(dict(rows[-1]))
    elif corruption == 'wrong-source': rows[-1]['Source annotation'] = 1
    elif corruption == 'wrong-hash': rows[1]['Report SHA256'] = 'c' * 64
    elif corruption == 'missing-label': rows.pop(0)
    elif corruption == 'extra-payload': rows.append(rows[1] | {'Source annotation': 3})
    elif corruption == 'machine': rows.append({'Source kind': 'Machine record', 'CMM Dim No.': '42'})
    elif corruption == 'fake-auxiliary': writes['E17'] = 'N/A'
    elif corruption == 'fake-highlight': highlights += ('F17',)
    elif corruption == 'existing-highlight': highlights += ('G19',)
    elif corruption == 'wrong-page': rows[0]['PDF page'] = 1
    elif corruption == 'reversed-label': rows[0]['Visual lines'] = '13–13'
    elif corruption == 'partial-writes': writes.pop('G18'); highlights = tuple(c for c in highlights if c != 'G18')
    if corruption != 'missing-metadata': metadata['group_pass_assignments'] = json.dumps(groups)
    plan = replace(plan, metadata=metadata, review_rows=tuple(rows), writes=writes, highlights=highlights)
    output = tmp_path / 'rejected.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, plan, output)
    assert not output.exists()


def test_existing_group_result_never_gets_placeholders_or_highlight(tmp_path):
    source = _source(tmp_path, mutate=lambda _, sheet: setattr(sheet['G18'], 'value', 0))
    plan = _plan(source)
    output = write_draft(source, plan, tmp_path / 'draft.xlsx')
    book = load_workbook(output)
    sheet = book[plan.sheet_name]
    assert sheet['G18'].value == 0 and sheet['J18'].value is None and sheet['M18'].value is None
    assert sheet['G18'].fill.fgColor.rgb != 'FFFFF2CC'
    book.close()


def test_no_highlights_keeps_styles_part_identical(tmp_path):
    source = _source(tmp_path)
    form = read_form3(source)
    plan = DraftPlan(form.sheet_path, form.sheet_name, {}, (), {'workbook_sha256': form.sha256}, ())
    output = write_draft(source, plan, tmp_path / 'draft.xlsx')
    with ZipFile(source) as before, ZipFile(output) as after:
        assert before.read('xl/styles.xml') == after.read('xl/styles.xml')


def test_ambiguous_optional_header_allows_only_verified_inspection_fields(tmp_path):
    from am_cmm.workbook import inspection_fields
    source = _source(tmp_path, mutate=lambda _, sheet: setattr(sheet['S16'], 'value', '12. Comments'))
    plan = _plan(source)
    unverified = {field.cell for target in read_form3(source).targets for field in inspection_fields(target)
                  if field.issue and field.cell}
    plan = replace(plan, writes={cell: value for cell, value in plan.writes.items() if cell not in unverified},
                   highlights=tuple(cell for cell in plan.highlights if cell not in unverified))
    # Ambiguous headings have no cell, so remove their proposed coordinates explicitly.
    plan = replace(plan, writes={cell: value for cell, value in plan.writes.items() if cell not in {'P17', 'P18'}},
                   highlights=tuple(cell for cell in plan.highlights if cell not in {'P17', 'P18'}))
    output = write_draft(source, plan, tmp_path / 'draft.xlsx')
    book = load_workbook(output)
    sheet = book[plan.sheet_name]
    assert sheet['G17'].value == 'PASS' and sheet['J17'].value == sheet['M17'].value == 'N/A'
    assert sheet['P17'].value is None and sheet['P17'].fill.fgColor.rgb != 'FFFFF2CC'
    book.close()


@pytest.mark.parametrize('defect', ['missing-fills', 'invalid-fill', 'conditional-fill'])
def test_unsupported_highlight_styles_fail_before_publication(tmp_path, defect):
    def edit(_, sheet):
        if defect == 'conditional-fill':
            from openpyxl.formatting.rule import FormulaRule
            sheet.conditional_formatting.add('G17', FormulaRule(formula=['TRUE'], fill=PatternFill('solid', fgColor='FFFF0000')))
    source = _source(tmp_path, mutate=edit)
    plan = _plan(source)
    if defect != 'conditional-fill':
        with ZipFile(source) as archive:
            parts = {entry.filename: archive.read(entry) for entry in archive.infolist()}
        root = minidom.parseString(parts['xl/styles.xml'])
        if defect == 'missing-fills':
            fills = root.getElementsByTagName('fills')[0]
            fills.parentNode.removeChild(fills)
        else:
            for xf in root.getElementsByTagName('cellXfs')[0].getElementsByTagName('xf'):
                xf.setAttribute('fillId', '9999')
        parts['xl/styles.xml'] = root.toxml(encoding='UTF-8')
        with ZipFile(source, 'w') as archive:
            for name, payload in parts.items():
                archive.writestr(name, payload)
    plan = replace(plan, metadata=plan.metadata | {'workbook_sha256': read_form3(source).sha256})
    output = tmp_path / 'rejected.xlsx'
    with pytest.raises(ValueError, match='highlight'):
        write_draft(source, plan, output)
    assert not output.exists()


def test_group_metadata_cannot_bypass_competing_instance_assignment(tmp_path):
    source = _source(tmp_path)
    plan = _plan(source)
    metadata = dict(plan.metadata)
    metadata['instance_mapping_assignments'] = json.dumps([{'target': '42A', 'source_index': 2,
        'source_kind': 'balloon-text', 'parent': '42', 'policy': 'explicit', 'reference': 'invented test'}])
    output = tmp_path / 'rejected.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, replace(plan, metadata=metadata), output)
    assert not output.exists()


@pytest.mark.parametrize('defect', ['comments-in-accountability', 'nc-in-accountability', 'reversed-optional'])
def test_optional_headings_must_follow_verified_inspection_field_order(tmp_path, defect):
    from am_cmm.workbook import inspection_fields
    def edit(_, sheet):
        if defect == 'comments-in-accountability':
            sheet['D16'], sheet['P16'] = sheet['P16'].value, None
        elif defect == 'nc-in-accountability':
            sheet['D16'], sheet['M16'] = sheet['M16'].value, None
        else:
            sheet['M16'], sheet['P16'] = sheet['P16'].value, sheet['M16'].value
    source = _source(tmp_path, mutate=edit)
    form = read_form3(source)
    assert not form.issues and form.sheet_path
    fields = {field.role: field for field in inspection_fields(form.targets[0])}
    if defect == 'comments-in-accountability':
        assert fields['comments'].issue
    elif defect == 'nc-in-accountability':
        assert fields['nonconformance'].issue
    else:
        assert fields['nonconformance'].issue and fields['comments'].issue


@pytest.mark.parametrize('layout,field6,comments,sheet_name', [
    ('candidate', 'D', 'N', 'AS9102 Form 3'), ('v512', 'C', 'M', 'Sheet1')])
def test_normal_transfer_preserves_accountability_when_comments_heading_is_misplaced(tmp_path, layout, field6, comments, sheet_name):
    from am_cmm.service import transfer
    from tools.generate_group_pass_demo import make_group_pass_report, make_group_pass_workbook
    def edit(_, sheet):
        sheet.unmerge_cells(f'{comments}16:{"Q" if layout == "candidate" else "P"}16')
        sheet[f'{field6}16'], sheet[f'{comments}16'] = sheet[f'{comments}16'].value, None
    source = make_group_pass_workbook(tmp_path / 'job.xlsx', layout, mutate=edit)
    pdf = make_group_pass_report(tmp_path / 'source.pdf')
    outcome = transfer(source, pdf, tmp_path / 'draft.xlsx')
    before, after = load_workbook(source), load_workbook(outcome.output_path)
    assert outcome.transferred == 6
    for row in range(22, 27):
        assert after[sheet_name][f'{field6}{row}'].value == before[sheet_name][f'{field6}{row}'].value
        assert after[sheet_name][f'{field6}{row}']._style == before[sheet_name][f'{field6}{row}']._style
    before.close(); after.close()


@pytest.mark.parametrize('missing', ['all', 'G17', 'J17', 'M17'])
def test_every_new_pass_and_associated_new_or_literal_na_requires_highlight(tmp_path, missing):
    source = _source(tmp_path, mutate=lambda _, sheet: setattr(sheet['M17'], 'value', 'N/A'))
    plan = _plan(source)
    highlights = () if missing == 'all' else tuple(cell for cell in plan.highlights if cell != missing)
    output = tmp_path / 'rejected.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, replace(plan, highlights=highlights), output)
    assert not output.exists()


@pytest.mark.parametrize('missing', ['J17', 'M17', 'P17'])
def test_verified_blank_inspection_placeholder_cannot_be_deleted_with_its_highlight(tmp_path, missing):
    source = _source(tmp_path)
    plan = _plan(source)
    writes = {cell: value for cell, value in plan.writes.items() if cell != missing}
    highlights = tuple(cell for cell in plan.highlights if cell != missing)
    output = tmp_path / 'rejected.xlsx'
    with pytest.raises(ValueError):
        write_draft(source, replace(plan, writes=writes, highlights=highlights), output)
    assert not output.exists()
