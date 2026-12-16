"""Saved-file journeys for bounded TYP requirements and complete chamfers."""
from contextlib import closing
from hashlib import sha256
import json

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_with_record
from am_cmm.parser import parse_cmm
from tools.generate_fixtures import FORMULA
from tools.generate_typ_chamfer_demo import SCALARS, make_typ_chamfer_report, make_typ_chamfer_workbook, typ_chamfer_record


def _run(folder, *, layout="candidate", mutate=None, report_options=None):
    source=make_typ_chamfer_workbook(folder/"input.xlsx",layout,mutate=mutate)
    pdf=make_typ_chamfer_report(folder/"input.pdf",**(report_options or {}))
    assert not parse_cmm(pdf).issues
    record=folder/"decision.json"
    record.write_text(json.dumps(typ_chamfer_record(source,pdf)))
    before=[sha256(p.read_bytes()).hexdigest() for p in (source,pdf)]
    result=transfer_with_record(source,pdf,folder/"draft.xlsx",decision_path=record)
    assert before==[sha256(p.read_bytes()).hexdigest() for p in (source,pdf)]
    return result


def _review(book):
    sheet=book["CMM Review"]
    headers=[c.value for c in sheet[8]]
    return [dict(zip(headers,row)) for row in sheet.iter_rows(min_row=9,values_only=True)]


@pytest.mark.parametrize("layout,result,tool,sheet",[("candidate","G","J","AS9102 Form 3"),("v512","F","I","Sheet1")])
def test_saves_qualified_scalars_and_complete_chamfers_in_both_layouts(tmp_path,layout,result,tool,sheet):
    outcome=_run(tmp_path,layout=layout)
    assert not outcome.blocked and outcome.transferred==11
    with closing(load_workbook(outcome.output_path)) as book:
        form,review=book[sheet],_review(book)
        for row,(_,_,_,actual,*_) in enumerate(SCALARS,22):
            assert form[f"{result}{row}"].value==actual
            assert form[f"{result}{row}"].data_type=="s"
            assert form[f"{tool}{row}"].value=="CMM"
            trace,=[r for r in review if r.get("Destination")==f"'{sheet}'!{result}{row}"]
            assert "TYP" in trace["FAIR requirement"] and "TYP" in trace["Validation"]
            assert trace["Instance mapping"]=="explicit" and trace["Source column"]=="Actual"
            if row in (28,29):assert "TOLERANCE_NOT_VERIFIED" in trace["Reason"]
        for row,token in ((30,"1.47 X 60°"),(31,"1.53 X 60°")):
            assert form[f"{result}{row}"].value==token
            assert form[f"{result}{row}"].data_type=="s" and form[f"{tool}{row}"].value is None
            trace,=[r for r in review if r.get("Destination")==f"'{sheet}'!{result}{row}"]
            assert trace["Status"]=="TRANSFERRED_REVIEW_REQUIRED"
            assert trace["Source kind"]==trace["Source column"]=="Balloon text"
            assert trace["Value written"]==trace["Source value"]==token
            assert "REQUIREMENT_VALIDATION_PENDING" in trace["Reason"]
            assert "TOOLING_NOT_VERIFIED" in trace["Validation"] and not trace["CMM line"]
        assert form[f"{result}17"].value=="10.0042"
        assert form[f"{result}18"].value is None and form[f"{tool}18"].value is None
        assert form[f"{result}20"].value==0 and form[f"{result}21"].value==FORMULA
    assert outcome.coverage["source_copied"]==11 and outcome.coverage["source_total"]==13


@pytest.mark.parametrize("token",["1.49 x 59.8°","1.49x59.8°","1.49 X59.8°","1.49X 59.8°","1.49×59.8°"])
def test_saved_values_follow_changed_source_tokens(tmp_path,token):
    outcome=_run(tmp_path,report_options={"first_actual":"6.7191","chamfer_first":token})
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value=="6.7191"
        assert book["AS9102 Form 3"]["G30"].value==token


@pytest.mark.parametrize("requirement",["ø6.700 +0.040 / -0.000 TYP","ø6.700 +0.030 / -0.000 TYP EXTRA","ø6.700 +0.030 / -0.000 TYP TYP"])
def test_tolerance_conflicts_and_unrecognised_notes_stay_blank(tmp_path,requirement):
    outcome=_run(tmp_path,mutate=lambda _,s:setattr(s["F22"],"value",requirement))
    assert outcome.transferred==10
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None


def test_existing_new_target_entries_and_text_method_are_preserved(tmp_path):
    def edit(_,sheet):
        sheet["G22"],sheet["G23"],sheet["J30"]=0,FORMULA,"Shadowgraph"
    outcome=_run(tmp_path,mutate=edit)
    with closing(load_workbook(outcome.output_path)) as book:
        form=book["AS9102 Form 3"]
        assert form["G22"].value==0 and form["G23"].value==FORMULA
        assert form["J22"].value is form["J23"].value is None
        assert form["G30"].value=="1.47 X 60°" and form["J30"].value=="Shadowgraph"


@pytest.mark.parametrize("units",["","inch"])
def test_new_notation_rules_cannot_override_global_units(tmp_path,units):
    outcome=_run(tmp_path,report_options={"units":units})
    assert outcome.blocked and outcome.transferred==0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{row}"].value is None for row in range(22,32))


def test_repeated_chamfer_payload_holds_entire_group(tmp_path):
    outcome=_run(tmp_path,report_options={"extra_chamfer":True})
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G30"].value is book["AS9102 Form 3"]["G31"].value is None
    assert outcome.transferred==9 and outcome.instance_mapping_errors==1


def test_new_notation_rules_cannot_override_document_identity(tmp_path):
    outcome=_run(tmp_path,mutate=lambda _,s:setattr(s["B3"],"value","SYN-DIFFERENT-DRAWING"))
    assert outcome.blocked and outcome.transferred==0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{row}"].value is None for row in range(22,32))


def test_qualified_diameter_type_conflict_stays_blank(tmp_path):
    outcome=_run(tmp_path,mutate=lambda _,s:setattr(s["E22"],"value","Radius"))
    assert outcome.transferred==10
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None


def test_qualified_diameter_oot_actual_copies_unchanged_and_is_flagged(tmp_path):
    outcome=_run(tmp_path,report_options={"first_actual":"6.7450"})
    assert outcome.transferred==11 and outcome.out_of_tolerance==1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value=="6.7450"
        row,=[r for r in _review(book) if r.get("Destination")=="'AS9102 Form 3'!G22"]
        assert row["Reason"]=="OUT_OF_TOLERANCE" and "TYP" in row["Validation"]
