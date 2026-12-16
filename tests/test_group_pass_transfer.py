"""Normal importer proof for shared PASS, preserving inspection/accountability data."""
from contextlib import closing
from copy import copy
from hashlib import sha256

from openpyxl import load_workbook
import pytest

from am_cmm.service import transfer
from am_cmm.parser import parse_cmm
from tools.generate_fixtures import FORMULA
from tools.generate_group_pass_demo import make_group_pass_report,make_group_pass_workbook


YELLOW="FFFFF2CC"


def _run(folder, *, layout="candidate",mutate=None,report_options=None):
    source=make_group_pass_workbook(folder/"input.xlsx",layout,mutate=mutate)
    pdf=make_group_pass_report(folder/"input.pdf",**(report_options or {}))
    assert not parse_cmm(pdf).issues
    before=[sha256(p.read_bytes()).hexdigest() for p in (source,pdf)]
    outcome=transfer(source,pdf,folder/"draft.xlsx")
    assert before==[sha256(p.read_bytes()).hexdigest() for p in (source,pdf)]
    return source,outcome


def _reviews(book):
    values=list(book["CMM Review"].values)
    return [dict(zip(values[7],row)) for row in values[8:]]


@pytest.mark.parametrize("layout,result,tool,nc,comments,char,sheet",[
    ("candidate","G","J","M","N","C","AS9102 Form 3"),
    ("v512","F","I","L","M","B","Sheet1")])
def test_group_pass_reaches_only_inspection_fields_with_engineer_highlights(tmp_path,layout,result,tool,nc,comments,char,sheet):
    source,outcome=_run(tmp_path,layout=layout)
    assert not outcome.blocked and outcome.transferred==6
    with closing(load_workbook(source)) as old,closing(load_workbook(outcome.output_path)) as new:
        original,form,review=old[sheet],new[sheet],_reviews(new)
        for row in range(22,27):
            assert form[f"{result}{row}"].value=="PASS"
            assert form[f"{result}{row}"].fill.fgColor.rgb==YELLOW
            assert form[f"{tool}{row}"].value==("Thread gauge" if row==24 else "N/A")
            for col in (result,tool,nc,comments):
                before,after=original[f"{col}{row}"],form[f"{col}{row}"]
                assert copy(before.font)==copy(after.font)
                assert copy(before.border)==copy(after.border)
                assert copy(before.alignment)==copy(after.alignment)
                assert before.number_format==after.number_format
                if after.value in {"PASS","N/A"}:assert after.fill.fgColor.rgb==YELLOW
            trace,=[r for r in review if r.get("Destination")==f"'{sheet}'!{result}{row}"]
            assert trace["Status"]=="TRANSFERRED_REVIEW_REQUIRED"
            assert trace["Source value"]==trace["Value written"]==trace["Group verdict"]=="PASS"
            assert "ENGINEER_REVIEW_REQUIRED" in trace["Reason"] and trace["Group targets"]
            assert trace["Source annotation"] and trace["PDF page"] and trace["Visual lines"]
            assert not trace["CMM line"]
        assert form[f"{comments}23"].value=="Retained engineer note"
        assert form[f"{nc}24"].value==FORMULA and form[f"{comments}24"].value==0
        for row in range(17,31):
            start=original[f"{char}{row}"].column
            for col in range(start,start+4):
                assert original.cell(row,col).value==form.cell(row,col).value
                assert original.cell(row,col)._style==form.cell(row,col)._style
        assert form[f"{result}17"].value=="10.0042"
        assert form[f"{result}20"].value==0 and form[f"{result}21"].value==FORMULA
        assert all(form[f"{result}{row}"].value is None for row in [18,27,28,29,30])
    assert outcome.coverage["source_copied"]==3 and outcome.coverage["source_total"]==8
    assert outcome.coverage["source_orphans"]==1 and outcome.coverage["target_written"]==6


@pytest.mark.parametrize("options",[{"duplicate_pass":True},{"duplicate_label":True},{"collide_machine":True},{"first_payload":"UNABLE"}])
def test_ambiguous_or_nonpass_group_does_not_copy_or_add_placeholders(tmp_path,options):
    source,outcome=_run(tmp_path,report_options=options)
    assert outcome.transferred==3
    with closing(load_workbook(source)) as old,closing(load_workbook(outcome.output_path)) as book:
        for row in range(22,25):
            for col in ("G","J","M","N"):
                before,after=old["AS9102 Form 3"][f"{col}{row}"],book["AS9102 Form 3"][f"{col}{row}"]
                assert after.value==before.value and after._style==before._style


def test_existing_result_zero_formula_and_related_inspection_cells_stay_unchanged(tmp_path):
    def edit(_,sheet):sheet["G22"],sheet["G23"]=0,FORMULA
    source,outcome=_run(tmp_path,mutate=edit)
    assert outcome.transferred==4
    with closing(load_workbook(source)) as old,closing(load_workbook(outcome.output_path)) as new:
        for row in (22,23):
            for col in ("G","J","M","N"):
                assert new["AS9102 Form 3"][f"{col}{row}"].value==old["AS9102 Form 3"][f"{col}{row}"].value
                assert new["AS9102 Form 3"][f"{col}{row}"]._style==old["AS9102 Form 3"][f"{col}{row}"]._style
    assert outcome.coverage["source_copied"]==3 and outcome.coverage["source_retained_unverified"]==0


@pytest.mark.parametrize("units",["","inch"])
def test_global_units_block_pass_placeholders_and_highlights(tmp_path,units):
    source,outcome=_run(tmp_path,report_options={"units":units})
    assert outcome.blocked and outcome.transferred==0
    with closing(load_workbook(outcome.output_path)) as book:
        row,=[r for r in _reviews(book) if r.get("Destination")=="'AS9102 Form 3'!G22"]
        assert "document authorization BLOCKED" in row["Validation"]
        assert "document identity and units verified" not in row["Validation"]
    with closing(load_workbook(source)) as old,closing(load_workbook(outcome.output_path)) as new:
        for row in range(22,27):
            for col in ("G","J","M","N"):
                assert new["AS9102 Form 3"][f"{col}{row}"].value==old["AS9102 Form 3"][f"{col}{row}"].value
                assert new["AS9102 Form 3"][f"{col}{row}"]._style==old["AS9102 Form 3"][f"{col}{row}"]._style


@pytest.mark.parametrize("defect",["missing","duplicate"])
def test_ambiguous_optional_comments_are_withheld_without_blocking_group_results(tmp_path,defect):
    def edit(_,sheet):
        if defect=="missing":sheet["N16"]=None
        else:sheet["S16"]="12. Comments"
    _,outcome=_run(tmp_path,mutate=edit)
    assert outcome.transferred==6
    with closing(load_workbook(outcome.output_path)) as book:
        form=book["AS9102 Form 3"]
        assert form["G22"].value=="PASS" and form["J22"].value=="N/A"
        assert form["N22"].value is None and form["N22"].fill.fgColor.rgb!=YELLOW
        row,=[r for r in _reviews(book) if r.get("Destination")=="'AS9102 Form 3'!G22"]
        assert "INSPECTION_DESTINATION_NOT_VERIFIED: comments" in row["Validation"]


def test_duplicate_destination_key_withholds_entire_pass_group(tmp_path):
    def edit(_,sheet):sheet["C23"]="401A"
    _,outcome=_run(tmp_path,mutate=edit)
    assert outcome.blocked and outcome.transferred==0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{row}"].value is None for row in (22,23,24))
        assert any("DUPLICATE_CHAR_NO" in str(row.get("Reason","")) for row in _reviews(book))


def test_reimport_does_not_replace_pass_or_add_placeholders_to_existing_results(tmp_path):
    _,first=_run(tmp_path)
    second=transfer(first.output_path,tmp_path/"input.pdf",tmp_path/"second.xlsx")
    assert second.transferred==0 and second.coverage["source_retained_unverified"]==3
    with closing(load_workbook(first.output_path)) as old,closing(load_workbook(second.output_path)) as new:
        for row in range(17,31):
            for col in range(3,18):
                before,after=old["AS9102 Form 3"].cell(row,col),new["AS9102 Form 3"].cell(row,col)
                assert after.value==before.value and after._style==before._style


def test_group_pass_cannot_bypass_missing_primary_identity(tmp_path):
    def edit(_,sheet):sheet["B3"]=None
    source,outcome=_run(tmp_path,mutate=edit)
    assert outcome.blocked and outcome.transferred==0
    with closing(load_workbook(source)) as old,closing(load_workbook(outcome.output_path)) as new:
        assert all(old["AS9102 Form 3"][f"{col}{row}"]._style==new["AS9102 Form 3"][f"{col}{row}"]._style
                   for row in range(22,27) for col in ("G","J","M","N"))


@pytest.mark.parametrize("valid",[True,False])
def test_group_pass_and_existing_instance_rule_have_one_consistent_owner(tmp_path,valid):
    from am_cmm.instances import InstanceMapping
    from am_cmm.quality import QualityDecision
    def edit(_,sheet):
        if valid:sheet["C23"],sheet["C24"]=None,None
    source=make_group_pass_workbook(tmp_path/"input.xlsx",mutate=edit)
    pdf=make_group_pass_report(tmp_path/"input.pdf")
    decision=QualityDecision(sha256(source.read_bytes()).hexdigest(),sha256(pdf.read_bytes()).hexdigest(),
        "SYN-EXACT-INPUT-RULE",purpose="test-only",instance_mappings=(InstanceMapping(
            "401","balloon-text","report-order","result-slots",("401A",) if valid else ("401A","401B","401C"),"SYN-RULE"),))
    outcome=transfer(source,pdf,tmp_path/"draft.xlsx",quality_decision=decision)
    assert outcome.transferred==(4 if valid else 3)
    assert outcome.instance_mapping_errors==(0 if valid else 1)
    with closing(load_workbook(outcome.output_path)) as book:
        form=book["AS9102 Form 3"]
        assert form["G22"].value==("PASS" if valid else None)
        row,=[r for r in _reviews(book) if r.get("Destination")=="'AS9102 Form 3'!G22"]
        if valid:
            assert row["Group verdict"]=="PASS" and not row["Instance mapping"]
        else:assert "INSTANCE_MAPPING_ERROR" in row["Reason"]
