"""Verify the saved Form 3 using the supplied template and a synthetic GEOPAK report."""

from contextlib import closing
from hashlib import sha256
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook

from am_cmm.service import transfer
from tools.generate_template_demo import TEMPLATE, make_report, seed_workbook


_FORM3 = "AS9102 Form 3"
_FORM3_PART = "xl/worksheets/sheet5.xml"
_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_RESULTS = (
    ("1", "G17", "J17", "10.0042", 1, "240", "12–13", "WITHIN_LIMITS"),
    ("5", "G30", "J30", "8.0020", 1, "370", "14–15", "WITHIN_LIMITS"),
    ("10", "G43", "J43", "12.0101", 2, "490", "8–9", "OUT_OF_TOLERANCE"),
)


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _review_rows(book):
    review = book["CMM Review"]
    headings = [cell.value for cell in review[8]]
    return [
        dict(zip(headings, values, strict=True))
        for values in review.iter_rows(min_row=9, values_only=True)
        if values[0] is not None
    ]


def _assert_transfer_package(seed, output):
    allowed_changes = {
        "[Content_Types].xml",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        _FORM3_PART,
    }
    with ZipFile(seed) as original, ZipFile(output) as draft:
        original_parts = set(original.namelist())
        draft_parts = set(draft.namelist())
        assert original_parts <= draft_parts
        assert len(draft_parts - original_parts) == 1
        for name in sorted(original_parts - allowed_changes):
            assert original.read(name) == draft.read(name), name
        original_form = ET.fromstring(original.read(_FORM3_PART))
        draft_form = ET.fromstring(draft.read(_FORM3_PART))

    for cell in ("G17", "J17", "G30", "J30", "G43", "J43"):
        before = original_form.find(f".//s:c[@r='{cell}']", _NS)
        after = draft_form.find(f".//s:c[@r='{cell}']", _NS)
        assert before is not None and len(before) == 0
        assert after is not None and after.get("t") == "inlineStr"
        inline = after.find("s:is", _NS)
        assert inline is not None
        after.remove(inline)
        del after.attrib["t"]
    # Clearing the six permitted writes above exposes any unrelated sheet edits.
    assert ET.tostring(draft_form) == ET.tostring(original_form)


def test_saves_every_verified_diameter_in_the_supplied_form3(tmp_path):
    template_hash = _digest(TEMPLATE)
    seed = seed_workbook(tmp_path / "seeded-job.xlsx")
    pdf = make_report(tmp_path / "report.pdf")
    workbook_hash, report_hash = _digest(seed), _digest(pdf)
    output = tmp_path / "draft.xlsx"

    with closing(load_workbook(seed)) as source:
        before = source[_FORM3]
        for cell in ("G17", "J17", "G30", "J30", "G43", "J43", "G44", "J44"):
            assert before[cell].value is None

    outcome = transfer(seed, pdf, output)

    assert outcome.output_path == output
    assert not outcome.blocked, outcome.messages
    assert outcome.transferred == 3
    assert outcome.out_of_tolerance == 1
    assert outcome.review_count == 146
    assert outcome.unmatched_source_count == 0
    with closing(load_workbook(output)) as draft:
        assert draft.sheetnames == [
            "Page 1", "Page 2", "AS9102 Form 1", "AS9102 Form 2", _FORM3, "CMM Review",
        ]
        form = draft[_FORM3]
        ledger = _review_rows(draft)
        written = {str(row["Char No."]): row for row in ledger if row["Status"] == "TRANSFERRED"}
        assert len(written) == 3
        for char, result, tooling, raw, page, line, visual_lines, validation in _RESULTS:
            assert form[result].value == raw
            assert form[result].data_type == "s"
            assert form[tooling].value == "CMM"
            evidence = written[char]
            assert evidence["Destination"] == f"'{_FORM3}'!{result}"
            assert evidence["Source column"] == "Actual"
            assert evidence["Source value"] == evidence["Value written"] == raw
            assert evidence["Report"] == "report.pdf"
            assert evidence["Report SHA256"] == report_hash
            assert int(evidence["PDF page"]) == page
            assert str(evidence["CMM line"]) == line
            assert evidence["Visual lines"] == visual_lines
            assert validation in evidence["Validation"]
            assert evidence["Rule"]

        assert form["G44"].value is None
        assert form["J44"].value is None
        ambiguous = [row for row in ledger if str(row["Char No."]) == "11"]
        assert {(str(row["CMM line"]), row["Visual lines"], row["Source value"]) for row in ambiguous} == {
            ("510", "10–11", "6.0013"), ("640", "12–13", "6.0037"),
        }
        for evidence in ambiguous:
            assert evidence["Destination"] == f"'{_FORM3}'!G44"
            assert evidence["Status"] == "NEEDS_REVIEW"
            assert "AMBIGUOUS_DIM_NUMBER" in evidence["Reason"]
            assert evidence["Value written"] in (None, "")
            assert evidence["Report SHA256"] == report_hash
            assert int(evidence["PDF page"]) == 2
            assert evidence["Source column"] == "Actual"

    _assert_transfer_package(seed, output)
    assert (_digest(TEMPLATE), _digest(seed), _digest(pdf)) == (
        template_hash, workbook_hash, report_hash,
    )


def test_saved_result_follows_a_changed_printed_actual(tmp_path):
    seed = seed_workbook(tmp_path / "seeded-job.xlsx")
    first_pdf = make_report(tmp_path / "report.pdf")
    changed_pdf = make_report(tmp_path / "report-changed.pdf", actual="10.0064")
    input_hashes = tuple(map(_digest, (TEMPLATE, seed, first_pdf, changed_pdf)))
    assert input_hashes[2] != input_hashes[3]

    first = transfer(seed, first_pdf, tmp_path / "draft.xlsx")
    changed = transfer(seed, changed_pdf, tmp_path / "draft-changed.xlsx")

    for outcome, pdf, actual in ((first, first_pdf, "10.0042"), (changed, changed_pdf, "10.0064")):
        assert outcome.transferred == 3, outcome.messages
        with closing(load_workbook(outcome.output_path)) as draft:
            form = draft[_FORM3]
            assert [form[cell].value for cell in ("G17", "G30", "G43")] == [
                actual, "8.0020", "12.0101",
            ]
            assert form["G17"].data_type == "s"
            assert [form[cell].value for cell in ("J17", "J30", "J43")] == ["CMM"] * 3
            assert form["G44"].value is form["J44"].value is None
            evidence, = [row for row in _review_rows(draft) if str(row["Char No."]) == "1"]
            assert evidence["Source value"] == evidence["Value written"] == actual
            assert evidence["Report"] == pdf.name
            assert evidence["Report SHA256"] == _digest(pdf)
    assert tuple(map(_digest, (TEMPLATE, seed, first_pdf, changed_pdf))) == input_hashes
