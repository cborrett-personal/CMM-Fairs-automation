"""Exercise synthetic distance policy through the ordinary two-file entry point."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from am_cmm.parser import parse_cmm
from am_cmm.service import transfer
from tools.generate_distance_demo import make_distance_pdf, make_distance_workbook
from tools.generate_fixtures import FORMULA


NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _review_rows(book):
    review = book.worksheets[-1]
    assert review.title.startswith("CMM Review")
    assert review.sheet_state == "visible"
    headings = [cell.value for cell in review[8]]
    return [dict(zip(headings, values, strict=True))
            for values in review.iter_rows(min_row=9, values_only=True) if values[0] is not None]


def _outside_written_cells(package, member, written):
    sheet = ET.fromstring(package.read(member))
    for row in sheet.findall("s:sheetData/s:row", NS):
        for cell in list(row):
            if cell.get("r") in written:
                row.remove(cell)
    return ET.tostring(sheet)


@pytest.mark.parametrize(
    ("layout", "shifted", "sheet_name", "result_col", "tool_col", "first_row", "member"),
    [
        ("candidate", False, "AS9102 Form 3", "G", "J", 17, "xl/worksheets/sheet2.xml"),
        ("v512", False, "Sheet1", "F", "I", 17, "xl/worksheets/sheet2.xml"),
        ("candidate", True, "Inspection lot draft", "I", "L", 21, "xl/worksheets/sheet3.xml"),
        ("v512", True, "Inspection lot draft", "H", "K", 21, "xl/worksheets/sheet3.xml"),
    ],
)
def test_saves_verified_single_distance_and_keeps_repeated_distance_blank(
    tmp_path, layout, shifted, sheet_name, result_col, tool_col, first_row, member
):
    def preserve_other_content(workbook, _form):
        workbook.create_sheet("CMM Review")["A1"] = "Earlier synthetic review"
        if shifted:
            workbook.create_sheet("Cover", index=0)["A1"] = "Synthetic inspection lot"

    source = make_distance_workbook(
        tmp_path / "distance.xlsx", layout=layout, shifted=shifted, mutate=preserve_other_content
    )
    pdf = make_distance_pdf(tmp_path / "distance.pdf")
    output = tmp_path / "draft.xlsx"
    hashes = (_digest(source), _digest(pdf))

    outcome = transfer(source, pdf, output)

    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 2
    assert outcome.review_count == 2
    assert outcome.kept_existing == 3
    assert outcome.unmatched_source_count == 0
    with closing(load_workbook(output)) as draft:
        form = draft[sheet_name]
        diameter = f"{result_col}{first_row}"
        distance = f"{result_col}{first_row + 5}"
        diameter_tool = f"{tool_col}{first_row}"
        distance_tool = f"{tool_col}{first_row + 5}"
        assert form[diameter].value == "10.0042"
        assert form[diameter_tool].value == "CMM"
        assert form[distance].value == "6.4148"
        assert form[distance].data_type == "s"
        assert form[distance_tool].value == "CMM"
        for row in (first_row + 1, first_row + 6):
            assert form[f"{result_col}{row}"].value is form[f"{tool_col}{row}"].value is None
        assert tuple(form[f"{col}{row}"].value
                     for row in range(first_row + 2, first_row + 5)
                     for col in (result_col, tool_col)) == (
            "25.0500", "Vernier", 0, "CMM", FORMULA, "CMM",
        )
        assert form[f"{result_col}{first_row + 4}"].data_type == "f"
        assert draft["Metadata"]["D3"].value == "=D2*2"
        assert draft["CMM Review"]["A1"].value == "Earlier synthetic review"
        rows = _review_rows(draft)
        written, = [row for row in rows if str(row["Char No."]) == "45"]
        assert written["Status"] == "TRANSFERRED"
        assert written["Value written"] == written["Source value"] == "6.4148"
        assert written["Destination"] == f"'{sheet_name}'!{distance}"
        assert written["Report"] == "distance.pdf"
        assert written["Report SHA256"] == hashes[1]
        assert str(written["PDF page"]) == "1"
        assert str(written["CMM line"]) == "260"
        assert str(written["Element No."]) == "4"
        assert written["Visual lines"].replace("–", "-") == "13-14"
        assert written["Source column"] == "Actual"
        assert "WITHIN_LIMITS" in written["Validation"]
        assert "6.400" in written["Validation"]
        assert written["Rule"]
        for char, lines in (("13", {"110", "120"}), ("46", {"280", "290"})):
            ambiguous = [row for row in rows if str(row["Char No."]) == char]
            assert {str(row["CMM line"]) for row in ambiguous} == lines
            assert all(row["Status"] == "NEEDS_REVIEW"
                       and "AMBIGUOUS_DIM_NUMBER" in row["Reason"]
                       and row["Value written"] in (None, "") for row in ambiguous)
        repeated = [row for row in rows if str(row["Char No."]) == "46"]
        assert {row["Source value"] for row in repeated} == {"9.0030", "9.0040"}
        retained = [row for row in rows if str(row["Char No."]) in {"14", "15", "16"}]
        assert len(retained) == 3
        assert all(row["Status"] == "KEPT_EXISTING" for row in retained)

    permitted = {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels", member}
    with ZipFile(source) as before, ZipFile(output) as after:
        assert set(before.namelist()) <= set(after.namelist())
        assert len(set(after.namelist()) - set(before.namelist())) == 1
        for name in set(before.namelist()) - permitted:
            assert before.read(name) == after.read(name), name
        written_cells = {diameter, diameter_tool, distance, distance_tool}
        assert _outside_written_cells(before, member, written_cells) == _outside_written_cells(after, member, written_cells)
    assert (_digest(source), _digest(pdf)) == hashes


def test_saved_distance_follows_changed_printed_actual_and_deviation(tmp_path):
    source = make_distance_workbook(tmp_path / "distance.xlsx")
    saved = []
    for index, actual in enumerate(("6.4148", "6.4210")):
        pdf = make_distance_pdf(tmp_path / f"distance-{index}.pdf", actual=actual)
        output = tmp_path / f"draft-{index}.xlsx"

        outcome = transfer(source, pdf, output)

        assert outcome.transferred == 2
        with closing(load_workbook(output)) as draft:
            cell = draft["AS9102 Form 3"]["G22"]
            saved.append(cell.value)
            assert cell.data_type == "s"
            evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
            assert evidence["Source value"] == evidence["Value written"] == actual
    assert saved == ["6.4148", "6.4210"]


def _run_distance_case(tmp_path, *, fields=None, requirement=None, type_label=None,
                       result=None, tooling=None, **pdf_options):
    def edit_target(_workbook, form):
        for address, value in (("F22", requirement), ("E22", type_label),
                               ("G22", result), ("J22", tooling)):
            if value is not None:
                form[address] = value

    source = make_distance_workbook(tmp_path / "distance.xlsx", mutate=edit_target)
    pdf = make_distance_pdf(tmp_path / "distance.pdf", record_overrides={3: fields or {}}, **pdf_options)
    output = tmp_path / "draft.xlsx"
    hashes = (_digest(source), _digest(pdf))
    outcome = transfer(source, pdf, output)
    assert (_digest(source), _digest(pdf)) == hashes
    return outcome, output


@pytest.mark.parametrize(
    ("fields", "requirement"),
    [
        ({"actual": "-6.4148", "deviation": "-12.8148"}, None),
        ({"actual": "-0.0000", "deviation": "-6.4000"}, None),
        ({"deviation": ""}, None),
        ({"deviation": "-0.0148"}, None),
        ({"deviation": "+0.0149"}, None),
        ({"deviation": "+0.015"}, None),
        ({"actual": "", "error": "6.4148"}, None),
        ({"nominal": "-6.400", "deviation": "+12.8148"}, "-6.400 +0.050/-0.000"),
        ({"nominal": "0.000", "actual": "0.0000", "deviation": "+0.0000"}, "0 +0.050/-0.000"),
        ({"nominal": "6.401", "deviation": "+0.0138"}, None),
        ({"upper": "+0.051"}, None),
        ({"lower": "-0.001"}, None),
        ({"lower": "+0.001"}, None),
    ],
    ids=("negative-actual", "negative-zero", "missing-deviation", "reversed-deviation",
         "inconsistent-deviation", "rounded-deviation", "no-error-fallback", "negative-nominal",
         "zero-nominal", "different-nominal", "different-upper", "different-lower", "wrong-offset-sign"),
)
def test_uncertain_distance_sign_or_specification_withholds_both_cells(tmp_path, fields, requirement):
    outcome, output = _run_distance_case(tmp_path, fields=fields, requirement=requirement)

    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 1
    assert outcome.review_count == 3
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G22"].value is form["J22"].value is None
        assert form["G17"].value == "10.0042"
        evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert evidence["Status"] == "NEEDS_REVIEW"
        assert evidence["Reason"]
        assert evidence["Value written"] in (None, "")
        assert evidence["Source value"] == (fields.get("actual", "6.4148") or None)
        assert evidence["Source column"] == "Actual"
        assert str(evidence["PDF page"]) == "1"
        assert str(evidence["CMM line"]) == "260"


@pytest.mark.parametrize("requirement", [
    "Ø6.400 +0.050/-0.000", "2X 6.400 +0.050/-0.000", "6.400", "6.400 +0.050",
    "check 6.400 +0.050/-0.000", "6.400 +0.050/-0.000 REF", "6.400 to 6.450",
])
def test_partial_or_annotated_distance_requirement_cannot_authorize_write(tmp_path, requirement):
    outcome, output = _run_distance_case(tmp_path, requirement=requirement)

    assert outcome.transferred == 1
    with closing(load_workbook(output)) as draft:
        assert draft["AS9102 Form 3"]["G22"].value is draft["AS9102 Form 3"]["J22"].value is None


@pytest.mark.parametrize(
    ("target_type", "source_type", "allowed"),
    [
        ("Distance", "Distance", True), ("Distance", "Distance X", True),
        ("Distance", "Distance Y", True), ("Distance", "Distance Z", True),
        ("Distance X", "Distance X", True), ("Distance Y", "Distance Y", True),
        ("Distance Z", "Distance Z", True), ("  distance   y  ", "distance y", True),
        ("Distance Y", "Distance", False), ("Distance X", "Distance Y", False),
        ("Distance", "Distance XY", False), ("Distance XY", "Distance Y", False),
        ("Length", "Distance Y", False), ("Distance", "Position", False),
        ("Diameter", "Distance Y", False), ("Distance", "Diameter", False),
    ],
)
def test_distance_axis_must_be_supported_and_prove_the_target_axis(
    tmp_path, target_type, source_type, allowed
):
    outcome, output = _run_distance_case(
        tmp_path, type_label=target_type, fields={"characteristic": source_type}
    )

    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 1 + allowed
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G22"].value == ("6.4148" if allowed else None)
        assert form["J22"].value == ("CMM" if allowed else None)


@pytest.mark.parametrize(
    ("actual", "deviation", "requirement", "lower", "upper", "validation"),
    [
        ("+6.4148", "+0.0148", None, "-0.000", "+0.050", "WITHIN_LIMITS"),
        ("6.4500", "+0.0500", None, "-0.000", "+0.050", "WITHIN_LIMITS"),
        ("6.4501", "+0.0501", None, "-0.000", "+0.050", "OUT_OF_TOLERANCE"),
        ("6.3999", "-0.0001", None, "-0.000", "+0.050", "OUT_OF_TOLERANCE"),
        ("0.0000", "-6.4000", None, "-0.000", "+0.050", "OUT_OF_TOLERANCE"),
        ("6.4148", "+0.0148", "6.400 ±0.050", "-0.050", "+0.050", "WITHIN_LIMITS"),
    ],
)
def test_verified_nonnegative_distance_transfers_exact_printed_value_and_limit_flag(
    tmp_path, actual, deviation, requirement, lower, upper, validation
):
    outcome, output = _run_distance_case(
        tmp_path, requirement=requirement,
        fields={"actual": actual, "deviation": deviation, "lower": lower, "upper": upper},
    )

    assert outcome.transferred == 2
    assert outcome.out_of_tolerance == (validation == "OUT_OF_TOLERANCE")
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G22"].value == actual
        assert form["G22"].data_type == "s"
        assert form["J22"].value == "CMM"
        assert form["M22"].value is None
        evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert evidence["Source value"] == evidence["Value written"] == actual
        assert validation in evidence["Validation"]


@pytest.mark.parametrize(
    ("result", "tooling", "transfers", "status"),
    [("6.4001", "Vernier", 1, "KEPT_EXISTING"), (0, "CMM", 1, "KEPT_EXISTING"),
     (FORMULA, "CMM", 1, "KEPT_EXISTING"), (" ", "CMM", 1, "KEPT_EXISTING"),
     (None, "Vernier", 1, "NEEDS_REVIEW"), (None, " cMm ", 2, "TRANSFERRED")],
)
def test_distance_preserves_existing_results_and_tooling(tmp_path, result, tooling, transfers, status):
    outcome, output = _run_distance_case(tmp_path, result=result, tooling=tooling)

    assert outcome.transferred == transfers
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G22"].value == ("6.4148" if transfers == 2 else result)
        assert form["J22"].value == tooling
        evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert evidence["Status"] == status


def test_distance_repeated_element_cannot_authorize_unique_dim_write(tmp_path):
    outcome, output = _run_distance_case(
        tmp_path, fields={"element": "5", "characteristic": "Distance"}
    )

    assert outcome.transferred == 1
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G22"].value is form["J22"].value is None
        evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert "REPEATED_ELEMENT" in evidence["Reason"]
        assert str(evidence["CMM line"]) == "260"


def test_distance_can_share_element_with_a_different_characteristic(tmp_path):
    outcome, output = _run_distance_case(tmp_path, fields={"element": "1"})

    assert outcome.transferred == 2
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert form["G17"].value == "10.0042"
        assert form["G22"].value == "6.4148"


def test_duplicate_distance_targets_keep_both_result_and_tooling_blank(tmp_path):
    def duplicate_target(_workbook, form):
        form["C23"] = 45

    source = make_distance_workbook(tmp_path / "distance.xlsx", mutate=duplicate_target)
    pdf = make_distance_pdf(tmp_path / "distance.pdf")
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")

    assert outcome.blocked
    assert outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as draft:
        form = draft["AS9102 Form 3"]
        assert all(form[cell].value is None for cell in ("G22", "J22", "G23", "J23"))
        evidence = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert len(evidence) == 2
        assert all(row["Status"] == "BLOCKED" and row["Value written"] in (None, "")
                   for row in evidence)


@pytest.mark.parametrize("report_options", [
    {"header_overrides": {"serial": "Serial No.: SYN-002"}},
    {"header_overrides": {"units": "in"}},
    {"header_overrides": {"units": ""}},
    {"header_overrides": {"page": "Page 1 of 2"}},
    {"extra_line": "Unrecognized synthetic report record"},
])
def test_distance_eligibility_cannot_bypass_document_wide_blockers(tmp_path, report_options):
    outcome, output = _run_distance_case(tmp_path, **report_options)

    assert outcome.blocked
    assert outcome.transferred == 0
    with closing(load_workbook(output)) as draft:
        form = draft["AS9102 Form 3"]
        assert all(form[cell].value is None for cell in ("G17", "J17", "G22", "J22"))
        evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "45"]
        assert evidence["Status"] == "BLOCKED"
        assert str(evidence["CMM line"]) == "260"
        assert evidence["Source value"] == "6.4148"
        assert evidence["Value written"] in (None, "")


def test_demo_command_generates_inputs_with_changed_actual_and_matching_deviation(tmp_path):
    command = Path(__file__).resolve().parents[1] / "tools" / "generate_distance_demo.py"
    subprocess.run(
        [sys.executable, str(command), "--output-dir", str(tmp_path), "--actual", "6.4210"],
        check=True, capture_output=True, text=True,
    )
    report = parse_cmm(tmp_path / "distance.pdf")
    assert not report.issues
    distance, = [rec for rec in report.records if rec.dim_no == "45"]
    assert distance.actual == "6.4210"
    assert distance.deviation == "+0.0210"
    assert distance.line_no == "260"
    for filename, sheet_name, cell in (
        ("distance-candidate.xlsx", "AS9102 Form 3", "G22"),
        ("distance-v512.xlsx", "Sheet1", "F22"),
    ):
        outcome = transfer(tmp_path / filename, tmp_path / "distance.pdf", tmp_path / f"{filename}.draft.xlsx")
        assert outcome.transferred == 2
        with closing(load_workbook(outcome.output_path)) as draft:
            assert draft[sheet_name][cell].value == "6.4210"
