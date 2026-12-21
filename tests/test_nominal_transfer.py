"""Synthetic saved-file regressions for AC20–AC25 nominal-only transfer."""

from contextlib import closing
from dataclasses import replace
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.__main__ import main
from am_cmm.desktop import _format_outcome
from am_cmm.models import Measurement, ParsedReport
from am_cmm.parser import parse_cmm
from am_cmm.service import plan_transfer, transfer
from am_cmm.workbook import Form3, Target
from tools.generate_distance_demo import make_distance_workbook, make_distance_pdf
from tools.generate_fixtures import FORMULA
from tools.generate_nominal_demo import make_nominal_pdf, make_nominal_workbook
from tools.generate_template_demo import _header, _text


NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
FAMILIES = [("diameter", 0, "12", 17), ("distance", 3, "45", 22)]


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _review_rows(book):
    review = book.worksheets[-1]
    assert review.title.startswith("CMM Review")
    assert review.sheet_state == "visible"
    headers = [cell.value for cell in review[8]]
    return [dict(zip(headers, values, strict=True))
            for values in review.iter_rows(min_row=9, values_only=True) if values[0]]


def _evidence(book, char):
    row, = [row for row in _review_rows(book) if str(row["Char No."]) == char]
    return row


def _assert_warning(row):
    assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
    assert row["Reason"] == "TOLERANCE_NOT_VERIFIED"
    assert row["Value written"] == row["Source value"]
    assert "LOCAL_NOMINAL_MATCH_VERIFIED" in row["Validation"]
    assert "SIGN_VERIFIED" in row["Validation"]
    assert "FAIR requirement" in row["Validation"]
    assert "evidence only" in row["Validation"]
    assert "WITHIN_LIMITS" not in row["Validation"]
    assert "OUT_OF_TOLERANCE" not in row["Validation"]


def _outside_written_cells(package, member, written):
    sheet = ET.fromstring(package.read(member))
    for row in sheet.findall("s:sheetData/s:row", NS):
        for cell in list(row):
            if cell.get("r") in written:
                row.remove(cell)
    return ET.tostring(sheet)


@pytest.mark.parametrize(
    "layout,shifted,sheet,result_col,tool_col,first_row,member",
    [
        ("candidate", False, "AS9102 Form 3", "G", "J", 17, "xl/worksheets/sheet2.xml"),
        ("v512", False, "Sheet1", "F", "I", 17, "xl/worksheets/sheet2.xml"),
        ("candidate", True, "Inspection lot draft", "I", "L", 21, "xl/worksheets/sheet3.xml"),
        ("v512", True, "Inspection lot draft", "H", "K", 21, "xl/worksheets/sheet3.xml"),
    ],
)
def test_normal_importer_writes_nominals_but_marks_tolerance_unverified(
    tmp_path, layout, shifted, sheet, result_col, tool_col, first_row, member
):
    def preserve_other_content(workbook, _form):
        workbook.create_sheet("CMM Review")["A1"] = "Earlier synthetic review"
        if shifted:
            workbook.create_sheet("Cover", index=0)["A1"] = "Synthetic inspection lot"

    source = make_nominal_workbook(tmp_path / "job.xlsx", layout, shifted=shifted, mutate=preserve_other_content)
    pdf = make_nominal_pdf(tmp_path / "report.pdf")
    hashes = (_digest(source), _digest(pdf))
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")

    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 2
    assert outcome.tolerance_review_count == 2
    assert outcome.review_count == 2
    assert outcome.kept_existing == 3
    assert outcome.unmatched_source_count == outcome.out_of_tolerance == 0
    assert "2 transferred with tolerance unverified" in outcome.messages[0]
    assert "2 unresolved Form 3 targets" in outcome.messages[0]
    with closing(load_workbook(outcome.output_path)) as book:
        form = book[sheet]
        dia, dist = (f"{result_col}{row}" for row in (first_row, first_row + 5))
        tools = tuple(f"{tool_col}{row}" for row in (first_row, first_row + 5))
        assert (form[dia].value, form[dist].value) == ("10.0042", "6.4148")
        assert form[dia].data_type == form[dist].data_type == "s"
        assert tuple(form[cell].value for cell in tools) == ("CMM", "CMM")
        assert all(form[f"{col}{row}"].value is None
                   for row in (first_row + 1, first_row + 6) for col in (result_col, tool_col))
        assert tuple(form[f"{col}{row}"].value
                     for row in range(first_row + 2, first_row + 5) for col in (result_col, tool_col)) == (
            "25.0500", "Vernier", 0, "CMM", FORMULA, "CMM",
        )
        assert form[f"{result_col}{first_row + 4}"].data_type == "f"
        assert book["Metadata"]["D3"].value == "=D2*2"
        assert book["CMM Review"]["A1"].value == "Earlier synthetic review"
        rows = _review_rows(book)
        written = [row for row in rows if row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"]
        assert {str(row["Char No."]) for row in written} == {"12", "45"}
        for char, result, cmm_line, element, visual, requirement, lower, upper in (
            ("12", dia, "100", "1", "7-8", "Ø10.000", "-0.000", "+0.010"),
            ("45", dist, "260", "4", "13-14", "6.400", "-0.000", "+0.050"),
        ):
            row = _evidence(book, char)
            _assert_warning(row)
            assert requirement in row["Validation"]
            assert lower in row["Validation"] and upper in row["Validation"]
            assert row["Destination"] == f"'{sheet}'!{result}"
            assert row["Report"] == pdf.name and row["Report SHA256"] == hashes[1]
            assert row["Source column"] == "Actual"
            assert str(row["PDF page"]) == "1" and str(row["CMM line"]) == cmm_line
            assert str(row["Element No."]) == element
            assert row["Visual lines"].replace("–", "-") == visual
            assert row["Rule"]
        assert sum(row["Status"] == "KEPT_EXISTING" for row in rows) == 3
        for char in ("13", "46"):
            ambiguous = [row for row in rows if str(row["Char No."]) == char]
            assert len(ambiguous) == 2
            assert all(row["Status"] == "NEEDS_REVIEW" and "AMBIGUOUS_DIM_NUMBER" in row["Reason"]
                       and not row["Value written"] for row in ambiguous)
        assert any("2 transferred with tolerance unverified" in str(cell.value)
                   for row in book.worksheets[-1].iter_rows(max_row=7) for cell in row)

    permitted = {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels", member}
    with ZipFile(source) as before, ZipFile(outcome.output_path) as after:
        assert set(before.namelist()) <= set(after.namelist())
        assert len(set(after.namelist()) - set(before.namelist())) == 1
        for name in set(before.namelist()) - permitted:
            assert before.read(name) == after.read(name), name
        written_cells = {dia, dist, *tools}
        assert _outside_written_cells(before, member, written_cells) == _outside_written_cells(after, member, written_cells)
    assert (_digest(source), _digest(pdf)) == hashes


def _run_case(tmp_path, *, family="distance", fields=None, requirement=None, type_label=None,
              result=None, tooling=None, mutate=None, **pdf_options):
    _, record_index, char, row = next(item for item in FAMILIES if item[0] == family)

    def edit(workbook, form):
        for col, value in (("F", requirement), ("E", type_label), ("G", result), ("J", tooling)):
            if value is not None:
                form[f"{col}{row}"] = value
        if mutate:
            mutate(workbook, form)

    source = make_nominal_workbook(tmp_path / "job.xlsx", mutate=edit)
    pdf = make_nominal_pdf(tmp_path / "report.pdf", record_overrides={record_index: fields or {}}, **pdf_options)
    hashes = (_digest(source), _digest(pdf))
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert (_digest(source), _digest(pdf)) == hashes
    return outcome, char, row


@pytest.mark.parametrize("family", ["diameter", "distance"])
@pytest.mark.parametrize("fields", [
    {"actual": "-0.0000"}, {"actual": "-1.0000"}, {"deviation": ""},
    {"deviation": "-0.0148"}, {"deviation": "+0.0149"}, {"deviation": "+0.015"},
    {"actual": "", "error": "6.4148"}, {"nominal": "6.401"},
], ids=["minus-zero", "negative-actual", "missing-deviation", "reversed-deviation",
        "inexact-deviation", "rounded-deviation", "no-error-fallback", "nominal-conflict"])
def test_nominal_sign_or_ownership_failure_withholds_result_and_tooling(tmp_path, family, fields):
    fields = fields.copy()
    nominal = "10.000" if family == "diameter" else "6.400"
    if fields.get("actual", "").startswith("-"):
        fields["deviation"] = f"{Decimal(fields['actual']) - Decimal(nominal):+f}"
    elif fields.get("deviation") == "-0.0148" and family == "diameter":
        fields["deviation"] = "-0.0042"
    outcome, char, row = _run_case(tmp_path, family=family, fields=fields)
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == outcome.tolerance_review_count == 1
    assert outcome.review_count == 3
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form[f"G{row}"].value is form[f"J{row}"].value is None
        evidence = _evidence(book, char)
        assert evidence["Status"] == "NEEDS_REVIEW"
        reason = ("NOMINAL_CONFLICT" if "nominal" in fields else
                  "ACTUAL_MISSING_OR_INVALID" if fields.get("actual") == "" else f"{family.upper()}_SIGN_UNVERIFIED")
        assert reason in evidence["Reason"]
        assert evidence["Source column"] == "Actual" and evidence["PDF page"] and evidence["CMM line"]
        assert not evidence["Value written"]


@pytest.mark.parametrize("family,nominal,actual,deviation", [
    ("diameter", "10.000", "10.0099", "+0.0099"),
    ("distance", "6.400", "+6.4210", "+0.0210"),
    ("diameter", ".500", "+.5148", "+.0148"),
    ("distance", ".500", ".0000", "-.5000"),
    ("diameter", ".500", "0.0000", "-.5000"),
])
def test_changed_printed_nominal_actual_and_deviation_are_saved_exactly(tmp_path, family, nominal, actual, deviation):
    requirement = ("⌀" if family == "diameter" and nominal.startswith(".") else "") + nominal
    outcome, char, row = _run_case(tmp_path, family=family, requirement=requirement,
                                   fields={"nominal": nominal, "actual": actual, "deviation": deviation})
    assert outcome.transferred == outcome.tolerance_review_count == 2
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form[f"G{row}"].value == actual and form[f"G{row}"].data_type == "s"
        assert form[f"J{row}"].value == "CMM"
        assert form[f"M{row}"].value is None
        evidence = _evidence(book, char)
        _assert_warning(evidence)
        assert evidence["Source value"] == evidence["Value written"] == actual


@pytest.mark.parametrize("family", ["diameter", "distance"])
def test_report_limits_are_evidence_even_when_actual_is_outside_them(tmp_path, family):
    actual, deviation = ("10.5000", "+0.5000") if family == "diameter" else ("6.9000", "+0.5000")
    outcome, char, row = _run_case(tmp_path, family=family, fields={"actual": actual, "deviation": deviation})
    assert outcome.transferred == outcome.tolerance_review_count == 2
    assert outcome.out_of_tolerance == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"][f"G{row}"].value == actual
        _assert_warning(_evidence(book, char))


@pytest.mark.parametrize("family", ["diameter", "distance"])
@pytest.mark.parametrize("requirement", [
    "2X 6.400", "(6.400)", "=6.400", "check 6.400", "6.400 REF", "6.400 ±",
    "6.400 +0.050", "6.400 +0.050/", "6.400 ±0.050 REF", "6.400 to 6.450",
    "6.400 +0.050/-0.000 extra", "ØØ6.400", "6.4e0", "6,400", "-6.400", "0",
])
def test_embedded_or_malformed_explicit_requirement_never_falls_back_to_nominal(tmp_path, family, requirement):
    if family == "diameter":
        requirement = requirement.replace("6.400", "10.000").replace("6.450", "10.050")
        requirement = requirement.replace("6.4e0", "1e1").replace("6,400", "10,000")
    outcome, char, row = _run_case(tmp_path, family=family, requirement=requirement)
    assert outcome.transferred == outcome.tolerance_review_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"][f"G{row}"].value is book["AS9102 Form 3"][f"J{row}"].value is None
        evidence = _evidence(book, char)
        assert evidence["Status"] == "NEEDS_REVIEW" and not evidence["Value written"]


@pytest.mark.parametrize("family,requirement", [
    ("diameter", "Ø10.000 +0.011/-0.000"), ("distance", "6.400 +0.051/-0.000"),
])
def test_explicit_tolerance_conflict_stays_unwritten(tmp_path, family, requirement):
    outcome, char, row = _run_case(tmp_path, family=family, requirement=requirement)
    assert outcome.transferred == outcome.tolerance_review_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"][f"G{row}"].value is book["AS9102 Form 3"][f"J{row}"].value is None
        assert "TOLERANCE_CONFLICT" in _evidence(book, char)["Reason"]


def test_nominal_write_and_fully_toleranced_diameter_keep_separate_verdicts(tmp_path):
    def omit_only_distance(_book, form):
        form["F22"] = "6.400"

    source = make_distance_workbook(tmp_path / "job.xlsx", mutate=omit_only_distance)
    # The existing fully toleranced diameter path does not require Deviation.
    pdf = make_distance_pdf(tmp_path / "report.pdf", record_overrides={0: {"deviation": ""}})
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert outcome.transferred == 2 and outcome.tolerance_review_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        diameter = _evidence(book, "12")
        assert book["AS9102 Form 3"]["G17"].value == "10.0042"
        assert diameter["Status"] == "TRANSFERRED" and diameter["Reason"] == "WITHIN_LIMITS"
        _assert_warning(_evidence(book, "45"))


@pytest.mark.parametrize("target_type,source_type,allowed", [
    ("Distance", "Distance Y", True), ("Distance Y", "Distance Y", True),
    ("  distance   z ", "distance z", True), ("Distance X", "Distance Y", False),
    ("Distance Y", "Distance", False), ("Distance XY", "Distance Y", False),
    ("Length", "Distance Y", False), ("Distance", "Position", False),
    ("Distance", "Diameter", False), ("Diameter", "Distance Y", False),
])
def test_nominal_distance_type_and_axis_must_prove_ownership(tmp_path, target_type, source_type, allowed):
    outcome, char, row = _run_case(tmp_path, type_label=target_type, fields={"characteristic": source_type})
    assert outcome.transferred == outcome.tolerance_review_count == 1 + allowed
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form[f"G{row}"].value == ("6.4148" if allowed else None)
        assert form[f"J{row}"].value == ("CMM" if allowed else None)
        if not allowed:
            assert "TYPE_CONFLICT_OR_UNSUPPORTED" in _evidence(book, char)["Reason"]


@pytest.mark.parametrize("result,tooling,status,written", [
    (0, "CMM", "KEPT_EXISTING", False), (FORMULA, "CMM", "KEPT_EXISTING", False),
    (" ", "CMM", "KEPT_EXISTING", False), ("6.4001", "Vernier", "KEPT_EXISTING", False),
    (None, "Vernier", "NEEDS_REVIEW", False), (None, " cMm ", "TRANSFERRED_REVIEW_REQUIRED", True),
])
def test_existing_results_and_tooling_remain_authoritative(tmp_path, result, tooling, status, written):
    outcome, char, row = _run_case(tmp_path, result=result, tooling=tooling)
    assert outcome.transferred == outcome.tolerance_review_count == 1 + written
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form[f"G{row}"].value == ("6.4148" if written else result)
        assert form[f"J{row}"].value == tooling
        if result == FORMULA:
            assert form[f"G{row}"].data_type == "f"
        assert _evidence(book, char)["Status"] == status


def test_nominal_unique_dim_can_reuse_element_from_another_dim(tmp_path):
    outcome, char, row = _run_case(tmp_path, fields={"element": "5", "characteristic": "Distance"})
    assert outcome.transferred == outcome.tolerance_review_count == 2
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"][f"G{row}"].value == "6.4148"
        assert book["AS9102 Form 3"][f"J{row}"].value == "CMM"
        assert _evidence(book, char)["Status"] == "TRANSFERRED_REVIEW_REQUIRED"


def test_duplicate_nominal_source_is_not_collapsed_to_one_candidate(tmp_path):
    source = make_nominal_workbook(tmp_path / "job.xlsx")
    pdf = make_nominal_pdf(tmp_path / "report.pdf", record_overrides={4: {"dim": "45"}})
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert outcome.transferred == 2 and outcome.tolerance_review_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        evidence = [row for row in _review_rows(book) if str(row["Char No."]) == "45"]
        assert len(evidence) == 2
        assert {str(row["CMM line"]) for row in evidence} == {"260", "280"}
        assert all("AMBIGUOUS_DIM_NUMBER" in row["Reason"] and not row["Value written"] for row in evidence)


@pytest.mark.parametrize("report_options", [
    {"header_overrides": {"serial": "Serial No.: SYN-002"}},
    {"header_overrides": {"drawing": "Drawing No.: AM-SYN-002"}},
    {"header_overrides": {"units": "in"}}, {"header_overrides": {"units": ""}},
    {"header_overrides": {"page": "Page 1 of 2"}},
    {"extra_line": "Unrecognized synthetic report record"},
])
def test_global_identity_units_and_malformed_report_block_every_nominal_write(tmp_path, report_options):
    outcome, char, _row = _run_case(tmp_path, **report_options)
    assert outcome.blocked
    assert outcome.transferred == outcome.tolerance_review_count == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][cell].value is None for cell in ("G17", "J17", "G22", "J22"))
        evidence = _evidence(book, char)
        assert evidence["Status"] == "BLOCKED" and not evidence["Value written"]
        assert evidence["Source value"] == "6.4148" and str(evidence["CMM line"]) == "260"


@pytest.mark.parametrize("blocker", ["duplicate-target", "body-units"])
def test_form_wide_conflicts_block_every_nominal_write(tmp_path, blocker):
    def edit(_book, form):
        if blocker == "duplicate-target":
            form["C23"] = 45
        else:
            form["A25"], form["B25"] = "Measurement units", "in"

    outcome, _char, _row = _run_case(tmp_path, mutate=edit)
    assert outcome.blocked
    assert outcome.transferred == outcome.tolerance_review_count == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][cell].value is None for cell in ("G17", "J17", "G22", "J22", "G23", "J23"))


@pytest.mark.parametrize("component,annotation", [(True, False), (False, True)])
def test_nominal_repeat_report_component_or_annotation_withholds_both_saved_cells(tmp_path, component, annotation):
    pdf = tmp_path / "repeat.pdf"
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=1)
    top = _header(canvas, 1, serial="SYN-001", units="mm")
    canvas.drawCentredString(75, 842 - top, "45")
    canvas.drawCentredString(101, 842 - top, "470")
    _text(canvas, top, ((116, "SYN_SLOT_SPAN"),))
    if component:
        _text(canvas, top, ((281, "Z"),))
    for right, value in ((340, "6.400"), (391, "+0.050"), (448, "6.4148"), (498, "+0.0148")):
        canvas.drawRightString(right, 842 - top, value)
    canvas.drawCentredString(101, 842 - top - 9.3, "87")
    _text(canvas, top + 9.3, ((116, "Distance Z"),))
    canvas.drawRightString(392, 842 - top - 9.3, "-0.000")
    if annotation:
        _text(canvas, top + 32, ((43, "#BUB_45"),))
        _text(canvas, top + 48, ((43, "PASS"),))
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 1 -")))
    canvas.showPage()
    canvas.save()
    report = parse_cmm(pdf)
    assert not report.issues

    def match_report_identity(workbook, _form):
        workbook["Metadata"]["A2"] = report.identities["drawing"]

    source = make_nominal_workbook(tmp_path / "job.xlsx", mutate=match_report_identity)
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == outcome.tolerance_review_count == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is book["AS9102 Form 3"]["J22"].value is None
        evidence, = [row for row in _review_rows(book) if str(row["Char No."]) == "45" and row["Source kind"] == "Machine record"]
        assert evidence["Status"] == "NEEDS_REVIEW"
        reason = "MULTI_COMPONENT_UNSUPPORTED" if component else "ANNOTATED_CHARACTERISTIC_REVIEW"
        assert reason in evidence["Reason"]
        assert evidence["Source value"] == "6.4148" and str(evidence["CMM line"]) == "470"
        if annotation:
            assert any(row["Status"] == "ANNOTATION" and row["Source value"] == "PASS" for row in _review_rows(book))


@pytest.mark.parametrize("family", ["diameter", "distance"])
def test_nominal_exact_sign_check_ignores_callers_decimal_context(family):
    nominal = "1234567890123456789012345678"
    form = Form3("Synthetic", "xl/worksheets/sheet1.xml", (
        Target("45", family.title(), nominal, "G22", "J22", None, False, "", False),
    ), {"drawing": "SYN-EXACT-001"}, "mm", (), (), "a" * 64)
    measurement = Measurement("45", "260", "4", family.title(), nominal, "+0.001", "-0.001",
                              nominal + ".0001", "", 1, (13, 14), "synthetic exact decimal", deviation="+.0001")
    report = ParsedReport("synthetic.pdf", "b" * 64, {"drawing": "SYN-EXACT-001"}, "mm", (measurement,))
    with localcontext() as context:
        context.prec = 3
        plan = plan_transfer(form, report)
        wrong = plan_transfer(form, replace(report, records=(replace(measurement, deviation="+.0002"),)))
    assert plan.writes == {"G22": nominal + ".0001", "J22": "CMM"}
    assert plan.metadata["tolerance_review"] == "1"
    _assert_warning(plan.review_rows[0])
    assert not wrong.writes
    assert "SIGN_UNVERIFIED" in wrong.review_rows[0]["Reason"]


def test_cli_desktop_and_workbook_keep_written_warning_separate_from_unresolved(tmp_path, capsys):
    source = make_nominal_workbook(tmp_path / "job.xlsx")
    pdf = make_nominal_pdf(tmp_path / "report.pdf", record_overrides={5: {"dim": "99"}})
    outcome = transfer(source, pdf, tmp_path / "desktop.xlsx")
    assert outcome.transferred == 3 and outcome.tolerance_review_count == 2
    assert outcome.review_count == 1 and outcome.unmatched_source_count == 1
    formatted = _format_outcome(outcome)
    assert "2 transferred with tolerance unverified" in formatted
    assert "3 transferred" in formatted
    assert "1 unresolved Form 3 target" in formatted and "1 unmatched CMM reading" in formatted
    assert "A&M review and sign-off required" in formatted
    status = main(["transfer", "--legacy-strict", "--form3", str(source), "--report", str(pdf),
                   "--output", str(tmp_path / "cli.xlsx")])
    printed = capsys.readouterr().out
    assert status == 0
    for text in ("3 transferred", "2 transferred with tolerance unverified", "1 unresolved Form 3 target", "1 unmatched CMM reading"):
        assert text in printed
    with closing(load_workbook(tmp_path / "cli.xlsx")) as book:
        assert book["AS9102 Form 3"]["G17"].value == "10.0042"
        assert book["AS9102 Form 3"]["G22"].value == "6.4148"
        assert sum(row["Status"] == "TRANSFERRED_REVIEW_REQUIRED" for row in _review_rows(book)) == 2


def test_nominal_demo_generates_both_layouts_and_changed_measurements(tmp_path):
    command = Path(__file__).resolve().parents[1] / "tools" / "generate_nominal_demo.py"
    subprocess.run([sys.executable, str(command), "--output-dir", str(tmp_path),
                    "--actual", "6.4210", "--diameter-actual", "10.0099"], check=True, capture_output=True, text=True)
    report = parse_cmm(tmp_path / "nominal.pdf")
    assert not report.issues
    for char, actual, deviation in (("12", "10.0099", "+0.0099"), ("45", "6.4210", "+0.0210")):
        record, = [record for record in report.records if record.dim_no == char]
        assert (record.actual, record.deviation) == (actual, deviation)
    for filename, sheet, dia, dist in (("nominal-candidate.xlsx", "AS9102 Form 3", "G17", "G22"),
                                        ("nominal-v512.xlsx", "Sheet1", "F17", "F22")):
        outcome = transfer(tmp_path / filename, tmp_path / "nominal.pdf", tmp_path / (filename + ".draft.xlsx"))
        assert outcome.transferred == outcome.tolerance_review_count == 2
        with closing(load_workbook(outcome.output_path)) as book:
            assert (book[sheet][dia].value, book[sheet][dist].value) == ("10.0099", "6.4210")
            _assert_warning(_evidence(book, "12"))
            _assert_warning(_evidence(book, "45"))
