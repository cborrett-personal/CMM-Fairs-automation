"""Distance source grammar and exact Decimal comparisons must not guess."""
from openpyxl import load_workbook
import pytest
from am_cmm.service import transfer, plan_transfer
from am_cmm.models import Measurement, ParsedReport
from am_cmm.workbook import Form3, Target
from tools.generate_distance_demo import make_distance_workbook, make_distance_pdf


@pytest.mark.parametrize('requirement, fields, expected', [
    (None, {'deviation': '+.0148'}, '6.4148'),
    ('.500 +.050/-.000', {'nominal': '.500', 'upper': '+.050', 'lower': '-.000',
                         'actual': '+.5148', 'deviation': '+.0148'}, '+.5148'),
    ('.500 +.050/-.000', {'nominal': '.500', 'upper': '+.050', 'lower': '-.000',
                         'actual': '.0000', 'deviation': '-.5000'}, '.0000'),
])
def test_parser_supported_distance_decimals_transfer_without_normalizing_printed_actual(tmp_path, requirement, fields, expected):
    def edit(_book, form):
        if requirement:
            form['F22'] = requirement
    source = make_distance_workbook(tmp_path / 'form.xlsx', mutate=edit)
    pdf = make_distance_pdf(tmp_path / 'report.pdf', record_overrides={3: fields})
    outcome = transfer(source, pdf, tmp_path / 'draft.xlsx')
    assert outcome.transferred == 2, outcome.messages
    book = load_workbook(outcome.output_path)
    assert book['AS9102 Form 3']['G22'].value == expected
    assert book['AS9102 Form 3']['G22'].data_type == 's'
    assert book['AS9102 Form 3']['J22'].value == 'CMM'
    book.close()


def test_distance_lower_tolerance_cannot_round_into_a_source_match(tmp_path):
    def edit(_book, form):
        form['F22'] = '6.400 +0.050/-0.10000000000000000000000000001'
    source = make_distance_workbook(tmp_path / 'form.xlsx', mutate=edit)
    pdf = make_distance_pdf(tmp_path / 'report.pdf', record_overrides={3: {'lower': '-0.100'}})
    outcome = transfer(source, pdf, tmp_path / 'draft.xlsx')
    assert outcome.transferred == 1
    book = load_workbook(outcome.output_path)
    assert book['AS9102 Form 3']['G22'].value is book['AS9102 Form 3']['J22'].value is None
    assert any('TOLERANCE_CONFLICT' in str(row) for row in book['CMM Review'].values)
    book.close()


def test_distance_limit_flag_does_not_round_when_nominal_is_large():
    nominal = '1234567890123456789012345678'
    form = Form3('Synthetic', 'xl/worksheets/sheet1.xml', (
        Target('45', 'Distance', nominal + ' ±0.001', 'G22', 'J22', None, False, '', False),
    ), {'drawing': 'SYN-EXACT-001'}, 'mm', (), (), 'a'*64)
    report = ParsedReport('synthetic.pdf', 'b'*64, {'drawing': 'SYN-EXACT-001'}, 'mm', (
        Measurement('45', '260', '4', 'Distance Y', nominal, '+0.001', '-0.001',
                    nominal + '.0001', '', 1, (13,14), 'synthetic exact decimal', deviation='+0.0001'),
    ))
    plan = plan_transfer(form, report)
    assert plan.metadata['transferred'] == '1'
    assert plan.metadata['oot'] == '0'
    assert plan.review_rows[0]['Reason'] == 'WITHIN_LIMITS'


def test_distance_flag_is_independent_of_the_callers_decimal_context(tmp_path):
    from decimal import localcontext
    def edit(_book, form):
        form['F22'] = '6.400 +0.0149/-0.000'
    source = make_distance_workbook(tmp_path / 'form.xlsx', mutate=edit)
    pdf = make_distance_pdf(tmp_path / 'report.pdf', record_overrides={3: {'upper': '+0.0149'}})
    with localcontext() as context:
        context.prec = 3
        outcome = transfer(source, pdf, tmp_path / 'draft.xlsx')
    book = load_workbook(outcome.output_path)
    headers = [c.value for c in book['CMM Review'][8]]
    row, = [dict(zip(headers, values, strict=True)) for values in book['CMM Review'].iter_rows(min_row=9, values_only=True)
            if str(values[1]) == '45']
    assert row['Reason'] == 'WITHIN_LIMITS'
    assert book['AS9102 Form 3']['G22'].value == '6.4148'
    book.close()
