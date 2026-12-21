"""Verify that transfer summaries account for unmatched CMM readings."""

from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from am_cmm import desktop
from am_cmm.service import transfer
from tools.generate_fixtures import make_pdf, make_workbook


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
ALL_TARGETS_ACCOUNTED_FOR = (
    "0 transferred; 0 unresolved Form 3 targets; 1 unmatched CMM reading; "
    "5 existing retained; 0 out of tolerance"
    " | Coverage INCOMPLETE — 6 source items (6 machine records, 0 balloon text payloads), "
    "0 copied this run, 3 retained unverified, 2 held, 1 orphans. "
    "5 measurement targets, 0 newly written, 5 existing populated, 0 blank/unresolved. 0 excluded note rows."
)


def _completed_form(path, layout="candidate"):
    def fill_remaining_results(_, form):
        column = "G" if layout == "candidate" else "F"
        form[f"{column}17"] = "10.0042"
        form[f"{column}18"] = "5.0040"

    return make_workbook(path, layout=layout, mutate=fill_remaining_results)


def _unmatched_detail(text):
    [line] = [line for line in text.splitlines() if "Dim 999" in line]
    assert "Actual 1.0000" in line
    assert "PDF page 2" in line
    assert "CMM line 150" in line
    assert "no Form 3 destination" in line
    return line


@pytest.mark.parametrize("layout", ["candidate", "v512"])
def test_unmatched_reading_visible_when_every_target_is_accounted_for(tmp_path, layout):
    form3 = _completed_form(tmp_path / "form3.xlsx", layout)
    pdf = make_pdf(
        tmp_path / "report.pdf", record_overrides={5: {"dim": "999"}}, page_break_at=4
    )
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, pdf, output)

    assert not outcome.blocked
    assert outcome.messages[0] == ALL_TARGETS_ACCOUNTED_FOR
    assert outcome.review_count == 0
    assert outcome.kept_existing == 5
    assert outcome.unmatched_source_count == 1
    detail = _unmatched_detail("\n".join(outcome.messages))
    summary = desktop._format_outcome(outcome)
    assert ALL_TARGETS_ACCOUNTED_FOR in summary
    assert _unmatched_detail(summary) == detail
    assert str(output) in summary
    assert "A&M review and sign-off required" in summary

    workbook = load_workbook(output)
    try:
        review = workbook["CMM Review"]
        assert review["A6"].value == f"DRAFT — {ALL_TARGETS_ACCOUNTED_FOR}"
        headings = [cell.value for cell in review[8]]
        ledger = [
            dict(zip(headings, values, strict=True))
            for values in review.iter_rows(min_row=9, values_only=True)
        ]
        [reading] = [row for row in ledger if row["Reason"] == detail]
        assert reading["Status"] == "NEEDS_REVIEW"
        assert reading["Char No."] == "999"
        assert reading["Destination"] is None
        assert reading["Source column"] == "Actual"
        assert reading["Source value"] == "1.0000"
        assert reading["PDF page"] == "2"
        assert reading["CMM line"] == "150"
    finally:
        workbook.close()


def test_cli_shows_unmatched_reading_and_both_totals(tmp_path):
    form3 = _completed_form(tmp_path / "form3.xlsx")
    pdf = make_pdf(
        tmp_path / "report.pdf", record_overrides={5: {"dim": "999"}}, page_break_at=4
    )
    result = subprocess.run(
        [sys.executable, "-m", "am_cmm", "transfer", "--legacy-strict", "--form3", str(form3),
         "--report", str(pdf), "--output", str(tmp_path / "draft.xlsx")],
        capture_output=True, text=True, cwd=ROOT,
    )

    assert result.returncode == 0, result.stderr
    assert ALL_TARGETS_ACCOUNTED_FOR in result.stdout
    _unmatched_detail(result.stdout)


def test_ambiguous_readings_count_as_one_unresolved_target(tmp_path):
    outcome = transfer(
        FIXTURES / "form3-candidate.xlsx", FIXTURES / "geopak.pdf", tmp_path / "draft.xlsx"
    )

    assert outcome.messages[0].startswith(
        "1 transferred; 1 unresolved Form 3 target; 0 unmatched CMM readings; "
        "3 existing retained; 0 out of tolerance | Coverage INCOMPLETE"
    )
    assert outcome.review_count == 1
    assert outcome.unmatched_source_count == 0


def test_global_block_shows_unresolved_targets_and_unmatched_reading(tmp_path):
    pdf = make_pdf(
        tmp_path / "report.pdf", record_overrides={5: {"dim": "999"}}, page_break_at=4,
        header_overrides={"units": "in"},
    )
    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, tmp_path / "draft.xlsx")

    assert outcome.blocked
    assert outcome.messages[0].startswith(
        "0 transferred; 2 unresolved Form 3 targets; 1 unmatched CMM reading; "
        "3 existing retained; 0 out of tolerance | Coverage INCOMPLETE"
    )
    assert outcome.review_count == 2
    assert outcome.unmatched_source_count == 1
    summary = desktop._format_outcome(outcome)
    assert summary.startswith("Review-only draft: zero measurement writes.\n")
    _unmatched_detail(summary)
