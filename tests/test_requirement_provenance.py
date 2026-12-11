"""A visible/formula-controlled requirement cannot masquerade as omitted tolerance."""
from openpyxl import load_workbook
from openpyxl.worksheet.formula import ArrayFormula
import pytest
from am_cmm.service import transfer
from tools.generate_distance_demo import make_distance_workbook,make_distance_pdf


@pytest.mark.parametrize('case',['numeric-format','text-format','percent','requirement-array','type-array'])
def test_unverified_display_or_formula_range_withholds_the_affected_measurement(tmp_path,case):
    def edit(_book,form):
        form['F22']='6.400'
        if case=='numeric-format':
            form['F22']=6.4;form['F22'].number_format='0.000" ±0.001"'
        elif case=='text-format':
            form['F22'].number_format='0.000;0.000;0.000;@" ±0.001"'
        elif case=='percent':
            form['F22']=6.4;form['F22'].number_format='0.0%'
        elif case=='requirement-array':
            form['F21']=ArrayFormula(ref='F21:F22',text='=IF({1;1},"6.400 ±0.001","6.400")')
        else:
            form['E21']=ArrayFormula(ref='E21:E22',text='=IF({1;1},"Diameter","Distance")')
    source=make_distance_workbook(tmp_path/'job.xlsx',mutate=edit)
    pdf=make_distance_pdf(tmp_path/'report.pdf')
    out=transfer(source,pdf,tmp_path/'draft.xlsx')
    assert out.transferred==1
    book=load_workbook(out.output_path);form=book['AS9102 Form 3']
    assert form['G22'].value is form['J22'].value is None
    assert form['G17'].value=='10.0042'
    assert any(('UNVERIFIED_REQUIREMENT_FORMAT' in str(row) or 'FORMULA_CHARACTERISTIC_FIELD' in str(row))for row in book['CMM Review'].values)
    book.close()
