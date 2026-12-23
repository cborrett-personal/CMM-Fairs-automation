"""Evaluated results remain distinct from coordinates and supporting points."""
from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.packet_models import ControlColumn,SourceRef,TargetBinding,TransferOptions
from am_cmm.service import transfer_package
from tools.generate_fixtures import make_pdf,make_workbook


def run(tmp_path,kind,source_kind,*,requirement='0.050 MAX',actual='0.0340',deviation='0.0020',column='Actual',role=None):
    def edit(_,sheet):sheet['E17']=kind;sheet['F17']=requirement
    form=make_workbook(tmp_path/'form.xlsx',mutate=edit)
    pdf=make_pdf(tmp_path/'report.pdf',record_overrides={0:{'characteristic':source_kind,'nominal':'5.3500' if kind=='Thread' else '0.0000',
        'actual':actual,'deviation':deviation,'upper':'+0.050','lower':'0.000'}})
    digest=sha256(pdf.read_bytes()).hexdigest()
    options=TransferOptions(test_only=True,reference='SYN-EVALUATED-CONTROL',
        bindings=(TargetBinding('12',(SourceRef(digest,'machine',1,column,role),)),) if role else (),
        control_columns=(ControlColumn('12',column),) if kind in ('Position','Concentricity','Profile') and not role else ())
    output=transfer_package(form,(pdf,),tmp_path/'draft.xlsx',options=options)
    with closing(load_workbook(output.output_path)) as book:
        sheet=book['AS9102 Form 3'];values={a:sheet[a].value for a in ('G17','J17','F17','G19')}
        review=' '.join(str(c.value) for row in book[book.sheetnames[-1]] for c in row if c.value is not None)
    return output,values,review


def test_coordinate_actual_cannot_fill_a_gdt_row_or_block_independent_distance(tmp_path):
    result,values,review=run(tmp_path,'Position','Position X',actual='12.0340')
    assert not result.blocked
    assert values['G17'] is values['J17'] is None
    assert values['G19']=='25.0600'
    assert 'GDT_AXIS_COMPONENT_NOT_FINAL_RESULT' in review


def test_supporting_profile_offset_stays_in_review_with_its_raw_sign(tmp_path):
    result,values,review=run(tmp_path,'Profile','Distance',actual='-0.0340',role='profile_offset')
    assert not result.blocked
    assert values['G17'] is values['J17'] is None
    assert '-0.0340' in review and 'PROFILE_FINAL_RESULT_NOT_ESTABLISHED' in review


def test_printed_evaluated_profile_is_not_doubled(tmp_path):
    result,values,_=run(tmp_path,'Profile','Profile',actual='0.0340')
    assert not result.blocked and (values['G17'],values['J17'])==('0.0340','CMM')


def test_bonus_modifier_is_reviewed_without_changing_requirement(tmp_path):
    req='0.020 MAX Ⓜ'
    result,values,review=run(tmp_path,'Position','Position',requirement=req)
    assert not result.blocked and values['G17']=='0.0340'
    assert values['F17']==req and 'BONUS_TOLERANCE_NOT_VERIFIED' in review


def test_composite_frame_needs_existing_segment_mapping(tmp_path):
    result,values,review=run(tmp_path,'Position','Position',requirement='COMPOSITE 0.05 / 0.02')
    assert not result.blocked and values['G17'] is values['J17'] is None
    assert 'COMPOSITE_SEGMENT_MAPPING_REQUIRED' in review


def test_explicit_pitch_diameter_is_numeric_thread_evidence(tmp_path):
    result,values,review=run(tmp_path,'Thread','Pitch Diameter',requirement='M6 X 1',actual='5.3760')
    assert not result.blocked and (values['G17'],values['J17'])==('5.3760','CMM')
    assert 'THREAD_PITCH_DIAMETER_ONLY' in review


def test_axis_specific_deviation_is_not_a_final_position_diameter(tmp_path):
    result,values,review=run(tmp_path,'Position','Position X',column='Deviation')
    assert not result.blocked and values['G17'] is None
    assert 'GDT_AXIS_COMPONENT_NOT_FINAL_RESULT' in review


def test_selected_final_concentricity_is_copied_without_another_factor_of_two(tmp_path):
    result,values,review=run(tmp_path,'Concentricity','Concentricity',actual='0.0170',deviation='0.0340',column='Deviation')
    assert not result.blocked and (values['G17'],values['J17'])==('0.0340','CMM')
    assert 'LEGACY_RULE_CONFLICT' in review


def test_standalone_datum_does_not_get_a_numeric_measurement(tmp_path):
    result,values,review=run(tmp_path,'Datum','Diameter',requirement='-A-')
    assert not result.blocked and values['G17'] is None
    assert 'STANDALONE_DATUM_NO_MEASUREMENT' in review


@pytest.mark.parametrize('printed,expected',[('Rz 3.400 um','Rz 3.400 um'),('PASS',None)])
def test_surface_numeric_rz_and_unverified_attribute_method(tmp_path,printed,expected):
    from test_packet_writer import _pdf
    def edit(_,sheet):sheet['B5']=None;sheet['E17']='Surface Finish';sheet['F17']='Rz 4.0 MAX'
    form=make_workbook(tmp_path/'form.xlsx',mutate=edit)
    pdf=_pdf(tmp_path/'report.pdf',measurements=(),manual_entries=('#BUB_12',printed))
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value==expected
        assert book['AS9102 Form 3']['J17'].value is None
        if expected is None:
            review=' '.join(str(c.value) for row in book[book.sheetnames[-1]] for c in row if c.value)
            assert 'SURFACE_ATTRIBUTE_METHOD_UNVERIFIED' in review


def test_surface_parameters_ra_and_rz_are_not_interchangeable(tmp_path):
    from test_packet_writer import _pdf
    def edit(_,sheet):sheet['B5']=None;sheet['E17']='Surface Finish';sheet['F17']='Rz 4.0 MAX'
    form=make_workbook(tmp_path/'form.xlsx',mutate=edit)
    pdf=_pdf(tmp_path/'report.pdf',measurements=(),manual_entries=('#BUB_12','Ra 0.400 um'))
    result=transfer_package(form,(pdf,),tmp_path/'draft.xlsx')
    with closing(load_workbook(result.output_path)) as book:
        assert book['AS9102 Form 3']['G17'].value is None


def test_ordinary_diameter_does_not_establish_thread_pitch_diameter(tmp_path):
    _,values,_=run(tmp_path,'Thread','Diameter',requirement='M6 X 1',actual='5.3760')
    assert values['G17'] is values['J17'] is None
