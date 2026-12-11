"""Explicit Dim/name ownership is independent of report order and element reuse."""

from contextlib import closing
from dataclasses import replace
from decimal import localcontext

from openpyxl import load_workbook
import pytest

from am_cmm.parser import parse_cmm
from am_cmm.service import plan_transfer, transfer
from am_cmm.workbook import read_form3, write_draft
from tools.generate_fixtures import make_pdf, make_workbook


def _rows(book, char):
    sheet = book.worksheets[-1]
    headers = [cell.value for cell in sheet[8]]
    return [dict(zip(headers, values, strict=True))
            for values in sheet.iter_rows(min_row=9, values_only=True)
            if str(values[1]).casefold() == char.casefold()]


def _run_ownership(tmp_path, *, keys=("7A", "7B"), records=None, requirements=("Ø10.000", "Ø10.000"),
                   results=(None, None), tooling=(None, None)):
    def edit(_book, form):
        for row, key, requirement, result, tool in zip((17, 18), keys, requirements, results, tooling, strict=True):
            form[f"C{row}"] = key
            form[f"F{row}"] = requirement
            form[f"G{row}"], form[f"J{row}"] = result, tool

    source = make_workbook(tmp_path / "job.xlsx", mutate=edit)
    values = {
        0: {"dim": "7", "element_name": "7A"},
        1: {"dim": "7", "element_name": "7B", "nominal": "10.000", "actual": "10.0060",
            "deviation": "+0.0060", "element": "2"},
        2: {"dim": "99"},
    }
    for index, fields in (records or {}).items():
        values.setdefault(index, {}).update(fields)
    pdf = make_pdf(tmp_path / "report.pdf", record_overrides=values)
    return transfer(source, pdf, tmp_path / "draft.xlsx")


@pytest.mark.parametrize("swap", [False, True])
def test_full_source_name_and_dim_explicitly_authorize_suffixes_in_any_order(tmp_path, swap):
    records = {0: {"element_name": "7b"}, 1: {"element_name": "7a"}} if swap else None
    outcome = _run_ownership(tmp_path, records=records)
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 2
    assert outcome.review_count == 0
    assert outcome.unmatched_source_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert form["G17"].value == ("10.0060" if swap else "10.0042")
        assert form["G18"].value == ("10.0042" if swap else "10.0060")
        assert form["J17"].value == form["J18"].value == "CMM"
        for char, name, line in (("7A", "7a" if swap else "7A", "110" if swap else "100"),
                                 ("7B", "7b" if swap else "7B", "100" if swap else "110")):
            row, = _rows(book, char)
            assert row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"
            assert str(row["CMM line"]) == line
            assert "source Dim 7" in row["Validation"]
            assert f"element name {name!r}" in row["Validation"]
            assert str(row["CMM Dim No."]) == "7" and row["Element name"] == name
            assert str(row["Source record"]) == ("1" if line == "100" else "2")


def test_independent_exact_dims_can_reuse_element_and_characteristic(tmp_path):
    outcome = _run_ownership(tmp_path, keys=("12", "13"), records={
        0: {"dim": "12", "element": "1"},
        1: {"dim": "13", "element": "1"},
    })
    assert outcome.transferred == 2
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value == "10.0042"
        assert book["AS9102 Form 3"]["G18"].value == "10.0060"


@pytest.mark.parametrize("fields", [
    {"element_name": "7_1"}, {"element_name": "X7A"}, {"element_name": "7AX"},
    {"element_name": "7A_note"}, {"element_name": "17A"},
    {"dim": "8"}, {"dim": "07"}, {"dim": ""},
])
def test_suffix_requires_complete_name_and_exact_printed_numeric_base(tmp_path, fields):
    outcome = _run_ownership(tmp_path, records={0: fields})
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 1
    family_associated = "element_name" in fields
    assert outcome.unmatched_source_count == (1 if family_associated else 2)
    assert outcome.instance_mapping_review_count == (1 if family_associated else 0)
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is book["AS9102 Form 3"]["J17"].value is None
        assert book["AS9102 Form 3"]["G18"].value == "10.0060"
        row, = _rows(book, "7A")
        assert ("INSTANCE_MAPPING_UNVERIFIED" if family_associated else "NO_CMM_RECORD") in row["Reason"]


@pytest.mark.parametrize("requirement,reason", [
    ("Ø10.000 +0.011/-0.000", "TOLERANCE_CONFLICT"),
    ("Ø10.001", "NOMINAL_CONFLICT"),
    ("2X Ø10.000", "UNSUPPORTED_REQUIREMENT"),
])
def test_associated_suffix_is_held_with_source_trace_when_requirement_fails(tmp_path, requirement, reason):
    outcome = _run_ownership(tmp_path, requirements=(requirement, "Ø10.000"))
    assert outcome.transferred == 1
    assert outcome.review_count == 1
    assert outcome.unmatched_source_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is book["AS9102 Form 3"]["J17"].value is None
        row, = _rows(book, "7A")
        assert reason in row["Reason"]
        assert "source Dim 7" in row["Validation"] and "element name '7A'" in row["Validation"]
        assert row["Source value"] == "10.0042" and str(row["CMM line"]) == "100"
        assert str(row["CMM Dim No."]) == "7" and row["Element name"] == "7A"
        assert str(row["Source record"]) == "1"


def test_independent_dim_cannot_borrow_other_record_tolerance(tmp_path):
    outcome = _run_ownership(tmp_path, keys=("12", "13"),
                             requirements=("Ø10.000 +0.010/-0.000", "Ø10.000 +0.010/-0.000"), records={
        0: {"dim": "12", "element": "1"},
        1: {"dim": "13", "element": "1", "upper": "+0.011", "lower": "-0.000"},
    })
    assert outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value == "10.0042"
        assert book["AS9102 Form 3"]["G18"].value is book["AS9102 Form 3"]["J18"].value is None
        row, = _rows(book, "13")
        assert "TOLERANCE_CONFLICT" in row["Reason"]


@pytest.mark.parametrize("characteristic", ["Diameter", "diameter"])
def test_repeated_element_within_dim_holds_even_distinct_full_suffix_names(tmp_path, characteristic):
    outcome = _run_ownership(tmp_path, records={1: {"element": "1", "characteristic": characteristic}})
    assert outcome.transferred == 0
    assert outcome.review_count == 2
    assert outcome.unmatched_source_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][cell].value is None for cell in ("G17", "J17", "G18", "J18"))
        for char in ("7A", "7B"):
            row, = _rows(book, char)
            assert "REPEATED_ELEMENT" in row["Reason"]


def test_duplicate_complete_source_name_does_not_select_by_order(tmp_path):
    outcome = _run_ownership(tmp_path, records={1: {"element_name": "7A"}})
    assert outcome.transferred == 0
    assert outcome.review_count == 2
    assert outcome.unmatched_source_count == 1
    with closing(load_workbook(outcome.output_path)) as book:
        rows = _rows(book, "7A")
        assert len(rows) == 2
        assert {str(row["CMM line"]) for row in rows} == {"100", "110"}
        assert all("AMBIGUOUS_DIM_NUMBER" in row["Reason"] for row in rows)


@pytest.mark.parametrize("result", [None, "prior inspection"])
def test_one_source_record_cannot_authorize_raw_and_suffixed_target_destinations(tmp_path, result):
    outcome = _run_ownership(tmp_path, keys=("7", "7A"), results=(result, None),
                             records={1: {"dim": "99"}})
    assert outcome.transferred == 0
    assert outcome.unmatched_source_count == 2
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value == result
        assert book["AS9102 Form 3"]["G18"].value is book["AS9102 Form 3"]["J18"].value is None
        row, = _rows(book, "7A")
        assert "SOURCE_OWNERSHIP_CONFLICT" in row["Reason"]
        assert row["Source value"] == "10.0042"
        if result is None:
            row, = _rows(book, "7")
            assert "SOURCE_OWNERSHIP_CONFLICT" in row["Reason"]


def test_duplicate_target_keys_remain_blocked_even_with_exact_source_names(tmp_path):
    outcome = _run_ownership(tmp_path, keys=("7A", "7A"))
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][cell].value is None for cell in ("G17", "J17", "G18", "J18"))
        assert any("DUPLICATE_CHAR_NO" in row["Reason"] for row in _rows(book, "7A"))


def test_fully_toleranced_diameter_limit_comparison_is_exact_under_low_decimal_precision(tmp_path):
    with localcontext() as context:
        context.prec = 3
        outcome = _run_ownership(tmp_path, keys=("12", "13"),
                                 requirements=("Ø10.000 +0.0149/-0.000", "Ø10.000"), records={
            0: {"dim": "12", "actual": "10.0148", "deviation": "", "upper": "+0.0149"},
            1: {"dim": "13"},
        })
    assert outcome.transferred == 2
    assert outcome.out_of_tolerance == 0
    with closing(load_workbook(outcome.output_path)) as book:
        row, = _rows(book, "12")
        assert row["Reason"] == "WITHIN_LIMITS"
        assert book["AS9102 Form 3"]["G17"].value == "10.0148"


def test_full_diameter_tolerance_longer_than_decimal_context_does_not_round_to_source_bounds(tmp_path):
    outcome = _run_ownership(tmp_path, keys=("12", "13"),
                             requirements=("Ø10.000 +0.010/-0.10000000000000000000000000001", "Ø10.000"), records={
        0: {"dim": "12", "lower": "-0.100"}, 1: {"dim": "13"},
    })
    assert outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is book["AS9102 Form 3"]["J17"].value is None
        row, = _rows(book, "12")
        assert "TOLERANCE_CONFLICT" in row["Reason"]


def test_full_diameter_accepts_parser_supported_leading_dot_tokens_without_sign_inference(tmp_path):
    outcome = _run_ownership(tmp_path, keys=("12", "13"),
                             requirements=("Ø0.500 ±0.020", "Ø10.000"), records={
        0: {"dim": "12", "nominal": ".500", "actual": "+.5148", "upper": "+.020", "lower": "-.020", "deviation": ""},
        1: {"dim": "13"},
    })
    assert outcome.transferred == 2
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value == "+.5148"
        assert book["AS9102 Form 3"]["G17"].data_type == "s"
        row, = _rows(book, "12")
        assert row["Reason"] == "WITHIN_LIMITS"


def test_parent_dim_has_group_association_without_individual_suffix_assignment(tmp_path):
    outcome = _run_ownership(tmp_path, records={0: {"element_name": "SYN_NO_INSTANCE"},
                                               1: {"element_name": "SYN_NO_INSTANCE"}})
    assert outcome.transferred == 0 and outcome.unmatched_source_count == 1
    assert outcome.instance_mapping_review_count == 2
    with closing(load_workbook(outcome.output_path)) as book:
        rows = [row for row in _rows(book, "7") if "INSTANCE_MAPPING_UNVERIFIED" in row["Reason"]]
        assert len(rows) == 2
        assert all("7A" in row["Reason"] and "7B" in row["Reason"] and "UNVERIFIED" in row["Reason"]
                   and not row["Destination"] for row in rows)
        unrelated, = _rows(book, "99")
        assert "NO_FORM3_DESTINATION" in unrelated["Reason"]


def test_equal_duplicate_records_keep_distinct_source_identity_indices_in_saved_audit(tmp_path):
    source = make_workbook(tmp_path / "job.xlsx")
    pdf = make_pdf(tmp_path / "report.pdf")
    report = parse_cmm(pdf)
    first = report.records[0]
    second = replace(first)
    assert first == second and first is not second
    report = replace(report, records=(first, second))
    plan = plan_transfer(read_form3(source), report)
    assert not plan.writes
    output = write_draft(source, plan, tmp_path / "draft.xlsx")
    with closing(load_workbook(output)) as book:
        rows = _rows(book, "12")
        assert len(rows) == 2
        assert {str(row["Source record"]) for row in rows} == {"1", "2"}
        assert all("AMBIGUOUS_DIM_NUMBER" in row["Reason"] for row in rows)
