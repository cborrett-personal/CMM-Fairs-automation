from pathlib import Path

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from am_cmm.parser import parse_cmm


_HEIGHT = 842
_HEADINGS = [(68, "Dim"), (93, "Line"), (116, "Element name"), (310, "Nominal"),
             (361, "Upper tol."), (421, "Actual"), (469, "Deviation"), (519, "Tol. graphic")]
_DETAIL_HEADINGS = [(69, "No."), (90, "El.no."), (116, "Characteristic"),
                    (361, "Lower tol."), (477, "Error")]


def _text(canvas, top, fields):
    for left, value in fields:
        canvas.drawString(left, _HEIGHT - top, value)


def _image(canvas, left, top, width, height):
    marker = ImageReader(Image.new("RGB", (4, 4), "gray"))
    canvas.drawImage(marker, left, _HEIGHT - top - height, width, height)


def _measurement(canvas, top, dim_no, program_line, upper_row, detail_row):
    _text(canvas, top, [(116, "BORE_Q"), *upper_row[0]])
    _text(canvas, top + 9.3, [(116, detail_row[0]), *detail_row[1]])
    for x, value in [(75, dim_no), (101, program_line)]:
        canvas.drawCentredString(x, _HEIGHT - top, value)
    canvas.drawCentredString(101, _HEIGHT - top - 9.3, "63")
    for offset, values in ((0, upper_row[1]), (9.3, detail_row[2])):
        for right, value in values:
            canvas.drawRightString(right, _HEIGHT - top - offset, value)
    _image(canvas, 30, top - 7, 29, 29)
    _image(canvas, 516, top - 7, 49, 11)


def _page(canvas, number, total, *, units=None, drawing="QZ-SKETCH-LARK",
          actual="+17.31820", footer=None, extra=(), image=None, actual_right=448):
    canvas.setFont("Helvetica", 9)
    if number == 1:
        canvas.setFont("Helvetica-Bold", 20)
        canvas.drawCentredString(298, _HEIGHT - 52, "Measurement Report")
        canvas.setFont("Helvetica", 10)
        for top, line in ((73, "Blue Aster Metrology"), (87, "Cloudberry Industrial Park"),
                          (100, "Rook Valley")):
            canvas.drawCentredString(298, _HEIGHT - top, line)
        _image(canvas, 48, 34, 86, 67)
        _image(canvas, 477, 34, 51, 67)
    canvas.setFont("Helvetica", 9)
    start = 115 if number == 1 else 39
    for row, fields in enumerate([
        ("Date / time", "2031-02-23 / 09:44", "Customer", "Pinyon Mockworks"),
        ("Drawing No.", drawing, "Serial No.", "DUMMY-RK"),
        ("Issue No.", "P", "Inspector", "Test Operator"),
        ("Title", "Sample collar", "Notes", ""),
    ]):
        _text(canvas, start + row * 17, zip((31, 122, 127, 300, 391, 396),
                                          (fields[0], ":", fields[1], fields[2], ":", fields[3])))
    if units is not None:
        _text(canvas, start + 67, [(31, "Units: " + units)])
    heading_top = start + (90 if units is not None else 75)
    heading = _HEADINGS
    if number > 1:
        heading = [(x, "Dim." if name == "Dim" else name) for x, name in heading]
    _text(canvas, heading_top, heading)
    _text(canvas, heading_top + 10, _DETAIL_HEADINGS)

    top = heading_top + 45
    if number == 1:
        _text(canvas, top - 18, [(43, "#BUB_81")])
        _measurement(
            canvas, top, "81", "263",
            ([], [(340, "17.3000"), (391, "+0.0400"), (actual_right, actual), (500, "+0.01820")]),
            ("Diameter", [], [(392, "-0.0200"), (500, "+0.00120")]),
        )
        _text(canvas, top + 42, [(43, "#BUB_92")])
        _text(canvas, top + 58, [(43, "6.31")])
        _text(canvas, top + 74, [(43, "PASS")])
        _text(canvas, top + 90, [(43, "3.77 X 32°")])
        _text(canvas, top + 106, [(43, "UNABLE")])
        for offset, fields in extra:
            _text(canvas, top + offset, fields)
    else:
        _measurement(
            canvas, top, "83", "630",
            ([(281, "Z")], [(340, "43.5000"), (391, "+0.0300"), (448, "43.5115")]),
            ("Position", [(281, "X")], [(340, "-2.6000"), (392, "0.0200"), (448, "-2.58940")]),
        )
        _measurement(
            canvas, top + 45, "84", "713", ([], [(391, "0.0025"), (498, "0.0019")]),
            ("Parallelism", [], [(392, "0.0000")]),
        )
    if image:
        left, offset, width, height = image
        _image(canvas, left, top + offset, width, height)
    _text(canvas, 805, [(43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),
                        (480, footer or f"- Page {number} of {total} -")])
    canvas.showPage()


def _pdf(path: Path, *pages):
    canvas = Canvas(str(path), pagesize=(595, _HEIGHT), invariant=True)
    for number, options in enumerate(pages, start=1):
        _page(canvas, number, len(pages), **options)
    canvas.save()
    return path


def test_accepts_repeat_mode_report_and_preserves_exact_machine_evidence(tmp_path):
    report = parse_cmm(_pdf(tmp_path / "report.pdf", {}, {}))

    assert report.issues == ()
    assert report.units == ""
    assert any("units" in warning for warning in report.warnings)
    assert report.identities == {"drawing": "QZ-SKETCH-LARK", "serial": "DUMMY-RK", "revision": "P"}
    diameter, position, parallelism = report.records
    assert (diameter.page, diameter.visual_lines, diameter.line_no, diameter.dim_no) == (1, (12, 13), "263", "81")
    assert (diameter.element_name, diameter.element_no, diameter.characteristic) == ("BORE_Q", "63", "Diameter")
    assert diameter.is_scalar
    assert (diameter.actual_column, diameter.actual, diameter.deviation, diameter.error) == (
        "Actual", "+17.31820", "+0.01820", "+0.00120",
    )
    assert diameter.raw_text.splitlines() == [
        "81 263 BORE_Q 17.3000 +0.0400 +17.31820 +0.01820",
        "63 Diameter -0.0200 +0.00120",
    ]
    assert (position.page, position.visual_lines, position.line_no, position.characteristic) == (2, (7, 8), "630", "Position")
    assert (position.axis, position.detail_axis) == ("Z", "X")
    assert (position.actual, position.detail_nominal, position.detail_actual) == ("43.5115", "-2.6000", "-2.58940")
    assert not position.is_scalar
    assert (parallelism.nominal, parallelism.actual, parallelism.deviation) == ("", "", "0.0019")


def test_records_typed_labels_and_values_as_annotations_without_machine_keys(tmp_path):
    report = parse_cmm(_pdf(tmp_path / "report.pdf", {}))

    assert report.issues == ()
    assert [record.dim_no for record in report.records] == ["81"]
    assert [(a.page, a.visual_lines, a.balloon_label, a.text) for a in report.annotations] == [
        (1, (11,), "#BUB_81", "#BUB_81"),
        (1, (14,), "#BUB_92", "#BUB_92"),
        (1, (15,), "#BUB_92", "6.31"),
        (1, (16,), "#BUB_92", "PASS"),
        (1, (17,), "#BUB_92", "3.77 X 32°"),
        (1, (18,), "#BUB_92", "UNABLE"),
    ]
    assert all(annotation.reason for annotation in report.annotations)


@pytest.mark.parametrize("later_page, expected", [
    ({"drawing": "ZP-OTHER"}, "conflicting drawing"),
    ({"footer": "- Page 1 of 2 -"}, "Page 2 of 2"),
    ({"units": "in"}, "conflicting units"),
])
def test_holds_report_when_repeat_mode_continuation_disagrees(tmp_path, later_page, expected):
    report = parse_cmm(_pdf(tmp_path / "report.pdf", {"units": "mm"}, later_page))

    assert any("page 2" in issue.lower() and expected in issue for issue in report.issues)


@pytest.mark.parametrize("options, expected", [
    ({"actual_right": 466}, "unrecognized measurement row"),
    ({"actual": "17,3182"}, "unrecognized measurement row"),
    ({"extra": [(122, [(43, "6.44"), (101, "912"), (421, "7.125")])]}, "unrecognized measurement row"),
    ({"image": (418, -6, 21, 12)}, "PDF_TABLE_IMAGE_UNVERIFIED"),
    ({"image": (70, -6, 12, 12)}, "PDF_TABLE_IMAGE_UNVERIFIED"),
    ({"image": (520, -52, 22, 12)}, "PDF_TABLE_IMAGE_UNVERIFIED"),
])
def test_holds_report_when_repeat_mode_table_content_is_unverified(tmp_path, options, expected):
    report = parse_cmm(_pdf(tmp_path / "report.pdf", options))

    assert any(expected in issue for issue in report.issues)


def test_long_typed_note_cannot_swallow_text_in_the_actual_column(tmp_path):
    pdf = _pdf(tmp_path / "report.pdf", {"extra": [
        (122, [(43, "#BUB_95")]),
        (138, [(43, "UNABLE"), (423, "TO MEASURE")]),
    ]})

    report = parse_cmm(pdf)

    assert any("unrecognized measurement row" in issue for issue in report.issues)
    assert not any(annotation.text == "UNABLE TO MEASURE" for annotation in report.annotations)


def test_contiguous_long_typed_note_remains_a_review_annotation(tmp_path):
    pdf = _pdf(tmp_path / "report.pdf", {"extra": [
        (122, [(43, "#BUB_95")]),
        (138, [(43, "UNABLE TO MEASURE")]),
    ]})

    report = parse_cmm(pdf)

    assert report.issues == ()
    assert any(annotation.text == "UNABLE TO MEASURE" for annotation in report.annotations)


@pytest.mark.parametrize("pages", [({"units": "in"}, {}), ({}, {"units": "in"})])
def test_missing_units_cannot_erase_printed_inches_or_be_overridden_by_quality(tmp_path, pages):
    from hashlib import sha256
    from openpyxl import load_workbook
    from am_cmm.quality import QualityDecision
    from am_cmm.service import transfer

    pdf = _pdf(tmp_path / "report.pdf", *pages)
    source, output = tmp_path / "job.xlsx", tmp_path / "draft.xlsx"
    book = load_workbook(Path(__file__).parent / "fixtures/form3-candidate.xlsx")
    sheet = book["AS9102 Form 3"]
    for cell, value in {
        "B3": "QZ-SKETCH-LARK", "B4": "P", "B5": "DUMMY-RK", "C17": 81,
        "F17": "Ø17.3000 +0.0400/-0.0200",
    }.items():
        sheet[cell] = value
    book.save(source)
    decision = QualityDecision(
        sha256(source.read_bytes()).hexdigest(), sha256(pdf.read_bytes()).hexdigest(),
        "SYN-QUALITY-INCH-GUARD", dimensional_units="mm",
    )

    outcome = transfer(source, pdf, output, quality_decision=decision)

    assert parse_cmm(pdf).units == "in"
    assert outcome.transferred == 0
    assert outcome.blocked
    assert any("UNIT_CONFLICT_OR_UNSUPPORTED" in message for message in outcome.messages)
    saved = load_workbook(output)["AS9102 Form 3"]
    assert saved["G17"].value is None
    assert saved["J17"].value is None
