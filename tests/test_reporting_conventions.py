"""Synthetic, explicitly opted-in report conventions never imply FAIR approval."""

from contextlib import closing
from dataclasses import replace
from decimal import localcontext
from hashlib import sha256

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.parser import parse_cmm
from am_cmm.quality import QualityDecision
from am_cmm.service import plan_transfer, transfer
from am_cmm.workbook import read_form3, write_draft
from tools.generate_fixtures import make_pdf, make_workbook
from tools.generate_template_demo import _header, _text


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _decision(source, pdf, **options):
    return QualityDecision(
        _digest(source), _digest(pdf), "SYN-TEST-ONLY-REPORTING-CONVENTION",
        purpose="test-only", **options,
    )


def _inputs(tmp_path, *, kind="Distance", requirement="6.400 +0.050/-0.020", fields=None):
    def edit(_book, form):
        form["E17"], form["F17"] = kind, requirement
        for row in range(18, 22):
            form[f"C{row}"] = None

    source = make_workbook(tmp_path / "job.xlsx", mutate=edit)
    record = {
        "nominal": "6.400", "actual": "6.4148", "deviation": "+0.0148",
        "upper": "+0.050", "lower": "-0.020", "characteristic": kind,
    }
    record.update(fields or {})
    pdf = make_pdf(tmp_path / "report.pdf", record_overrides={0: record})
    assert not parse_cmm(pdf).issues
    return source, pdf


def _rows(book):
    sheet = book.worksheets[-1]
    headers = [cell.value for cell in sheet[8]]
    return [dict(zip(headers, values, strict=True))
            for values in sheet.iter_rows(min_row=9, values_only=True) if values[0]]


def _run(source, pdf, tmp_path, decision=None):
    digests = (_digest(source), _digest(pdf))
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx", quality_decision=decision)
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        values = (form["G17"].value, form["J17"].value, form["G17"].data_type)
        rows = _rows(book)
        row, = [r for r in rows if str(r["Char No."]) == "12"]
    assert (_digest(source), _digest(pdf)) == digests
    return outcome, values, row


def _component_inputs(tmp_path, kind, actual="13.1250", nominal="0.0000", detail_nominal="-2.6000"):
    def edit(_book, form):
        form["B3"], form["B5"] = "SYN-DWG-482", "SYN-SN-614"
        form["E17"], form["F17"] = kind, "0.025 A"
        for row in range(18, 22):
            form[f"C{row}"] = None
    source = make_workbook(tmp_path / "job.xlsx", mutate=edit)
    pdf = tmp_path / "report.pdf"
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=True)
    top = _header(canvas, 1, serial="SYN-SN-614", units="mm")
    _text(canvas, top, ((68, "12"), (93, "321"), (116, "SYN_COMPONENT"), (281, "Z")))
    _text(canvas, top + 9.3, ((93, "52"), (116, kind), (281, "X")))
    for offset, values in ((0, ((340, nominal), (391, "0.0250"), (448, actual), (498, "0.0017"))),
                           (9.3, ((340, detail_nominal), (392, "0.0000"), (448, "-2.58940"), (498, "0.0000")))):
        for right, value in values:
            canvas.drawRightString(right, 842 - top - offset, value)
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 1 -")))
    canvas.save()
    parsed = parse_cmm(pdf)
    assert not parsed.issues and len(parsed.records) == 1 and not parsed.records[0].is_scalar
    return source, pdf


_NEGATIVE_DISTANCE = {
    "nominal": "-6.400", "actual": "-6.4148", "deviation": "-0.0148",
    "upper": "+0.020", "lower": "-0.050",
}


def test_default_preserves_signed_distance_by_withholding_unsigned_destination(tmp_path):
    source, pdf = _inputs(tmp_path, fields=_NEGATIVE_DISTANCE)
    outcome, values, row = _run(source, pdf, tmp_path)
    assert not outcome.blocked
    assert values[:2] == (None, None)
    assert row["Source value"] == "-6.4148"
    assert row["Value written"] in (None, "")
    assert not outcome.test_only


def test_magnitude_requires_explicit_test_record_and_keeps_signed_source_evidence(tmp_path):
    source, pdf = _inputs(tmp_path, fields=_NEGATIVE_DISTANCE)
    decision = _decision(source, pdf, distance_reporting="magnitude")
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert not outcome.blocked and outcome.test_only
    assert outcome.transferred == 1 and outcome.validation_review_count == 1
    assert values == ("6.4148", "CMM", "s")
    assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
    assert row["Source column"] == "Actual"
    assert row["Source value"] == row["Source Actual"] == "-6.4148"
    assert row["Source Deviation"] == "-0.0148"
    assert row["Value written"] == "6.4148"
    assert "MAGNITUDE" in row["Validation"] and "TEST_ONLY" in row["Validation"]
    plan = plan_transfer(read_form3(source), parse_cmm(pdf), quality_decision=decision)
    assert plan.metadata["status"] == "TEST_ONLY"
    assert plan.metadata["identity"] == "TEST_ONLY_ASSUMPTIONS"
    assert plan.metadata["test_only"] == "true"


def test_reimport_keeps_test_only_warning_without_authorizing_new_conventions(tmp_path):
    source, pdf = _inputs(tmp_path, fields=_NEGATIVE_DISTANCE)
    first = transfer(source, pdf, tmp_path / "first.xlsx",
                     quality_decision=_decision(source, pdf, distance_reporting="magnitude"))
    second = transfer(first.output_path, pdf, tmp_path / "second.xlsx")
    assert second.test_only and second.kept_existing == 1 and second.transferred == 0
    assert "TEST ONLY" in second.messages[0]
    with closing(load_workbook(second.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value == "6.4148"
        assert "TEST ONLY" in book.worksheets[-1]["A1"].value
        assert any("INHERITED_TEST_ONLY" in str(value) for row in book.worksheets[-1] for cell in row
                   if (value := cell.value) is not None)


@pytest.mark.parametrize("actual,deviation,expected_out", [
    ("-6.4500", "-0.0500", 0), ("-6.4501", "-0.0501", 1),
    ("-6.3800", "+0.0200", 0), ("-6.3799", "+0.0201", 1),
])
def test_magnitude_reverses_asymmetric_offsets_and_effective_deviation(
    tmp_path, actual, deviation, expected_out
):
    source, pdf = _inputs(tmp_path, fields={**_NEGATIVE_DISTANCE, "actual": actual, "deviation": deviation})
    outcome, values, row = _run(source, pdf, tmp_path, _decision(source, pdf, distance_reporting="magnitude"))
    assert values[0] == actual[1:]
    assert outcome.out_of_tolerance == expected_out
    assert ("OUT_OF_TOLERANCE" if expected_out else "WITHIN_LIMITS") in row["Validation"]


@pytest.mark.parametrize("fields", [
    {"nominal": "-6.401", "deviation": "-0.0138"},
    {"actual": "+6.4148", "deviation": "+12.8148"},
    {"nominal": "+6.400", "deviation": "-12.8148"},
    {"actual": "-0.0000", "deviation": "+6.4000"},
    {"deviation": "-0.0149"}, {"deviation": ""},
    {"lower": "-0.020", "upper": "+0.050"},
    {"actual": "", "error": "0.0000"},
])
def test_magnitude_does_not_hide_nominal_sign_arithmetic_or_tolerance_conflicts(tmp_path, fields):
    source, pdf = _inputs(tmp_path, fields={**_NEGATIVE_DISTANCE, **fields})
    outcome, values, row = _run(source, pdf, tmp_path, _decision(source, pdf, distance_reporting="magnitude"))
    assert not outcome.blocked and outcome.transferred == 0
    assert values[:2] == (None, None)
    assert row["Status"] == "NEEDS_REVIEW" and row["Value written"] in (None, "")


def test_nominal_only_magnitude_counts_one_review_even_with_multiple_pending_validations(tmp_path):
    source, pdf = _inputs(tmp_path, requirement="6.400", fields=_NEGATIVE_DISTANCE)
    outcome, values, row = _run(source, pdf, tmp_path, _decision(source, pdf, distance_reporting="magnitude"))
    assert values[0] == "6.4148"
    assert outcome.tolerance_review_count == outcome.validation_review_count == 1
    assert "TOLERANCE_NOT_VERIFIED" in row["Validation"]


@pytest.mark.parametrize("kind,requirement", [
    ("Diameter", "Ø6.400 ±0.050"), ("Radius", "R6.400 ±0.050"),
    ("Position", "0.050 A"), ("Concentricity", "0.050 A"),
])
def test_distance_magnitude_never_converts_other_measurement_families(tmp_path, kind, requirement):
    source, pdf = _inputs(tmp_path, kind=kind, requirement=requirement, fields={
        **_NEGATIVE_DISTANCE, "upper": "+0.050", "lower": "-0.050",
    })
    outcome, values, _row = _run(source, pdf, tmp_path, _decision(source, pdf, distance_reporting="magnitude"))
    assert outcome.transferred == 0 and values[:2] == (None, None)


@pytest.mark.parametrize("kind", ["Parallelism", "Perpendicularity"])
@pytest.mark.parametrize("fields,column,written", [
    ({"actual": "0.0012", "deviation": "0.0013", "error": "0.0014"}, "Actual", "0.0012"),
    ({"actual": "", "deviation": "0.0013", "error": "0.0014"}, "Deviation", "0.0013"),
    ({"actual": "", "deviation": "", "error": "0.0000"}, "Error", "0.0000"),
    ({"actual": "-0.0000", "deviation": "0.0013", "error": "0.0014"}, "Actual", "-0.0000"),
])
def test_opted_in_form_result_uses_first_present_metric_and_traces_printed_column(
    tmp_path, kind, fields, column, written
):
    source, pdf = _inputs(tmp_path, kind=kind, requirement="0.025 A", fields={"nominal": "0.000", **fields})
    decision = _decision(source, pdf, form_result_fallbacks=(kind.casefold(),))
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert values == (written, "CMM", "s") and outcome.test_only
    assert outcome.transferred == outcome.validation_review_count == 1
    assert outcome.out_of_tolerance == 0
    assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
    assert row["Source column"] == column and row["Source value"] == row["Value written"] == written
    assert row["Source Actual"] == (fields["actual"] or None)
    assert row["Source Deviation"] == (fields["deviation"] or None)
    assert row["Source Error"] == fields["error"]
    assert row["FAIR requirement"] == "0.025 A"
    assert "REQUIREMENT_VALIDATION_PENDING" in row["Validation"]
    assert "WITHIN_LIMITS" not in row["Validation"]


@pytest.mark.parametrize("invalid", ["-0.0001", "NaN", "nonsense"])
def test_invalid_present_form_actual_is_held_without_trying_later_columns(tmp_path, invalid):
    source, pdf = _inputs(tmp_path, kind="Parallelism", requirement="0.025 A", fields={"nominal": "0.000"})
    report = parse_cmm(pdf)
    rec = replace(report.records[0], actual=invalid, deviation="0.0013", error="0.0014")
    report = replace(report, records=(rec,))
    plan = plan_transfer(read_form3(source), report,
                         quality_decision=_decision(source, pdf, form_result_fallbacks=("parallelism",)))
    assert not plan.writes
    row, = [r for r in plan.review_rows if r["Char No."] == "12"]
    assert row["Source column"] == "Actual" and row["Source value"] == invalid
    assert row["Status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("kind", ["Parallelism", "Perpendicularity", "Position", "Concentricity"])
def test_geometry_remains_held_without_its_explicit_reporting_opt_in(tmp_path, kind):
    source, pdf = _inputs(tmp_path, kind=kind, requirement="0.025 A", fields={
        "nominal": "0.000", "actual": "0.0012", "deviation": "0.0013", "error": "0.0014",
    })
    outcome, values, _row = _run(source, pdf, tmp_path)
    assert outcome.transferred == 0 and values[:2] == (None, None)


@pytest.mark.parametrize("kind,actual,nominal,detail_nominal", [
    ("Position", "13.1250", "0.0000", "-2.6000"),
    ("Concentricity", "0.0039", "0.0000", "0.0000"),
])
def test_historical_deviation_is_explicit_and_preserves_original_component_evidence(
    tmp_path, kind, actual, nominal, detail_nominal
):
    source, pdf = _component_inputs(tmp_path, kind, actual, nominal, detail_nominal)
    decision = _decision(source, pdf, historical_metric_columns=(("position", "Deviation"), ("concentricity", "Deviation")))
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert values == ("0.0017", "CMM", "s") and outcome.validation_review_count == 1
    assert row["Source column"] == "Deviation" and row["Source value"] == row["Value written"] == "0.0017"
    assert row["Source Actual"] == actual and row["Source Error"] == "0.0000"
    assert row["Axis"] == "Z" and row["Detail axis"] == "X"
    assert row["Detail nominal"] == detail_nominal and row["Detail Actual"] == "-2.58940"
    assert "HISTORICAL" in row["Validation"] and "REQUIREMENT_VALIDATION_PENDING" in row["Validation"]
    assert "LEGACY_RULE_CONFLICT" in row["Validation"]


@pytest.mark.parametrize("kind", ["Parallelism", "Perpendicularity"])
def test_form_controls_cannot_copy_coordinate_actual_as_scalar_metric(tmp_path, kind):
    source, pdf = _component_inputs(tmp_path, kind)
    outcome, values, row = _run(source, pdf, tmp_path, _decision(source, pdf, form_result_fallbacks=(kind.lower(),)))
    assert outcome.transferred == 0 and values[:2] == (None, None)
    assert "MULTI_COMPONENT_UNSUPPORTED" in row["Reason"]


@pytest.mark.parametrize("kind", ["Parallelism", "Perpendicularity", "Position", "Concentricity"])
def test_geometry_equality_relationship_is_not_bypassed_by_metric_opt_in(tmp_path, kind):
    source, pdf = _inputs(tmp_path, kind=kind, requirement="SAME AS = 13")
    decision = _decision(source, pdf, form_result_fallbacks=("parallelism", "perpendicularity"),
                         historical_metric_columns=(("position", "Deviation"), ("concentricity", "Deviation")))
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert outcome.transferred == 0 and values[:2] == (None, None)
    assert "EQUALITY_RELATIONSHIP_UNVERIFIED" in row["Reason"]


def test_group_records_are_associated_without_ordinal_assignment_or_orphan_counts(tmp_path):
    def edit(_book, form):
        for row, key in zip(range(17, 21), ("3A", "3B", "3C", "3D"), strict=True):
            form[f"C{row}"], form[f"E{row}"], form[f"F{row}"] = key, "Position", "0.025 A"
            form[f"G{row}"], form[f"J{row}"] = None, None
        form["C21"] = None

    source = make_workbook(tmp_path / "job.xlsx", mutate=edit)
    overrides = {index: {"dim": "3", "element_name": f"POINT_{index}", "characteristic": "Position"}
                 for index in range(4)}
    overrides.update({4: {"dim": "5"}, 5: {"dim": "6"}})
    pdf = make_pdf(tmp_path / "report.pdf", record_overrides=overrides)
    decision = _decision(source, pdf, historical_metric_columns=(("position", "Deviation"),))
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx", quality_decision=decision)
    assert outcome.transferred == 0 and outcome.review_count == 4
    assert outcome.instance_mapping_review_count == 4 and outcome.unmatched_source_count == 2
    with closing(load_workbook(outcome.output_path)) as book:
        form, rows = book["AS9102 Form 3"], _rows(book)
        assert all(form[f"{column}{row}"].value is None for row in range(17, 21) for column in ("G", "J"))
    group = [r for r in rows if str(r["Char No."]) == "3"]
    assert len(group) == 4 and {str(r["Source record"]) for r in group} == {"1", "2", "3", "4"}
    assert all(r["Status"] == "INSTANCE_MAPPING_UNVERIFIED" and not r["Destination"] for r in group)
    assert all(all(key in r["Candidate targets"] for key in ("3A", "3B", "3C", "3D")) for r in group)
    assert all("NO_FORM3_DESTINATION" not in r["Reason"] for r in group)
    for key in ("3A", "3B", "3C", "3D"):
        target, = [r for r in rows if r["Char No."] == key]
        assert "INSTANCE_MAPPING_UNVERIFIED" in target["Reason"]
        assert all(str(index) in target["Reason"] for index in range(1, 5))
    orphan, = [r for r in rows if str(r["Char No."]) == "5"]
    assert "NO_FORM3_DESTINATION" in orphan["Reason"]


@pytest.mark.parametrize("name,pending", [("SYN_ALONG_THE_GROOVE", False), ("ALONG THE GROOVE NO. 2", False), ("OPAQUE_FEATURE", True)])
@pytest.mark.parametrize("separator", [" ", " \n", "\n", "\t"])
def test_literal_along_groove_qualifier_preserves_requirement_and_scope_validation(tmp_path, name, pending, separator):
    requirement = "6.400 +0.050/-0.020" + separator + "ALONG THE GROOVE"
    source, pdf = _inputs(tmp_path, requirement=requirement, fields={"element_name": name})
    outcome, values, row = _run(source, pdf, tmp_path)
    assert values[0] == "6.4148" and outcome.transferred == 1
    assert row["FAIR requirement"] == requirement and repr(requirement) in row["Validation"]
    if pending:
        assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
        assert "FEATURE_SCOPE_VALIDATION_PENDING" in row["Validation"]
        assert "WITHIN_LIMITS" not in row["Validation"]
        assert outcome.validation_review_count == 1
    else:
        assert "FEATURE_SCOPE_VERIFIED" in row["Validation"]


@pytest.mark.parametrize("requirement,name", [
    ("6.400 +0.050/-0.020 ALONG THE GROOVE", "SYN_ACROSS_THE_GROOVE"),
    ("6.400 +0.050/-0.020 ALONG THE GROOVE", "NOT_ALONG_THE_GROOVE"),
    ("6.400 +0.050/-0.020 ALONG THE GROOVE", "WITHOUT_GROOVE"),
    ("6.400 +0.050/-0.020 ALONG THE GROOVE REF", "SYN_ALONG_THE_GROOVE"),
    ("6.400 +0.050/-0.020 (ALONG THE GROOVE)", "SYN_ALONG_THE_GROOVE"),
    ("6.400 +0.050/-0.020 BASIC", "SYN_ALONG_THE_GROOVE"),
    ("=6.400 +0.050/-0.020 ALONG THE GROOVE", "SYN_ALONG_THE_GROOVE"),
])
def test_scope_conflicts_or_unrecognized_requirement_annotations_withhold(tmp_path, requirement, name):
    source, pdf = _inputs(tmp_path, requirement=requirement, fields={"element_name": name})
    outcome, values, row = _run(source, pdf, tmp_path)
    assert outcome.transferred == 0 and values[:2] == (None, None)
    assert row["Status"] == "NEEDS_REVIEW"


def test_magnitude_offset_reversal_keeps_all_digits_under_small_decimal_context(tmp_path):
    source, pdf = _inputs(tmp_path, requirement="6.400 +0.050/-0.02000000000000000000000000001",
                          fields=_NEGATIVE_DISTANCE)
    with localcontext() as context:
        context.prec = 3
        outcome, values, row = _run(source, pdf, tmp_path, _decision(source, pdf, distance_reporting="magnitude"))
    assert outcome.transferred == 0 and values[:2] == (None, None)
    assert "TOLERANCE_CONFLICT" in row["Reason"]


@pytest.mark.parametrize("kind,requirement", [
    ("Diameter", "(Ø6.400)"), ("Distance", "(6.400)"), ("Radius", "(R6.400)"),
])
@pytest.mark.parametrize("enabled", [False, True])
def test_parenthesized_reference_nominal_requires_explicit_test_record(tmp_path, kind, requirement, enabled):
    source, pdf = _inputs(tmp_path, kind=kind, requirement=requirement)
    decision = _decision(source, pdf, reference_nominals=True) if enabled else None
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert values[:2] == (("6.4148", "CMM") if enabled else (None, None))
    if enabled:
        assert outcome.test_only and outcome.validation_review_count == outcome.tolerance_review_count == 1
        assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
        assert "REFERENCE" in row["Validation"] and "TOLERANCE_NOT_VERIFIED" in row["Validation"]
        assert "WITHIN_LIMITS" not in row["Validation"]
        assert row["FAIR requirement"] == requirement


@pytest.mark.parametrize("requirement", ["((6.400))", "(6.400) REF", "(6.400 ±0.050)", "(=6.400)", "(6.400 BASIC)"])
def test_reference_opt_in_never_strips_nested_annotated_or_toleranced_requirements(tmp_path, requirement):
    source, pdf = _inputs(tmp_path, requirement=requirement)
    outcome, values, _row = _run(source, pdf, tmp_path, _decision(source, pdf, reference_nominals=True))
    assert outcome.transferred == 0 and values[:2] == (None, None)


@pytest.mark.parametrize("magnitude", [False, True])
def test_reference_distance_and_magnitude_each_require_their_own_opt_in(tmp_path, magnitude):
    source, pdf = _inputs(tmp_path, requirement="(6.400)", fields=_NEGATIVE_DISTANCE)
    decision = _decision(source, pdf, reference_nominals=True,
                         distance_reporting="magnitude" if magnitude else "preserve")
    outcome, values, row = _run(source, pdf, tmp_path, decision)
    assert values[:2] == (("6.4148", "CMM") if magnitude else (None, None))
    if magnitude:
        assert outcome.validation_review_count == outcome.tolerance_review_count == 1
        assert row["Source value"] == "-6.4148" and row["Value written"] == "6.4148"
        assert "REFERENCE" in row["Validation"] and "MAGNITUDE" in row["Validation"]
