"""Verify the saved Form 3 using the supplied template and a synthetic GEOPAK report."""

from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook

from am_cmm.service import transfer
from tools.generate_template_demo import TEMPLATE, make_report, seed_workbook


_FORM3 = "AS9102 Form 3"
_FORM3_PART = "xl/worksheets/sheet5.xml"
_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_GROUP_RESULTS = (("13A", 46), ("13B", 47), ("13C", 48), ("13D", 49))
_YELLOW = "FFFFF2CC"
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


def _assert_transfer_package(seed, output, *, first_actual="10.0042"):
    allowed_changes = {
        "[Content_Types].xml",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        _FORM3_PART,
        "xl/styles.xml",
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
        original_styles = ET.fromstring(original.read("xl/styles.xml"))
        draft_styles = ET.fromstring(draft.read("xl/styles.xml"))

    writes = {cell: value for _, result, tool, raw, *_ in _RESULTS
              for cell, value in ((result, raw), (tool, "CMM"))}
    writes["G17"] = first_actual
    writes.update({f"{column}{row}": "PASS" if column == "G" else "N/A"
                   for _, row in _GROUP_RESULTS for column in ("G", "J", "M", "N")})
    for cell, value in writes.items():
        before = original_form.find(f".//s:c[@r='{cell}']", _NS)
        after = draft_form.find(f".//s:c[@r='{cell}']", _NS)
        assert before is not None and len(before) == 0
        assert after is not None and after.get("t") == "inlineStr"
        inline = after.find("s:is", _NS)
        assert inline is not None and "".join(inline.itertext()) == value
        after.remove(inline)
        del after.attrib["t"]

    old_fills = original_styles.find("s:fills", _NS)
    new_fills = draft_styles.find("s:fills", _NS)
    old_xfs = original_styles.find("s:cellXfs", _NS)
    new_xfs = draft_styles.find("s:cellXfs", _NS)
    assert all(node is not None for node in (old_fills, new_fills, old_xfs, new_xfs))
    assert len(new_fills) == len(old_fills) + 1
    assert new_fills.get("count") == str(len(new_fills))
    assert new_xfs.get("count") == str(len(new_xfs))
    fill_id = len(old_fills)
    expected_fill = ET.fromstring(
        f'<fill xmlns="{_NS["s"]}"><patternFill patternType="solid">'
        f'<fgColor rgb="{_YELLOW}"/><bgColor indexed="64"/></patternFill></fill>'
    )
    assert ET.tostring(new_fills[fill_id]) == ET.tostring(expected_fill)
    assert [ET.tostring(fill) for fill in new_fills[:fill_id]] == [ET.tostring(fill) for fill in old_fills]
    assert [ET.tostring(xf) for xf in new_xfs[:len(old_xfs)]] == [ET.tostring(xf) for xf in old_xfs]
    used_styles = set()
    for _, row in _GROUP_RESULTS:
        # These are precisely the template's merged Results/Tooling/Comments
        # ranges and its single-cell Nonconformance field.
        for column in "GHIJKLMNOPQ":
            cell = f"{column}{row}"
            before = original_form.find(f".//s:c[@r='{cell}']", _NS)
            after = draft_form.find(f".//s:c[@r='{cell}']", _NS)
            assert before is not None and after is not None
            style = int(after.get("s"))
            assert len(old_xfs) <= style < len(new_xfs)
            used_styles.add(style)
            expected_xf = deepcopy(old_xfs[int(before.get("s", "0"))])
            expected_xf.set("fillId", str(fill_id))
            expected_xf.set("applyFill", "1")
            assert ET.tostring(new_xfs[style]) == ET.tostring(expected_xf), cell
            if "s" in before.attrib:
                after.set("s", before.get("s"))
            else:
                after.attrib.pop("s", None)
    assert used_styles == set(range(len(old_xfs), len(new_xfs)))
    # Undo only the proven appended fills/styles, then compare the entire part.
    new_fills.remove(new_fills[fill_id])
    if "count" in old_fills.attrib:
        new_fills.set("count", old_fills.get("count"))
    else:
        new_fills.attrib.pop("count", None)
    for xf in list(new_xfs)[len(old_xfs):]:
        new_xfs.remove(xf)
    if "count" in old_xfs.attrib:
        new_xfs.set("count", old_xfs.get("count"))
    else:
        new_xfs.attrib.pop("count", None)
    assert ET.tostring(draft_styles) == ET.tostring(original_styles)
    # Clearing only the expected values and fill-only style references exposes
    # any unrelated worksheet edit, including accountability cells or merges.
    assert ET.tostring(draft_form) == ET.tostring(original_form)


def _assert_group_results(form, ledger, pdf):
    traces = [row for row in ledger if row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"]
    assert {row["Char No."] for row in traces} == {key for key, _ in _GROUP_RESULTS}
    for key, row in _GROUP_RESULTS:
        for column in ("G", "J", "M", "N"):
            cell = form[f"{column}{row}"]
            assert cell.value == ("PASS" if column == "G" else "N/A")
            assert cell.data_type == "s"
            assert cell.fill.patternType == "solid" and cell.fill.fgColor.rgb == _YELLOW
        trace, = [entry for entry in traces if entry["Char No."] == key]
        assert trace["Destination"] == f"'{_FORM3}'!G{row}"
        assert trace["Tooling destination"] == f"'{_FORM3}'!J{row}"
        assert trace["Source kind"] == trace["Source column"] == "Balloon text"
        assert trace["Source value"] == trace["Value written"] == trace["Group verdict"] == "PASS"
        assert trace["Group targets"] == "13A, 13B, 13C, 13D"
        assert trace["Balloon label"] == "#BUB_13" and str(trace["Source annotation"]) == "4"
        assert str(trace["PDF page"]) == "1" and trace["Visual lines"] == "19–19"
        assert not trace["CMM line"]
        assert trace["Report"] == pdf.name and trace["Report SHA256"] == _digest(pdf)
        assert "ENGINEER_REVIEW_REQUIRED" in trace["Reason"]
        assert "N/A placeholders do not establish" in trace["Validation"]
    raw = [row for row in ledger if row["Status"] == "ANNOTATION" and row["Balloon label"] == "#BUB_13"]
    assert {(str(row["Source annotation"]), row["Source value"], str(row["PDF page"]), row["Visual lines"])
            for row in raw} == {("3", "#BUB_13", "1", "18–18"), ("4", "PASS", "1", "19–19")}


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
    assert outcome.transferred == 7
    assert outcome.out_of_tolerance == 1
    assert outcome.review_count == 142
    assert outcome.unmatched_source_count == 0
    assert outcome.coverage["source_copied"] == 4
    assert outcome.coverage["target_written"] == 7
    with closing(load_workbook(output)) as draft:
        assert draft.sheetnames == [
            "Page 1", "Page 2", "AS9102 Form 1", "AS9102 Form 2", _FORM3, "CMM Review",
        ]
        form = draft[_FORM3]
        ledger = _review_rows(draft)
        _assert_group_results(form, ledger, pdf)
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
        assert outcome.transferred == 7, outcome.messages
        with closing(load_workbook(outcome.output_path)) as draft:
            form = draft[_FORM3]
            _assert_group_results(form, _review_rows(draft), pdf)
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
        _assert_transfer_package(seed, outcome.output_path, first_actual=actual)
    assert tuple(map(_digest, (TEMPLATE, seed, first_pdf, changed_pdf))) == input_hashes
