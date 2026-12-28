"""Saved-cell acceptance for the controller used by the two-picker desktop."""
from contextlib import closing
from hashlib import sha256
from openpyxl import load_workbook
import pytest
from am_cmm import desktop
from am_cmm.packet_models import SourceRef, TargetBinding, TransferOptions
from am_cmm.parser import parse_cmm
from am_cmm.workbook import read_form3
from tools.generate_fixtures import FORMULA, make_pdf, make_workbook

def unprinted_units_report(path, *, partial_units=False):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    from tools.generate_fixtures import _PDF_FIELDS, _PDF_RECORDS, _PDF_XS
    canvas = Canvas(str(path), pagesize=A4, invariant=True)
    pages = (_PDF_RECORDS[:3], _PDF_RECORDS[3:]) if partial_units else (_PDF_RECORDS,)
    for number, records in enumerate(pages, 1):
        canvas.setFont('Helvetica', 9)
        for top, text in [(35, 'GEOPAK'), (55, 'Measurement Report'), (75, 'Drawing No.: AM-SYN-001  Issue No.: A  Serial No.: SYN-001'), (95, f'Page {number} of {len(pages)}')]:
            canvas.drawString(30, A4[1] - top, text)
        if partial_units and number==1:
            canvas.drawString(300,A4[1]-95,'Units: mm')
        for top, values in [(114, ('Dim', 'Line', 'Element name', 'Nominal', 'Upper tol.', 'Actual', 'Deviation')), (126, ('No.', 'El.no.', 'Characteristic', '', 'Lower tol.', '', 'Error'))]:
            for x, text in zip(_PDF_XS, values):
                canvas.drawString(x, A4[1] - top, text)
        for index, values in enumerate(records):
            record = dict(zip(_PDF_FIELDS, values))
            top = 154 + 30 * index
            for x, name in zip(_PDF_XS, _PDF_FIELDS[:7]):
                canvas.drawString(x, A4[1] - top, record[name])
            for x, name in zip((65, 100, 350, 490), _PDF_FIELDS[7:]):
                canvas.drawString(x, A4[1] - top - 12, record[name])
        canvas.showPage()
    canvas.save()
    return path

def saved(path, *cells, layout='candidate'):
    with closing(load_workbook(path, data_only=False)) as book:
        return tuple((book['AS9102 Form 3' if layout == 'candidate' else 'Sheet1'][c].value for c in cells))

def answerer(answers, seen):

    def answer(question):
        seen.append(question)
        value = answers[question.key]
        return next((key for key, _ in question.choices if key != 'none')) if value == 'use' else value
    return answer

@pytest.mark.parametrize('layout,res,tool', [('candidate', 'G17', 'J17'), ('v512', 'F17', 'I17')])
def test_missing_pairing_and_units_are_answered_in_app_then_written(tmp_path, layout, res, tool):

    def missing(_, sheet):
        sheet['B3'] = None
        sheet['B6'] = None
    form = make_workbook(tmp_path / 'job.xlsx', layout, mutate=missing)
    report = unprinted_units_report(tmp_path / 'report.pdf')
    before = {p: sha256(p.read_bytes()).hexdigest() for p in (form, report)}
    seen = []
    outcome = desktop.transfer_guided(form, (report,), answerer({'pairing': 'confirm', 'units': 'mm'}, seen), store_dir=tmp_path / 'rules')
    assert not outcome.blocked and outcome.test_only
    assert {q.key for q in seen} == {'pairing', 'units'}
    assert saved(outcome.output_path, res, tool, layout=layout) == ('10.0042', 'CMM')
    assert saved(outcome.output_path, 'G20' if layout == 'candidate' else 'F20', 'G21' if layout == 'candidate' else 'F21', layout=layout) == ('0.0500', '1.0000')
    assert before == {p: sha256(p.read_bytes()).hexdigest() for p in before}
    with closing(load_workbook(outcome.output_path)) as book:
        review = ' '.join((str(c.value) for row in book['CMM Review'] for c in row if c.value is not None))
        assert 'In-app' in review and 'pairing=confirm' in review and ('units=mm' in review)

def test_clean_inputs_need_no_questions_or_settings_file(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    seen = []
    outcome = desktop.transfer_guided(form, (report,), answerer({}, seen), store_dir=tmp_path / 'rules')
    assert not seen and (not outcome.blocked)
    assert saved(outcome.output_path, 'G17', 'J17') == ('10.0042', 'CMM')

@pytest.mark.parametrize('cancel_at', ['pairing', 'units'])
def test_cancelled_confirmation_publishes_nothing(tmp_path, cancel_at):

    def missing(_, sheet):
        sheet['B3'] = None
        sheet['B6'] = None
    form = make_workbook(tmp_path / 'job.xlsx', mutate=missing)
    report = make_pdf(tmp_path / 'report.pdf')
    seen = []
    answers = {'pairing': 'confirm', 'units': 'mm'}
    answers[cancel_at] = None
    result = desktop.transfer_guided(form, (report,), answerer(answers, seen), store_dir=tmp_path / 'rules')
    assert result is None
    assert list(tmp_path.glob('*draft*')) == []

def test_declining_missing_fact_requires_explicit_review_only_save(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx', mutate=lambda _, s: setattr(s['B3'], 'value', None))
    report = make_pdf(tmp_path / 'report.pdf')
    seen = []
    result = desktop.transfer_guided(form, (report,), answerer({'pairing': 'hold', 'blocked': 'review'}, seen), store_dir=tmp_path / 'rules')
    assert result.blocked and result.transferred == 0
    assert saved(result.output_path, 'G17', 'J17') == (None, None)

def test_printed_conflict_cannot_be_confirmed_away(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf', header_overrides={'units': 'inch'})
    seen = []
    result = desktop.transfer_guided(form, (report,), answerer({'blocked': 'review'}, seen), store_dir=tmp_path / 'rules')
    assert result.blocked and result.transferred == 0
    assert [q.key for q in seen] == ['blocked']
    assert saved(result.output_path, 'G17', 'J17') == (None, None)

def test_changed_file_during_confirmation_requires_a_fresh_run(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx', mutate=lambda _, s: setattr(s['B3'], 'value', None))
    report = make_pdf(tmp_path / 'report.pdf')

    def change(question):
        make_pdf(report, record_overrides={0: {'actual': '10.0090'}})
        return 'confirm'
    with pytest.raises(ValueError, match='changed'):
        desktop.transfer_guided(form, (report,), change, store_dir=tmp_path / 'rules')
    assert list(tmp_path.glob('*draft*')) == []

def install_example_rule(tmp_path, form, report, label='Checked TEST ONLY slots'):
    from am_cmm.guided import register_local_rule
    r = parse_cmm(report)
    f = read_form3(form, reporting_groups=True)
    refs = tuple(((i, x) for i, x in enumerate(r.records, 1) if x.dim_no == '13'))
    options = TransferOptions(test_only=True, reference='Synthetic physical map reviewed for this report only', workbook_sha256=f.sha256, report_sha256s=(r.sha256,), bindings=(TargetBinding('13A', (SourceRef(r.sha256, 'machine', refs[1][0], 'Actual'),)), TargetBinding('13B', (SourceRef(r.sha256, 'machine', refs[0][0], 'Actual'),))))
    return register_local_rule(form, (report,), options, label=label, store_dir=tmp_path / 'rules')

def slot_form(path, layout='candidate', **kwargs):
    col = 3 if layout == 'candidate' else 2

    def edit(_, sheet):
        sheet.cell(18, col).value = '13A'
        sheet.cell(22, col).value = '13B'
        sheet.cell(22, col + 2).value = 'Diameter'
        sheet.cell(22, col + 3).value = 'Ø5.000 ±0.010'
    return make_workbook(path, layout, mutate=edit, **kwargs)

def test_saved_rules_are_discovered_on_a_copy_and_apply_only_after_confirmation(tmp_path):
    source = slot_form(tmp_path / 'source.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    install_example_rule(tmp_path, source, report)
    with closing(load_workbook(source)) as book:
        book['AS9102 Form 3']['N25'] = 'Local inspection comment'
        copy = tmp_path / 'renamed.xlsx'
        book.save(copy)
    seen = []
    outcome = desktop.transfer_guided(copy, (report,), answerer({'saved_rules': 'use'}, seen), store_dir=tmp_path / 'rules')
    assert saved(outcome.output_path, 'G18', 'G22', 'J18', 'J22') == ('5.0060', '5.0040', 'CMM', 'CMM')
    assert outcome.test_only and (not outcome.blocked)
    assert [q.key for q in seen] == ['saved_rules']
    assert saved(outcome.output_path, 'N25') == ('Local inspection comment',)

@pytest.mark.parametrize('changed', ['requirement', 'report', 'parent', 'suffix'])
def test_changed_semantic_evidence_cannot_reuse_saved_assignments(tmp_path, changed):
    form = slot_form(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    install_example_rule(tmp_path, form, report)
    if changed == 'report':
        make_pdf(report, record_overrides={1: {'actual': '5.0070'}})
    else:
        with closing(load_workbook(form)) as book:
            sheet=book['AS9102 Form 3']
            if changed=='parent':sheet['C18']='23A';sheet['C22']='23B'
            elif changed=='suffix':sheet['C22']='13C'
            else:sheet['F18'] = 'Ø6.000 ±0.010'
            book.save(form)
    seen = []
    outcome = desktop.transfer_guided(form, (report,), answerer({'instances': 'hold'}, seen), store_dir=tmp_path / 'rules')
    assert 'saved_rules' not in [q.key for q in seen]
    assert saved(outcome.output_path, 'G18', 'G22', 'J18', 'J22') == (None, None, None, None)

def test_multiple_articles_are_selected_in_the_app(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx', mutate=lambda _, s: setattr(s['B5'], 'value', None))
    a = make_pdf(tmp_path / 'a.pdf', header_overrides={'serial': 'Serial No.: 701'})
    b = make_pdf(tmp_path / 'b.pdf', header_overrides={'serial': 'Serial No.: 702'}, record_overrides={0: {'actual': '10.0071'}})
    seen = []
    outcome = desktop.transfer_guided(form, (a, b), answerer({'article': '702'}, seen), store_dir=tmp_path / 'rules')
    assert [q.key for q in seen] == ['article']
    assert saved(outcome.output_path, 'G17', 'J17') == ('10.0071', 'CMM')

def test_ambiguous_saved_rules_require_a_choice_and_declining_keeps_assignments_blank(tmp_path):
    form = slot_form(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    install_example_rule(tmp_path, form, report, 'Physical convention one')
    install_example_rule(tmp_path, form, report, 'Physical convention two')
    seen = []
    result = desktop.transfer_guided(form, (report,), answerer({'saved_rules': 'none', 'instances': 'hold'}, seen), store_dir=tmp_path / 'rules')
    assert len(next((q for q in seen if q.key == 'saved_rules')).choices) == 3
    assert saved(result.output_path, 'G18', 'G22') == (None, None)

def test_remembered_mapping_replaces_existing_zero_and_formula_from_cmm(tmp_path):
    form = slot_form(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    install_example_rule(tmp_path, form, report)
    with closing(load_workbook(form)) as book:
        sheet = book['AS9102 Form 3']
        sheet['G18'] = 0
        sheet['G22'] = FORMULA
        book.save(form)
    result = desktop.transfer_guided(form, (report,), answerer({'saved_rules': 'use'}, []), store_dir=tmp_path / 'rules')
    assert saved(result.output_path, 'G18', 'G22', 'J18', 'J22') == ('5.0060', '5.0040', 'CMM', 'CMM')

def test_positive_scalar_and_slot_rules_are_confirmed_in_app(tmp_path):
    form = slot_form(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf', record_overrides={0: {'actual': '-10.0042', 'nominal': '-10.000', 'upper': '+0.000', 'lower': '-0.010'}})
    seen = []
    result = desktop.transfer_guided(form, (report,), answerer({'instances': 'slots', 'sign': 'magnitude'}, seen), store_dir=tmp_path / 'rules')
    assert {q.key for q in seen} == {'instances', 'sign'}
    assert result.test_only
    assert saved(result.output_path, 'G17', 'G18', 'G22') == ('10.0042', '5.0040', '5.0060')

def test_invalid_local_record_does_not_authorize_or_stop_unrelated_clean_transfer(tmp_path):
    store = tmp_path / 'rules'
    store.mkdir()
    (store / 'bad.json').write_text('{')
    form = make_workbook(tmp_path / 'job.xlsx')
    report = make_pdf(tmp_path / 'report.pdf')
    result = desktop.transfer_guided(form, (report,), answerer({}, []), store_dir=store)
    assert not result.blocked and saved(result.output_path, 'G17') == ('10.0042',)
    assert any(('could not be validated' in message for message in result.messages))

def test_unlabelled_reports_can_be_explicitly_confirmed_as_one_article_in_app(tmp_path):
    form = make_workbook(tmp_path / 'job.xlsx', mutate=lambda _, s: setattr(s['B5'], 'value', None))
    a = make_pdf(tmp_path / 'a.pdf', header_overrides={'serial': ''})
    b = make_pdf(tmp_path / 'b.pdf', header_overrides={'serial': ''}, record_overrides={0: {'actual': '10.0071'}})
    seen = []
    result = desktop.transfer_guided(form, (a, b), answerer({'unlabelled_articles': 'same'}, seen), store_dir=tmp_path / 'rules')
    assert not result.blocked and result.test_only
    assert [q.key for q in seen] == ['unlabelled_articles']
    assert saved(result.output_path, 'G17') == ('10.0042\n10.0071',)


@pytest.mark.parametrize('column,expected', [('Deviation','0.0017'),('hold',None)])
def test_ambiguous_control_column_can_be_chosen_or_held_inside_app(tmp_path,column,expected):
    from test_reporting_conventions import _component_inputs
    form,report=_component_inputs(tmp_path,'Position')
    seen=[]
    result=desktop.transfer_guided(form,(report,),answerer({'controls':'review','control:12':column},seen),store_dir=tmp_path/'rules')
    assert [q.key for q in seen]==['controls','control:12']
    assert saved(result.output_path,'G17','J17')==(expected,'CMM' if expected else None)
    if expected:assert result.test_only


def test_missing_units_on_one_page_are_confirmed_even_when_another_page_prints_mm(tmp_path):
    form=make_workbook(tmp_path/'job.xlsx')
    report=unprinted_units_report(tmp_path/'report.pdf',partial_units=True)
    assert parse_cmm(report).units=='mm'
    seen=[]
    result=desktop.transfer_guided(form,(report,),answerer({'units':'mm'},seen),store_dir=tmp_path/'rules')
    assert [q.key for q in seen]==['units']
    assert not result.blocked and result.test_only
    assert saved(result.output_path,'G17','J17')==('10.0042','CMM')


@pytest.mark.parametrize('layout,result_col,tool_col', [('candidate','G','J'),('v512','F','I')])
@pytest.mark.parametrize('labels', [('13A','B','14A','B'),('13a','b','14a','b'),('13A','b','14a','B')], ids=['upper','lower','mixed'])
def test_case_only_copy_reuses_confirmed_order_without_enabling_other_groups(tmp_path,layout,result_col,tool_col,labels):
    from am_cmm.guided import register_local_rule
    col=3 if layout=='candidate' else 2
    sheet_name='AS9102 Form 3' if layout=='candidate' else 'Sheet1'
    def edit(_,sheet):
        sheet.cell(18,col).value=93
        sheet.cell(19,col).value=94
        for row,key,kind,requirement in [(22,'13a','Diameter','Ø5.000 ±0.010'),(23,'b','Diameter','Ø5.000 ±0.010'),(24,'14A','Distance','25.000 ±0.100'),(25,'B','Distance','25.000 ±0.100')]:
            for offset,value in [(0,key),(2,kind),(3,requirement)]:sheet.cell(row,col+offset).value=value
    form=make_workbook(tmp_path/'job.xlsx',layout,mutate=edit)
    report=make_pdf(tmp_path/'report.pdf',record_overrides={
        1:{'line':'900'},2:{'line':'100'},
        3:{'element_name':'LEFT_LOCATION'},
        4:{'dim':'14','element_name':'RIGHT_LOCATION','nominal':'25.000','actual':'25.0600','upper':'+0.100','lower':'-0.100'},
    })
    parsed=parse_cmm(report)
    ordered=sorted(((i,m) for i,m in enumerate(parsed.records,1) if m.dim_no=='13'),key=lambda pair:(pair[1].page,pair[1].visual_lines))
    options=TransferOptions(test_only=True,workbook_sha256=read_form3(form,reporting_groups=True).sha256,
        report_sha256s=(parsed.sha256,),reference='Synthetic user-confirmed report order for parent 13 only',
        bindings=tuple(TargetBinding(key,(SourceRef(parsed.sha256,'machine',index,'Actual'),)) for key,(index,_) in zip(('13A','13B'),ordered)))
    assert options.reporting_slots is False
    register_local_rule(form,(report,),options,label='Confirmed subset',store_dir=tmp_path/'rules')
    with closing(load_workbook(form)) as book:
        for row,label in zip((22,23,24,25),labels):book[sheet_name].cell(row,col).value=label
        copy=tmp_path/'case-only-copy.xlsx';book.save(copy)
    fingerprint=sha256(copy.read_bytes()).hexdigest();seen=[]

    result=desktop.transfer_guided(copy,(report,),answerer({'saved_rules':'use','instances':'hold'},seen),store_dir=tmp_path/'rules')

    assert [q.key for q in seen]==['saved_rules','instances']
    assert result.transferred==4 and not result.blocked
    cells=tuple(f'{column}{row}' for row in (22,23,24,25) for column in (result_col,tool_col))
    assert saved(result.output_path,*cells,layout=layout)==('5.0040','CMM','5.0060','CMM',None,None,None,None)
    assert saved(result.output_path,f'{result_col}20',f'{result_col}21',layout=layout)==(0,'1.0000')
    with closing(load_workbook(result.output_path)) as book:
        assert tuple(book[sheet_name].cell(row,col).value for row in (22,23,24,25))==labels
    assert sha256(copy.read_bytes()).hexdigest()==fingerprint
