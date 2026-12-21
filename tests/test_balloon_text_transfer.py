"""Synthetic saved-file journeys for uniquely balloon-labelled report text."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from am_cmm import desktop
from am_cmm.parser import parse_cmm
from am_cmm.service import transfer
from tools.generate_balloon_text_demo import make_balloon_report, make_balloon_workbook
from tools.generate_fixtures import FORMULA


def _rows(book):
    review = book.worksheets[-1]
    headings = [c.value for c in review[8]]
    return [dict(zip(headings, values, strict=True)) for values in review.iter_rows(min_row=9, values_only=True)]


@pytest.mark.parametrize("layout,result,tool,sheet", [("candidate", "G", "J", "AS9102 Form 3"), ("v512", "F", "I", "Sheet1")])
def test_mixed_report_copies_printed_balloon_values_without_inventing_method(tmp_path, layout, result, tool, sheet):
    source = make_balloon_workbook(tmp_path / "job.xlsx", layout)
    pdf = make_balloon_report(tmp_path / "report.pdf")
    report = parse_cmm(pdf)
    assert not report.issues
    before = [sha256(p.read_bytes()).hexdigest() for p in (source, pdf)]
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    with closing(load_workbook(outcome.output_path)) as book:
        form, rows = book[sheet], _rows(book)
        assert form[f"{result}17"].value == "10.0042"
        assert form[f"{tool}17"].value == "CMM"
        for row, expected in ((22, "6.4148"), (23, "25°"), (24, "0.6430Ra"), (29, "2.0030"), (34, "0.3850"), (35, "4.0010")):
            assert form[f"{result}{row}"].value == expected
            assert form[f"{result}{row}"].data_type == "s"
            assert form[f"{tool}{row}"].value == ("Shadowgraph" if row == 29 else None)
            trace, = [r for r in rows if r.get("Destination") == f"'{sheet}'!{result}{row}" and str(r.get("Status", "")).startswith("TRANSFERRED")]
            assert trace["Source kind"] == trace["Source column"] == "Balloon text"
            assert trace["Source value"] == trace["Value written"] == expected
            assert trace["Source annotation"] and trace["Balloon label"].startswith("#BUB_")
            assert trace["PDF page"] and trace["Visual lines"] and not trace["CMM line"]
            assert trace["Tooling destination"] == f"'{sheet}'!{tool}{row}"
            assert "REQUIREMENT_VALIDATION_PENDING" in trace["Validation"]
            assert not any(verdict in trace["Validation"] for verdict in ("WITHIN_LIMITS", "OUT_OF_TOLERANCE"))
        for row in (18, 25, 26, 30, 31, 32):
            assert form[f"{result}{row}"].value is None and form[f"{tool}{row}"].value is None
        assert form[f"{result}27"].value == 0
        assert form[f"{result}28"].value == FORMULA
        assert form[f"{result}33"].value == "PASS"
        assert form[f"{tool}33"].value == "N/A"
        assert form[f"{result}33"].fill.fgColor.rgb == "FFFFF2CC"
        assert any("REPORTED_GROUP_PASS" in str(r.get("Reason", "")) for r in rows if r.get("Destination") == f"'{sheet}'!{result}33")
    assert outcome.transferred == 8
    assert before == [sha256(p.read_bytes()).hexdigest() for p in (source, pdf)]


def test_changed_printed_payload_changes_saved_result_through_same_importer(tmp_path):
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    outputs = []
    for index, value in enumerate(("6.4148", "6.4210")):
        pdf = make_balloon_report(tmp_path / f"report-{index}.pdf", actual=value)
        outcome = transfer(source, pdf, tmp_path / f"draft-{index}.xlsx")
        with closing(load_workbook(outcome.output_path)) as book:
            outputs.append(book["AS9102 Form 3"]["G22"].value)
    assert outputs == ["6.4148", "6.4210"]


@pytest.mark.parametrize("overrides,extra", [({"91": ("6.4148", "6.4148")}, ()), ({}, (("91", ("6.4148",)),)), ({"91": ("-0.0000",)}, ())])
def test_repeated_or_unsupported_text_is_not_selected_by_order(tmp_path, overrides, extra):
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    pdf = make_balloon_report(tmp_path / "report.pdf", payload_overrides=overrides, extra_groups=extra)
    assert not parse_cmm(pdf).issues
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is None
        assert book["AS9102 Form 3"]["J22"].value is None


def test_global_identity_conflict_blocks_annotation_and_machine_writes(tmp_path):
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    pdf = make_balloon_report(tmp_path / "report.pdf", header_serial="SYN-DIFFERENT-ARTICLE")
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is None
        assert book["AS9102 Form 3"]["G22"].value is None


@pytest.mark.parametrize("options", [{"units": "inch"}, {"units": ""}, {"payload_overrides": {"91": ("unsupported_text",)}}])
def test_units_or_malformed_report_blocks_all_new_writes(tmp_path, options):
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    pdf = make_balloon_report(tmp_path / "report.pdf", **options)
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is None
        assert book["AS9102 Form 3"]["G22"].value is None


def test_annotation_cannot_bypass_formula_requirement_provenance(tmp_path):
    source = make_balloon_workbook(tmp_path / "job.xlsx", mutate=lambda _, s: setattr(s["F22"], "value", "=6.4"))
    pdf = make_balloon_report(tmp_path / "report.pdf")
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is None
        assert book["AS9102 Form 3"]["G17"].value == "10.0042"
        row, = [r for r in _rows(book) if r.get("Destination") == "'AS9102 Form 3'!G22"]
        assert "FORMULA_CHARACTERISTIC_FIELD" in row["Reason"]


@pytest.mark.parametrize("layout,char,result", [("candidate", "C", "G"), ("v512", "B", "F")])
@pytest.mark.parametrize("format_source", ["cell", "conditional", "row", "column"])
def test_text_characteristic_display_cannot_hide_suffix_or_duplicate(tmp_path, layout, char, result, format_source):
    def edit(_, sheet):
        sheet[f"{char}22"] = "91"
        if format_source == "conditional":
            from openpyxl.formatting.rule import Rule
            from openpyxl.styles.differential import DifferentialStyle
            from openpyxl.styles.numbers import NumberFormat
            sheet.conditional_formatting.add(f"{char}22", Rule(type="expression", formula=["TRUE"],
                dxf=DifferentialStyle(numFmt=NumberFormat(numFmtId=190, formatCode='0;0;0;@"A"'))))
        elif format_source == "row":
            sheet.row_dimensions[22].number_format = '0;0;0;@"A"'
        elif format_source == "column":
            sheet.column_dimensions[char].number_format = '0;0;0;@"A"'
        else:
            sheet[f"{char}22"].number_format = '0;0;0;@"A"'
        sheet[f"{char}23"] = "91A"
    source = make_balloon_workbook(tmp_path / "job.xlsx", layout, mutate=edit)
    pdf = make_balloon_report(tmp_path / "report.pdf")
    outcome = transfer(source, pdf, tmp_path / "draft.xlsx")
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3" if layout == "candidate" else "Sheet1"]
        assert all(form[f"{result}{row}"].value is None for row in (17, 22, 23))
        assert any("UNVERIFIED_CHAR_NO" in str(row.get("Reason", "")) for row in _rows(book))


def test_annotation_writer_rejects_mismatched_raw_source_index(tmp_path):
    from dataclasses import replace
    from am_cmm.service import plan_transfer
    from am_cmm.workbook import read_form3, write_draft
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    pdf = make_balloon_report(tmp_path / "report.pdf")
    plan = plan_transfer(read_form3(source), parse_cmm(pdf))
    rows = [dict(row) for row in plan.review_rows]
    trace, = [row for row in rows if row.get("Destination") == "'AS9102 Form 3'!G29"]
    trace["Source annotation"] = 1  # A different balloon's label, not this source reading.
    corrupted = replace(plan, review_rows=tuple(rows))
    output = tmp_path / "draft.xlsx"
    with pytest.raises(ValueError, match="outside a verified blank Result"):
        write_draft(source, corrupted, output)
    assert not output.exists()


def test_full_coverage_is_visible_in_cli_desktop_and_saved_workbook(tmp_path):
    source = make_balloon_workbook(tmp_path / "job.xlsx")
    pdf = make_balloon_report(tmp_path / "report.pdf")
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, pdf, output)
    assert desktop._format_outcome(outcome).splitlines()[0] == "Draft ready — transfer coverage INCOMPLETE."
    with closing(load_workbook(output)) as book:
        assert "INCOMPLETE" in book["CMM Review"]["A6"].value
        assert book["CMM Review"]["A7"].value.startswith("Coverage INCOMPLETE")
    completed = subprocess.run(
        [sys.executable, "-m", "am_cmm", "transfer", "--legacy-strict", "--form3", str(source),
         "--report", str(pdf), "--output", str(tmp_path / "cli.xlsx")],
        capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1],
    )
    assert completed.returncode == 0, completed.stderr
    assert "INCOMPLETE" in completed.stdout and "source" in completed.stdout
    assert completed.stdout.splitlines()[0] == "Transfer coverage: INCOMPLETE"
