import pytest
from openpyxl import Workbook

from am_cmm.workbook import read_form3


@pytest.fixture(params=[3, 2], ids=['candidate', 'v512'])
def form3_input(tmp_path, request):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Shifted Form 3'
    char = request.param
    columns = dict(char=char, type=char + 2, requirement=char + 3,
                   results=char + 4, tooling=char + 7, nonconformance=char + 10, comments=char + 11)
    for role, title in (
        ('char', '5. Char No.'), ('type', '7. Characteristic Designator'),
        ('requirement', '8. Requirement'), ('results', '9. Results'),
        ('tooling', '10. Designed / Qualified Tooling'), ('nonconformance', '11. Nonconformance Number'),
        ('comments', '12. Additional Comments'),
    ):
        sheet.cell(16, columns[role], title)
    for role in ('char', 'results', 'tooling'):
        start = columns[role]
        width = 1 if role == 'char' else 2
        sheet.merge_cells(start_row=16, start_column=start, end_row=16, end_column=start + width)

    def cell(row, role):
        return sheet.cell(row, columns[role])

    def merge(role, start_row, end_row, width=0):
        column = columns[role]
        sheet.merge_cells(start_row=start_row, start_column=column,
                          end_row=end_row, end_column=column + width)

    def save():
        path = tmp_path / 'form3.xlsx'
        workbook.save(path)
        return path

    return cell, merge, save


def test_reporting_groups_resolve_suffixes_and_keep_anchor_evidence(form3_input):
    cell, merge, save = form3_input
    for row, label in enumerate(['005a', ' b ', 'C', '5D', 'e', '005F'], 17):
        cell(row, 'char').value = label
    cell(17, 'type').value = 'Diameter'
    cell(17, 'requirement').value = 'Ø5.000'
    cell(17, 'tooling').value = ' '
    cell(18, 'results').value = 0
    cell(19, 'results').value = '=IF(1=1,"","x")'
    cell(22, 'type').value = 'Notes'
    cell(22, 'requirement').value = 'Drawing note'
    merge('type', 17, 19)
    merge('requirement', 17, 19)
    merge('tooling', 17, 19, width=2)
    path = save()

    form = read_form3(path, reporting_groups=True)
    assert form.reporting_groups and form.sheet_path and not form.issues
    assert [target.char_no for target in form.targets] == ['005A', '005B', '005C', '5D', '5E', '005F']
    assert [target.raw_char_no for target in form.targets] == ['005a', ' b ', 'C', '5D', 'e', '005F']
    _, b, c, _, _, note = form.targets
    assert not any(target.issue for target in form.targets)
    assert b.type_label == c.type_label == 'Diameter'
    assert b.requirement == c.requirement == 'Ø5.000'
    assert cell(17, 'char').coordinate in b.characteristic_evidence
    assert cell(17, 'type').coordinate in b.characteristic_evidence
    assert cell(17, 'requirement').coordinate in b.requirement_evidence
    assert b.tooling_cell == c.tooling_cell == cell(17, 'tooling').coordinate
    assert b.shared_tooling and c.shared_tooling and not note.shared_tooling
    assert b.tooling_present and b.existing_tooling == ' '
    assert b.results_present and c.results_present
    assert note.type_label == 'Notes'

    legacy = read_form3(path)
    assert not legacy.reporting_groups
    assert [target.char_no for target in legacy.targets] == ['005A', 'b', 'C', '5D', 'e', '005F']
    assert all('AMBIGUOUS_FORM3_ROW' in target.issue for target in legacy.targets[:3])


@pytest.mark.parametrize('boundary', [
    'missing_row', 'blank_label', 'unrelated_heading', 'unverified_display', 'overlapping_char_layout',
])
def test_suffix_cannot_cross_a_group_boundary(form3_input, boundary):
    cell, merge, save = form3_input
    cell(17, 'char').value = '3A'
    if boundary == 'blank_label':
        cell(18, 'type').value = 'Notes'
    elif boundary == 'unrelated_heading':
        cell(18, 'char').value = 'Inspection notes'
    elif boundary == 'unverified_display':
        cell(18, 'char').value = '7A'
        cell(18, 'char').number_format = '"ID "@'
    elif boundary == 'overlapping_char_layout':
        cell(18, 'char').value = '7A'
        merge('char', 18, 18, width=2)
    cell(19, 'char').value = 'B'

    form = read_form3(save(), reporting_groups=True)
    assert form.targets[-1].char_no == 'B'
    assert 'UNSUPPORTED_CHAR_NO' in form.targets[-1].issue
    if boundary == 'unverified_display':
        assert not form.sheet_path
        assert any(issue.startswith('UNVERIFIED_CHAR_NO_DISPLAY:') for issue in form.issues)
    if boundary == 'overlapping_char_layout':
        assert 'AMBIGUOUS_FORM3_ROW' in form.targets[1].issue


def test_suffix_expansion_still_detects_duplicate_keys(form3_input):
    cell, _, save = form3_input
    for row, label in enumerate(['007A', 'B', '007b'], 17):
        cell(row, 'char').value = label

    form = read_form3(save(), reporting_groups=True)
    assert not form.sheet_path
    assert 'DUPLICATE_CHAR_NO: 007B' in form.issues


def test_formula_keys_block_discovery_and_break_suffix_context(form3_input):
    cell, _, save = form3_input
    for row, label in enumerate(['9A', '=CONCAT("9", "A")', 'B'], 17):
        cell(row, 'char').value = label

    form = read_form3(save(), reporting_groups=True)
    assert not form.sheet_path
    assert any(issue.startswith('UNVERIFIED_CHAR_NO_FORMULA:') for issue in form.issues)
    assert form.targets[-1].char_no == 'B'


def test_shared_results_are_inventoried_but_blocked_for_each_owner(form3_input):
    cell, merge, save = form3_input
    for row, label in enumerate(['11A', 'B', '12'], 17):
        cell(row, 'char').value = label
    cell(17, 'nonconformance').value = 'NCR-1'
    cell(17, 'comments').value = 'First inspection'
    cell(18, 'nonconformance').value = 'NCR-2'
    cell(18, 'comments').value = 'Second inspection'
    merge('results', 17, 18, width=2)
    path = save()

    form = read_form3(path, reporting_groups=True)
    assert form.sheet_path and not form.issues
    first, second, unrelated = form.targets
    assert first.results_cell == second.results_cell == cell(17, 'results').coordinate
    assert first.shared_results and second.shared_results
    assert all('SHARED_RESULTS_DESTINATION' in target.issue for target in (first, second))
    assert not unrelated.shared_results and not unrelated.issue
    for row, target in ((17, first), (18, second)):
        assert [field.cell for field in target.inspection_cells] == [
            cell(row, 'nonconformance').coordinate, cell(row, 'comments').coordinate,
        ]
        assert all(field.present and not field.issue for field in target.inspection_cells)
    assert [field.value for field in second.inspection_cells] == ['NCR-2', 'Second inspection']

    legacy = read_form3(path)
    assert not legacy.sheet_path
    assert any(issue.startswith('SHARED_RESULTS_DESTINATION:') for issue in legacy.issues)


@pytest.mark.parametrize('owner_row', [17, 18], ids=['unowned_tail', 'unowned_anchor'])
def test_vertical_destinations_that_span_an_unowned_row_are_held(form3_input, owner_row):
    cell, merge, save = form3_input
    unowned_row = 18 if owner_row == 17 else 17
    cell(owner_row, 'char').value = '10'
    cell(owner_row, 'type').value = 'Distance'
    cell(unowned_row, 'comments').value = 'Setup heading'
    merge('results', 17, 18, width=2)
    merge('tooling', 17, 18, width=2)
    path = save()

    form = read_form3(path, reporting_groups=True)
    assert form.sheet_path and not form.issues
    target, = form.targets
    assert target.char_no == '10'
    assert target.results_cell == cell(17, 'results').coordinate
    assert target.tooling_cell == cell(17, 'tooling').coordinate
    assert 'UNOWNED_MERGED_DESTINATION: Result' in target.issue
    assert 'UNOWNED_MERGED_DESTINATION: Tooling' in target.issue

    legacy_target, = read_form3(path).targets
    assert not legacy_target.issue


def test_result_tooling_overlap_still_blocks_discovery(form3_input):
    cell, merge, save = form3_input
    cell(17, 'char').value = '1A'
    cell(18, 'char').value = 'B'
    merge('results', 17, 17, width=3)

    form = read_form3(save(), reporting_groups=True)
    assert not form.sheet_path
    assert any(issue.startswith('OVERLAPPING_RESULTS_TOOLING:') for issue in form.issues)


def test_shared_tooling_cannot_cross_into_accountability_fields(form3_input):
    cell, merge, save = form3_input
    cell(17, 'char').value = '1A'
    cell(18, 'char').value = 'B'
    merge('tooling', 17, 18, width=3)

    form = read_form3(save(), reporting_groups=True)
    assert all(target.shared_tooling for target in form.targets)
    assert all('Result or Tooling merge crosses another numbered field' in target.issue for target in form.targets)
    assert [target.char_no for target in form.targets] == ['1A', '1B']
