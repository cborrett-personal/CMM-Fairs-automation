"""Bounded scalar spelling/qualifiers through the real transfer planner."""

from dataclasses import replace
from decimal import Decimal

import pytest

from am_cmm.models import Measurement, ParsedReport
from am_cmm.service import diameter_requirement, plain_nominal, plan_transfer
from am_cmm.workbook import Form3, Target


def _inputs(requirement, *, target_type="Diameter", source_type="Diameter", record_fields=None):
    target = Target("73", target_type, requirement, "G17", "J17", None, False, "", False,
                    requirement_evidence="raw requirement cell F17; font SyntheticFont")
    form = Form3("Synthetic", "xl/worksheets/sheet1.xml", (target,),
                 {"drawing": "SYN-TYP-001", "revision": "B", "serial": "SYN-004"},
                 "mm", (), (), "a" * 64)
    record = Measurement("73", "940", "6", source_type, "8.125", "+0.020", "-0.020",
                         "8.1290", "", 1, (15, 16), "synthetic scalar record",
                         element_name="SYN_FEATURE", deviation="+0.0040")
    if record_fields:
        record = replace(record, **record_fields)
    report = ParsedReport("synthetic-typ.pdf", "b" * 64, dict(form.identities), "mm", (record,))
    return form, report


def _plan(requirement, **kwargs):
    return plan_transfer(*_inputs(requirement, **kwargs))


@pytest.mark.parametrize("requirement", ["ø8.125 ±0.020", "ø8.125 +0.020/-0.020"])
def test_lowercase_diameter_symbol_uses_complete_tolerance_grammar(requirement):
    assert diameter_requirement(requirement) == (Decimal("8.125"), Decimal("-0.020"), Decimal("0.020"))


@pytest.mark.parametrize("requirement,nominal", [("ø8.125", "8.125"), ("ø.625", ".625")])
def test_lowercase_diameter_symbol_uses_plain_nominal_grammar(requirement, nominal):
    assert plain_nominal(requirement, "diameter") == Decimal(nominal)


@pytest.mark.parametrize("requirement,reason", [
    ("ø8.125", "TOLERANCE_NOT_VERIFIED"),
    ("ø8.125 ±0.020", "WITHIN_LIMITS"),
    ("ø8.125 +0.020/-0.020", "WITHIN_LIMITS"),
])
def test_lowercase_diameter_without_typ_retains_original_requirement_and_font(requirement, reason):
    plan = _plan(requirement)
    assert plan.writes == {"G17": "8.1290", "J17": "CMM"}
    row, = plan.review_rows
    assert row["Reason"] == reason
    assert row["FAIR requirement"] == requirement
    assert repr(requirement) in row["Validation"]
    assert "raw requirement cell F17; font SyntheticFont" in row["Validation"]


@pytest.mark.parametrize("symbol", ["ø", "Ø", "⌀", ""])
@pytest.mark.parametrize("suffix,reason", [
    (" TYP", "TOLERANCE_NOT_VERIFIED"),
    (" ±0.020 TYP", "WITHIN_LIMITS"),
    (" +0.020/-0.020 TYP", "WITHIN_LIMITS"),
])
def test_terminal_typ_diameter_preserves_actual_and_full_requirement_evidence(symbol, suffix, reason):
    requirement = f"  {symbol}8.125{suffix}  "
    plan = _plan(requirement)
    assert plan.writes == {"G17": "8.1290", "J17": "CMM"}
    row, = plan.review_rows
    assert row["Reason"] == reason
    assert row["Status"] == ("TRANSFERRED_REVIEW_REQUIRED" if reason == "TOLERANCE_NOT_VERIFIED" else "TRANSFERRED")
    assert row["FAIR requirement"] == requirement
    assert repr(requirement) in row["Validation"]
    assert "raw requirement cell F17; font SyntheticFont" in row["Validation"]
    assert row["Source column"] == "Actual"
    assert row["Source value"] == row["Value written"] == "8.1290"
    assert row["CMM Dim No."] == "73" and row["Element name"] == "SYN_FEATURE"
    assert plan.metadata["tolerance_review"] == ("1" if reason == "TOLERANCE_NOT_VERIFIED" else "0")


@pytest.mark.parametrize("target_type", ["Radius", "Radii", " rAdIi "])
@pytest.mark.parametrize("suffix,reason", [
    (" TYP", "TOLERANCE_NOT_VERIFIED"),
    (" ±0.020 TYP", "WITHIN_LIMITS"),
    (" +0.020/-0.020 TYP", "WITHIN_LIMITS"),
])
def test_terminal_typ_radius_keeps_tolerance_and_sign_evidence(target_type, suffix, reason):
    requirement = "R8.125" + suffix
    plan = _plan(requirement, target_type=target_type, source_type="Radius")
    assert plan.writes == {"G17": "8.1290", "J17": "CMM"}
    row, = plan.review_rows
    assert row["Reason"] == reason
    assert repr(requirement) in row["Validation"]
    assert "SIGN_VERIFIED" in row["Validation"]
    if reason == "TOLERANCE_NOT_VERIFIED":
        assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
        assert "no FAIR conformity assessment" in row["Validation"]
        assert "WITHIN_LIMITS" not in row["Validation"]
        assert plan.metadata["tolerance_review"] == "1"


@pytest.mark.parametrize("requirement", [
    "", " ", "TYP", " TYP", "ø TYP", "ø8.125 ± TYP", "ø8.125 +0.020 TYP",
    "ø8.125 ±-0.020 TYP", "ø8.125 +0.020/ TYP", "ø8.125e0 TYP", "ø0 TYP", "ø-8.125 TYP",
    "ø8.125TYP", "TYP ø8.125", "ø8.125 TYP ±0.020", "ø8.125 TYP TYP",
    "ø8.125 TYP TYP TYP", "ø8.125 TYPICAL", "ø8.125 ATYP", "ø8.125 TYP extra",
    "ø8.125 MAX TYP", "ø8.125 TYP MAX", "ø8.125 typ", "ø8.125 Typ", "ø8.125 (TYP)",
    "ø8.125 TYP.", "2X ø8.125 TYP", "øø8.125 TYP", "O8.125 TYP", "⌀ø8.125 TYP",
])
def test_diameter_does_not_strip_unknown_embedded_repeated_or_malformed_qualifiers(requirement):
    plan = _plan(requirement)
    assert not plan.writes
    row, = plan.review_rows
    assert "UNSUPPORTED_REQUIREMENT" in row["Reason"]
    assert row["FAIR requirement"] == requirement
    assert row["Source value"] == "8.1290"


@pytest.mark.parametrize("target_type,source_type,requirement,reason", [
    ("Distance", "Distance", "8.125 TYP", "UNSUPPORTED_REQUIREMENT"),
    ("Distance Y", "Distance Y", "8.125 ±0.020 TYP", "UNSUPPORTED_REQUIREMENT"),
    ("Distance", "Distance", "ø8.125", "UNSUPPORTED_REQUIREMENT"),
    ("Radius", "Radius", "ø8.125 TYP", "UNSUPPORTED_REQUIREMENT"),
    ("Diameter", "Diameter", "R8.125 TYP", "UNSUPPORTED_REQUIREMENT"),
    ("Spherical Radius", "Radius", "R8.125 TYP", "TYPE_CONFLICT_OR_UNSUPPORTED"),
    ("Radius", "Diameter", "R8.125 TYP", "TYPE_CONFLICT_OR_UNSUPPORTED"),
    ("Diameter", "Radius", "ø8.125 TYP", "TYPE_CONFLICT_OR_UNSUPPORTED"),
    ("Diameter TYP", "Diameter", "ø8.125 TYP", "TYPE_CONFLICT_OR_UNSUPPORTED"),
])
def test_typ_and_lowercase_diameter_do_not_relax_type_or_distance_grammar(target_type, source_type, requirement, reason):
    plan = _plan(requirement, target_type=target_type, source_type=source_type)
    assert not plan.writes
    assert reason in plan.review_rows[0]["Reason"]


@pytest.mark.parametrize("target_type,source_type,requirement", [
    ("Diameter", "Diameter", "ø8.125 ±0.020 TYP"),
    ("Radius", "Radius", "R8.125 ±0.020 TYP"),
])
@pytest.mark.parametrize("record_fields,reason", [
    ({"nominal": "8.126"}, "NOMINAL_CONFLICT"),
    ({"upper": "+0.021"}, "TOLERANCE_CONFLICT"),
    ({"lower": "-0.021"}, "TOLERANCE_CONFLICT"),
    ({"actual": "", "error": "8.1290"}, "ACTUAL_MISSING_OR_INVALID"),
    ({"axis": "Y"}, "MULTI_COMPONENT_UNSUPPORTED"),
])
def test_typ_keeps_nominal_tolerance_actual_and_scalar_gates(target_type, source_type, requirement, record_fields, reason):
    plan = _plan(requirement, target_type=target_type, source_type=source_type, record_fields=record_fields)
    assert not plan.writes
    assert reason in plan.review_rows[0]["Reason"]


@pytest.mark.parametrize("target_type,source_type,requirement", [
    ("Diameter", "Diameter", "ø8.125 TYP"),
    ("Radius", "Radius", "R8.125 TYP"),
    ("Radii", "Radius", "R8.125 ±0.020 TYP"),
])
@pytest.mark.parametrize("record_fields", [
    {"actual": "-0.0000", "deviation": "-8.1250"},
    {"actual": "-8.1290", "deviation": "-16.2540"},
    {"deviation": "+0.0041"}, {"deviation": ""},
])
def test_typ_keeps_existing_nonnegative_exact_deviation_proof(target_type, source_type, requirement, record_fields):
    plan = _plan(requirement, target_type=target_type, source_type=source_type, record_fields=record_fields)
    assert not plan.writes
    assert "SIGN_UNVERIFIED" in plan.review_rows[0]["Reason"]


@pytest.mark.parametrize("identities,units,reason", [
    ({"drawing": "SYN-TYP-OTHER"}, "mm", "IDENTITY_CONFLICT"),
    ({"drawing": "SYN-TYP-001"}, "in", "UNIT_CONFLICT_OR_UNSUPPORTED"),
    ({"drawing": "SYN-TYP-001"}, "", "UNITS_UNVERIFIED"),
])
def test_typ_keeps_document_identity_and_unit_blocks(identities, units, reason):
    form, report = _inputs("ø8.125 ±0.020 TYP")
    plan = plan_transfer(form, replace(report, identities=identities, units=units))
    assert not plan.writes
    assert plan.review_rows[0]["Status"] == "BLOCKED"
    assert reason in plan.review_rows[0]["Reason"]


def test_typ_does_not_assign_a_parent_reading_to_suffix_targets():
    form, report = _inputs("ø8.125 TYP")
    first = replace(form.targets[0], char_no="73A")
    second = replace(first, char_no="73B", results_cell="G18", tooling_cell="J18")
    plan = plan_transfer(replace(form, targets=(first, second)), report)
    assert not plan.writes
    assert plan.metadata["instance_mapping_review"] == "1"
    assert all("INSTANCE_MAPPING_UNVERIFIED" in row["Reason"] for row in plan.review_rows)


def test_typ_does_not_collapse_repeated_source_readings():
    form, report = _inputs("ø8.125 TYP")
    plan = plan_transfer(form, replace(report, records=(report.records[0], replace(report.records[0]))))
    assert not plan.writes
    assert len(plan.review_rows) == 2
    assert all("AMBIGUOUS_DIM_NUMBER" in row["Reason"] for row in plan.review_rows)


def test_typ_does_not_add_a_deviation_proof_gate_to_fully_toleranced_diameter():
    plan = _plan("ø8.125 ±0.020 TYP", record_fields={"actual": "8.1490", "deviation": ""})
    assert plan.writes == {"G17": "8.1490", "J17": "CMM"}
    assert plan.review_rows[0]["Reason"] == "OUT_OF_TOLERANCE"
    assert plan.metadata["oot"] == "1"
