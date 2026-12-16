"""Scalar radius policy through the ordinary PDF/workbook transfer entry point."""

from contextlib import closing
from hashlib import sha256

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.parser import parse_cmm
from am_cmm.service import transfer
from tools.generate_distance_demo import make_distance_pdf, make_distance_workbook
from tools.generate_template_demo import _header, _text


def _rows(book, char="45"):
    sheet = book.worksheets[-1]
    headers = [cell.value for cell in sheet[8]]
    return [dict(zip(headers, values, strict=True))
            for values in sheet.iter_rows(min_row=9, values_only=True)
            if str(values[1]) == char]


def _run_radius(tmp_path, *, requirement="R3.000", target_type="Radius", fields=None,
                result=None, tooling=None, **pdf_options):
    def edit(_book, form):
        form["E22"], form["F22"] = target_type, requirement
        form["G22"], form["J22"] = result, tooling

    source = make_distance_workbook(tmp_path / "job.xlsx", mutate=edit)
    values = {"nominal": "3.000", "actual": "3.0040", "deviation": "+0.0040",
              "characteristic": "Radius", "lower": "-0.010", "upper": "+0.010"}
    values.update(fields or {})
    pdf = make_distance_pdf(tmp_path / "report.pdf", record_overrides={3: values}, **pdf_options)
    hashes = [sha256(path.read_bytes()).hexdigest() for path in (source, pdf)]
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert [sha256(path.read_bytes()).hexdigest() for path in (source, pdf)] == hashes
    return outcome


@pytest.mark.parametrize("target_type", ["Radius", "Radii", "  rAdIi  "])
@pytest.mark.parametrize("requirement,status", [
    ("R3.000", "TRANSFERRED_REVIEW_REQUIRED"),
    ("R3.000 ±0.010", "TRANSFERRED"),
    ("R3.000 +0.010/-0.010", "TRANSFERRED"),
])
def test_radius_saves_exact_actual_with_explicit_tolerance_status(tmp_path, target_type, requirement, status):
    outcome = _run_radius(tmp_path, target_type=target_type, requirement=requirement)
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 2
    assert outcome.tolerance_review_count == (status == "TRANSFERRED_REVIEW_REQUIRED")
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form["G22"].value == "3.0040" and form["G22"].data_type == "s"
        assert form["J22"].value == "CMM"
        assert form["G17"].value == "10.0042"
        row, = _rows(book)
        assert row["Status"] == status
        assert row["Reason"] == ("TOLERANCE_NOT_VERIFIED" if status.endswith("REQUIRED") else "WITHIN_LIMITS")
        assert row["Source value"] == row["Value written"] == "3.0040"
        assert "SIGN_VERIFIED" in row["Validation"]
        assert str(row["CMM line"]) == "260"


@pytest.mark.parametrize("requirement", [
    "3.000", "Ø3.000", "SR3.000", "R3.000 MAX", "R3.000 TYP TYP", "R3.000 typ", "R3.000TYP", "2X R3.000",
    "R3.000 REF", "R3.000 +0.010", "R3.000 ±", "R3.000 +0.010/", "R3.000 to R3.010",
    "R-3.000", "R0", "R3e0", "R3,000", "r3.000", "RNaN", "RInfinity",
    "R3.000 ±0.010 extra", "R3.000 MAX TYP", "R3.000 TYP MAX", "R3.000 ± TYP",
    "TYP R3.000", "R3.000 TYPICAL", "RR3.000", "R3.000 / R3.010",
])
def test_radius_does_not_infer_nominal_from_unsupported_or_partial_requirement(tmp_path, requirement):
    outcome = _run_radius(tmp_path, requirement=requirement)
    assert outcome.transferred == 1
    assert outcome.unmatched_source_count == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        row, = _rows(book)
        assert "UNSUPPORTED_REQUIREMENT" in row["Reason"]
        assert row["Source value"] == "3.0040"


@pytest.mark.parametrize("target_type,source_type", [
    ("Radius", "Diameter"), ("Radius", "Distance"), ("Radius", "Radii"),
    ("Radius", "Spherical Radius"), ("Spherical Radius", "Radius"),
    ("Radius MAX", "Radius"), ("Diameter", "Radius"), ("R", "Radius"),
])
def test_radius_requires_literal_designator_and_radius_source_type(tmp_path, target_type, source_type):
    outcome = _run_radius(tmp_path, target_type=target_type, fields={"characteristic": source_type})
    assert outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        row, = _rows(book)
        assert "TYPE_CONFLICT_OR_UNSUPPORTED" in row["Reason"]


@pytest.mark.parametrize("requirement", ["R3.000", "R3.000 ±0.010"])
@pytest.mark.parametrize("fields,reason", [
    ({"actual": "-0.0000", "deviation": "-3.0000"}, "RADIUS_SIGN_UNVERIFIED"),
    ({"actual": "-3.0040", "deviation": "-6.0040"}, "RADIUS_SIGN_UNVERIFIED"),
    ({"deviation": ""}, "RADIUS_SIGN_UNVERIFIED"),
    ({"deviation": "+0.0041"}, "RADIUS_SIGN_UNVERIFIED"),
    ({"deviation": "-0.0040"}, "RADIUS_SIGN_UNVERIFIED"),
    ({"actual": "", "error": "3.0040"}, "ACTUAL_MISSING_OR_INVALID"),
    ({"nominal": "3.001", "deviation": "+0.0030"}, "NOMINAL_CONFLICT"),
])
def test_radius_sign_and_exact_deviation_proof_are_required_with_or_without_tolerance(tmp_path, requirement, fields, reason):
    outcome = _run_radius(tmp_path, requirement=requirement, fields=fields)
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        row, = _rows(book)
        assert reason in row["Reason"]


@pytest.mark.parametrize("requirement,actual,deviation,lower,upper,reason", [
    ("R3.000", "+3.5000", "+0.5000", "-0.010", "+0.010", "TOLERANCE_NOT_VERIFIED"),
    ("R3.000 ±0.010", "3.0100", "+0.0100", "-0.010", "+0.010", "WITHIN_LIMITS"),
    ("R3.000 ±0.010", "3.0101", "+0.0101", "-0.010", "+0.010", "OUT_OF_TOLERANCE"),
    ("R3.000 ±0.010", "0.0000", "-3.0000", "-0.010", "+0.010", "OUT_OF_TOLERANCE"),
    ("R.500 +.010/-.000", "+.5040", "+.0040", "-.000", "+.010", "WITHIN_LIMITS"),
])
def test_radius_preserves_printed_value_and_does_not_assess_unknown_tolerance(tmp_path, requirement, actual, deviation, lower, upper, reason):
    fields = {"actual": actual, "deviation": deviation, "lower": lower, "upper": upper}
    if ".500" in requirement:
        fields["nominal"] = ".500"
    outcome = _run_radius(tmp_path, requirement=requirement, fields=fields)
    assert outcome.transferred == 2
    assert outcome.out_of_tolerance == (reason == "OUT_OF_TOLERANCE")
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value == actual
        row, = _rows(book)
        assert row["Reason"] == reason
        if reason == "TOLERANCE_NOT_VERIFIED":
            assert "no FAIR conformity assessment" in row["Validation"]


@pytest.mark.parametrize("fields", [{"upper": "+0.011"}, {"lower": "-0.011"}])
def test_radius_complete_tolerance_must_match_source_bounds(tmp_path, fields):
    outcome = _run_radius(tmp_path, requirement="R3.000 ±0.010", fields=fields)
    assert outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as book:
        row, = _rows(book)
        assert "TOLERANCE_CONFLICT" in row["Reason"]
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None


@pytest.mark.parametrize("result,tooling,transferred,status", [
    (0, "CMM", 1, "KEPT_EXISTING"), ('=IF(1=1,"","x")', "CMM", 1, "KEPT_EXISTING"),
    ("3.0001", "Vernier", 1, "KEPT_EXISTING"), (None, "Vernier", 1, "NEEDS_REVIEW"),
    (None, " cMm ", 2, "TRANSFERRED_REVIEW_REQUIRED"),
])
def test_radius_preserves_existing_results_and_tooling(tmp_path, result, tooling, transferred, status):
    outcome = _run_radius(tmp_path, result=result, tooling=tooling)
    assert outcome.transferred == transferred
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form["G22"].value == ("3.0040" if transferred == 2 else result)
        assert form["J22"].value == tooling
        row, = _rows(book)
        assert row["Status"] == status


@pytest.mark.parametrize("headers", [
    {"serial": "Serial No.: SYN-002"}, {"drawing": "Drawing No.: AM-SYN-002"},
    {"units": "in"}, {"page": "Page 1 of 2"},
])
def test_radius_document_identity_and_units_remain_required(tmp_path, headers):
    outcome = _run_radius(tmp_path, header_overrides=headers)
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        row, = _rows(book)
        assert row["Status"] == "BLOCKED"


@pytest.mark.parametrize("component,annotation", [(False, False), (True, False), (False, True)])
def test_repeat_radius_suffix_keeps_component_and_parent_balloon_note_gates(tmp_path, component, annotation):
    pdf = tmp_path / "repeat.pdf"
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=1)
    top = _header(canvas, 1, serial="SYN-001", units="mm")
    canvas.drawCentredString(75, 842 - top, "45")
    canvas.drawCentredString(101, 842 - top, "470")
    _text(canvas, top, ((116, "45A"),))
    if component:
        _text(canvas, top, ((281, "Z"),))
    for right, value in ((340, "3.000"), (391, "+0.010"), (448, "3.0040"), (498, "+0.0040")):
        canvas.drawRightString(right, 842 - top, value)
    canvas.drawCentredString(101, 842 - top - 9.3, "87")
    _text(canvas, top + 9.3, ((116, "Radius"),))
    canvas.drawRightString(392, 842 - top - 9.3, "-0.010")
    if annotation:
        _text(canvas, top + 32, ((43, "#BUB_45"),))
        _text(canvas, top + 48, ((43, "PASS"),))
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 1 -")))
    canvas.showPage()
    canvas.save()
    report = parse_cmm(pdf)
    assert not report.issues

    def edit(book, form):
        book["Metadata"]["A2"] = report.identities["drawing"]
        form["C22"], form["E22"], form["F22"] = "45A", "Radii", "R3.000"

    source = make_distance_workbook(tmp_path / "job.xlsx", mutate=edit)
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    held = component or annotation
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == (0 if held else 1)
    assert outcome.unmatched_source_count == 0
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form["G22"].value == (None if held else "3.0040")
        assert form["J22"].value == (None if held else "CMM")
        row, = [r for r in _rows(book, "45A") if r["Source kind"] == "Machine record"]
        assert str(row["CMM Dim No."]) == "45" and row["Element name"] == "45A"
        assert str(row["Source record"]) == "1"
        if held:
            assert ("MULTI_COMPONENT_UNSUPPORTED" if component else "ANNOTATED_CHARACTERISTIC_REVIEW") in row["Reason"]
        else:
            assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
