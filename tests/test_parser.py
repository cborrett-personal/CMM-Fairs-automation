from hashlib import sha256
from pathlib import Path

import pytest
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen.canvas import Canvas

from am_cmm.parser import parse_cmm


HEADER = [(30, "Dim"), (65, "Line"), (100, "Element name"), (280, "Nominal"),
          (350, "Upper tol."), (420, "Actual"), (490, "Deviation")]
SUBHEADER = [(30, "No."), (65, "El.no."), (100, "Characteristic"),
             (350, "Lower tol."), (490, "Error")]
VALUES = [(30, "12"), (65, "100"), (100, "CIRCLE_1"), (280, "10.000"),
          (350, "+0.010"), (420, "10.0042"), (490, "0.0042")]
DETAILS = [(65, "1"), (100, "Diameter"), (350, "-0.000")]


def _draw_row(canvas, row, y):
    for x, value in row:
        canvas.drawString(x, y, value)


def _page(canvas, *, marker="GEOPAK", identity=None, units="mm", page="Page 1 of 1",
          header=HEADER, subheader=SUBHEADER, values=VALUES, details=DETAILS,
          detail_y=676, extra=(), extra_y=649):
    if identity is None:
        identity = "Drawing No.: AM-SYN-001  Issue No.: A  Serial No.: SYN-001"
    canvas.setFont("Helvetica", 9)
    for y, line in ((810, marker), (796, "Measurement Report"), (780, identity),
                    (766, f"Units: {units}  {page}")):
        canvas.drawString(30, y, line)
    _draw_row(canvas, header, 740)
    _draw_row(canvas, subheader, 728)
    _draw_row(canvas, values, 688)
    _draw_row(canvas, details, detail_y)
    _draw_row(canvas, extra, extra_y)
    canvas.showPage()


def _pdf(path: Path, *pages, encrypt=None):
    canvas = Canvas(str(path), pagesize=(595, 842), invariant=True, encrypt=encrypt)
    for options in pages:
        _page(canvas, **options)
    canvas.save()
    return path


def _replace(row, x, value):
    return [(pos, token) if pos != x else (pos, value) for pos, token in row]


def test_extracts_exact_value_tokens_and_source_reference(tmp_path):
    source = _pdf(tmp_path / "sample.pdf", {})
    report = parse_cmm(source)

    assert report.issues == report.warnings == ()
    assert report.source == "sample.pdf"
    assert report.sha256 == sha256(source.read_bytes()).hexdigest()
    assert report.identities == {"drawing": "AM-SYN-001", "revision": "A", "serial": "SYN-001"}
    assert report.units == "mm"
    record, = report.records
    assert (record.dim_no, record.line_no, record.element_no) == ("12", "100", "1")
    assert record.characteristic == "Diameter"
    assert (record.nominal, record.upper, record.lower) == ("10.000", "+0.010", "-0.000")
    assert (record.actual, record.error) == ("10.0042", "")
    assert (record.page, record.visual_lines) == (1, (7, 8))
    assert record.raw_text.splitlines() == [
        "12 100 CIRCLE_1 10.000 +0.010 10.0042 0.0042", "1 Diameter -0.000"
    ]


def test_preserves_missing_actual_and_dim_as_empty_and_keeps_error(tmp_path):
    source = _pdf(tmp_path / "sample.pdf", {
        "values": [(x, value) for x, value in VALUES if x not in {30, 420}],
        "details": DETAILS + [(490, "+0.0042")],
    })

    report = parse_cmm(source)
    assert report.issues == ()
    record, = report.records
    assert (record.dim_no, record.line_no, record.actual, record.error) == ("", "100", "", "+0.0042")


def test_preserves_unsupported_characteristic_and_explicit_units(tmp_path):
    source = _pdf(tmp_path / "sample.pdf", {
        "units": "in", "details": _replace(DETAILS, 100, "X Distance"),
    })
    report = parse_cmm(source)

    assert report.issues == ()
    assert report.units == "in"
    assert report.records[0].characteristic == "X Distance"


def test_compares_each_observed_page_and_keeps_drawing_distinct_from_part(tmp_path):
    source = _pdf(tmp_path / "sample.pdf", {
        "page": "Page 1 of 2", "identity": "Part Number: PN-1  Revision: A"
    }, {
        "page": "Page 2 of 2", "identity": "Part Number: PN-1  Revision: A  Drawing No.: DWG-9"
    })

    report = parse_cmm(source)
    assert report.issues == ()
    assert report.identities == {"part": "PN-1", "revision": "A", "drawing": "DWG-9"}
    assert len(report.warnings) == 1
    assert "serial" in report.warnings[0].lower()
    assert [record.page for record in report.records] == [1, 2]


@pytest.mark.parametrize("options", [
    {"marker": "Other machine"},
    {"page": ""},
    {"units": ""},
    {"page": "Page 1 of 2"},
    {"header": _replace(HEADER, 420, "Value")},
    {"subheader": _replace(SUBHEADER, 100, "Entry")},
    {"subheader": [(x if x != 350 else 380, value) for x, value in SUBHEADER]},
    {"extra": [(210, "What is this?")]},
    {"values": VALUES + [(250, "123.456")]},
    {"values": [(x if x != 420 else 449, value) for x, value in VALUES]},
    {"values": _replace(VALUES, 420, "10,0042")},
    {"values": _replace(VALUES, 490, "NaN")},
    {"details": DETAILS + [(490, "bad-value")]},
    {"details": _replace(DETAILS, 350, "")},
    {"details": []},
    {"detail_y": 640},
], ids=[
    "marker", "missing-page-label", "missing-unit", "missing-pdf-page", "actual-header",
    "unknown-subheader", "misaligned-subheader", "unknown-table-line", "unexpected-number",
    "displaced-actual", "invalid-actual", "invalid-deviation", "invalid-error",
    "missing-lower-tolerance", "missing-detail-line", "orphan-detail-line",
])
def test_malformed_page_carries_source_issue(tmp_path, options):
    report = parse_cmm(_pdf(tmp_path / "sample.pdf", options))

    assert report.issues
    assert any("page 1" in issue.lower() for issue in report.issues)


@pytest.mark.parametrize("second_page", [
    {"page": "Page 1 of 2"},
    {"page": "Page 2 of 3"},
    {"page": "Page 2 of 2", "units": "cm"},
    {"page": "Page 2 of 2", "identity": "Drawing No.: AM-SYN-002  Issue No.: A  Serial No.: SYN-001"},
    {"page": "Page 2 of 2", "identity": "Drawing No.: AM-SYN-001  Issue No.: B  Serial No.: SYN-001"},
    {"page": "Page 2 of 2", "identity": "Drawing No.: AM-SYN-001  Issue No.: A  Serial No.: SYN-002"},
    {"page": "Page 2 of 2", "marker": ""},
], ids=["repeated-page", "conflicting-count", "units", "drawing", "revision", "serial", "unknown-page"])
def test_fails_closed_when_a_later_page_disagrees_or_cannot_be_read(tmp_path, second_page):
    source = _pdf(tmp_path / "sample.pdf", {"page": "Page 1 of 2"}, second_page)

    report = parse_cmm(source)
    assert len(report.records) >= 1
    assert any("page 2" in issue.lower() for issue in report.issues)


def test_malformed_first_record_does_not_consume_second_record_start(tmp_path):
    source = _pdf(tmp_path / "sample.pdf", {
        "details": _replace(VALUES, 30, "13"), "extra": DETAILS, "extra_y": 664,
    })
    report = parse_cmm(source)

    assert report.issues
    assert [record.dim_no for record in report.records] == ["13"]
    assert report.records[0].visual_lines == (8, 9)


def test_fails_closed_when_pdf_is_corrupt(tmp_path):
    source = tmp_path / "corrupt.pdf"
    source.write_bytes(b"not a PDF")

    report = parse_cmm(source)
    assert report.records == ()
    assert report.issues
    assert report.sha256 == sha256(source.read_bytes()).hexdigest()


def test_fails_closed_when_pdf_is_truncated(tmp_path):
    source = _pdf(tmp_path / "truncated.pdf", {})
    source.write_bytes(source.read_bytes().rstrip().removesuffix(b"%%EOF"))

    report = parse_cmm(source)
    assert report.issues


@pytest.mark.parametrize("password", ["inspectors-only", ""])
def test_fails_closed_when_pdf_is_encrypted(tmp_path, password):
    source = _pdf(tmp_path / "encrypted.pdf", {}, encrypt=StandardEncryption(
        password, ownerPassword="quality-owner", canCopy=1,
    ))

    report = parse_cmm(source)
    assert report.records == ()
    assert any("encrypt" in issue.lower() for issue in report.issues)
