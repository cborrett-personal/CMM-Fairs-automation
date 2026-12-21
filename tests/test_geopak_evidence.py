"""Saved synthetic GEOPAK reports covering source-evidence boundaries."""

from contextlib import closing

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.parser import balloon_number, parse_cmm
from am_cmm.service import transfer
from test_geopak_layout import _DETAIL_HEADINGS, _HEADINGS, _HEIGHT, _text
from tools.generate_balloon_text_demo import make_balloon_workbook


def _report(path, *pages, version="4.3.2", units="", drawings=None):
    canvas = Canvas(str(path), pagesize=(595, _HEIGHT), invariant=True)
    for number, rows in enumerate(pages, 1):
        canvas.setFont("Helvetica", 9)
        if number == 1:
            canvas.drawCentredString(298, _HEIGHT - 35, "Measurement Report")
        drawing = drawings[number - 1] if drawings else "TEST-K71"
        for top, left, right in (
            (53, "Date / time: 2032-05-02", "Customer: Meadow Fabrication"),
            (70, f"Drawing No.: {drawing}", "Serial No.: SAMPLE-Z"),
            (87, "Issue No.: B", "Inspector: Test Operator"),
            (104, "Title: Sample housing", "Notes:"),
        ):
            _text(canvas, top, [(31, left), (300, right)])
        if units:
            _text(canvas, 121, [(31, f"Units: {units}")])
        headings = [(x, "Dim." if number > 1 and label == "Dim" else label) for x, label in _HEADINGS]
        _text(canvas, 132, headings)
        _text(canvas, 142, _DETAIL_HEADINGS)
        canvas.setFont("Helvetica", 8)
        for index, fields in enumerate(rows):
            _text(canvas, 165 + index * 10, fields)
        canvas.setFont("Helvetica", 9)
        _text(canvas, 805, [(43, f"GEOPAK CMM repeat mode in MCOSMOS-3 v{version}"),
                            (480, f"- Page {number} of {len(pages)} -")])
        canvas.showPage()
    canvas.save()
    return parse_cmm(path)


def _record(dim, line, feature, element, characteristic, *, axis="", detail_axis=""):
    return [
        [(68, dim), (92, line), (117, feature), (276, axis),
         (303, "7.6000"), (358, "+0.6000"), (411, "+7.71900"), (463, "+0.11900")],
        [(92, element), (117, characteristic), (276, detail_axis), (303, "0.0000" if detail_axis else ""),
         (358, "-0.5000"), (411, "-0.00600" if detail_axis else ""), (463, "+0.00400")],
    ]


def test_formula_calculation_retains_actual_without_element(tmp_path):
    report = _report(tmp_path / "formula.pdf", _record("76", "316", "CALC_WIDTH", "", "Formula calculation"))

    assert report.issues == ()
    assert report.annotations == ()
    record, = report.records
    assert (record.dim_no, record.line_no, record.element_no, record.characteristic) == (
        "76", "316", "", "Formula calculation",
    )
    assert (record.actual, record.deviation, record.error) == ("+7.71900", "+0.11900", "+0.00400")
    assert (record.page, record.visual_lines) == (1, (8, 9))


def test_unrelated_measurement_missing_element_still_reports_an_issue(tmp_path):
    report = _report(tmp_path / "missing-element.pdf", _record("76", "316", "BORE-W", "", "Diameter"))

    assert not report.records
    assert any("invalid measurement detail" in issue for issue in report.issues)


@pytest.mark.parametrize("axis", ["Rxy", "Rzx", "Ryz"])
def test_polar_position_keeps_each_axis_and_its_actual(tmp_path, axis):
    report = _report(tmp_path / "polar.pdf", _record("63", "228", "BORE-R", "32", "Position",
                                                    axis=axis, detail_axis="PH"))

    assert report.issues == ()
    record, = report.records
    assert (record.axis, record.actual, record.detail_axis, record.detail_actual) == (
        axis, "+7.71900", "PH", "-0.00600",
    )
    assert not record.is_scalar


def test_supported_two_component_footer_keeps_page_validation(tmp_path):
    rows = _record("27", "59", "PIN-S", "8", "Diameter")
    assert _report(tmp_path / "v5.pdf", rows, version="5.4").issues == ()
    assert _report(tmp_path / "invalid-version.pdf", rows, version="5").issues


@pytest.mark.parametrize("marker", ["BUB_006", "#BuB _ 006", "# BUB 006"])
def test_full_width_marker_and_manual_payload_keep_raw_spelling(tmp_path, marker):
    rows = [*_record("81", "97", "PIN-U", "52", "Diameter"),
            [(43, marker)], [(43, "R 1.62")], [(43, "PASS x 4")]]
    report = _report(tmp_path / "markers.pdf", rows)

    assert report.issues == ()
    assert [(a.text, a.balloon_label) for a in report.annotations] == [
        (marker, marker), ("R 1.62", marker), ("PASS x 4", marker),
    ]
    assert balloon_number(report.annotations[0].balloon_label) == "006"


def test_manual_reading_and_inability_scope_are_retained_without_marker(tmp_path):
    rows = [[(43, "-9.2380 mm")], [(43, "UNABLE TO CHECK BUB 92-95")],
            *_record("96", "231", "PIN-R", "13", "Diameter")]
    report = _report(tmp_path / "manual-gap.pdf", rows)

    assert report.issues == ()
    assert [(a.text, a.balloon_label) for a in report.annotations] == [
        ("-9.2380 mm", ""), ("UNABLE TO CHECK BUB 92-95", ""),
    ]


def test_balloon_context_survives_validated_page_breaks(tmp_path):
    before = [*_record("23", "121", "PIN-V", "63", "Diameter"), [(43, "BUB_24")]]
    after = [[(43, "+6.91800")], *_record("24", "151", "PIN-Z", "64", "Diameter")]
    report = _report(tmp_path / "carry.pdf", before, after)

    assert report.issues == ()
    assert [(a.page, a.text, a.balloon_label) for a in report.annotations] == [
        (1, "BUB_24", "BUB_24"), (2, "+6.91800", "BUB_24"),
    ]
    record = report.records[1]
    assert (record.page, record.dim_no, record.balloon_label, record.balloon_location) == (
        2, "24", "BUB_24", (1, 10),
    )


def test_keeps_blank_dim_construction_and_possible_continuation_unassigned(tmp_path):
    first = [
        *_record("74", "55", "DATUM_J", "12", "Flatness"),
        *_record("", "55", "DATUM_J", "12", "Position Y"),
        *_record("58", "72", "PIN_T_1", "21", "Position", axis="X", detail_axis="Y"),
    ]
    second = [
        *_record("", "86", "PIN_T_2", "22", "Position", axis="X", detail_axis="Y"),
        *_record("", "93", "OTHER", "24", "Position", axis="X", detail_axis="Y"),
        *_record("60", "93", "OTHER", "12", "Radius"),
        *_record("58", "112", "PIN_T_3", "23", "Position", axis="X", detail_axis="Y"),
    ]
    report = _report(tmp_path / "blank-dims.pdf", first, second)

    assert report.issues == ()
    assert [(r.dim_no, r.element_no, r.blank_dim_context, r.preceding_dim_no) for r in report.records] == [
        ("74", "12", "", ""),
        ("", "12", "possible_construction", "74"),
        ("58", "21", "", ""),
        ("", "22", "possible_continuation", "58"),
        ("", "24", "unidentified", ""),
        ("60", "12", "", ""),
        ("58", "23", "", ""),
    ]


def test_marker_only_page_does_not_pass_as_a_reading(tmp_path):
    report = _report(tmp_path / "unsupported.pdf", [[(43, "#BUB_54")]])

    assert report.issues
    assert not report.records


def test_polar_position_rejects_mixed_cartesian_detail(tmp_path):
    rows = _record("63", "228", "BORE-R", "32", "Position", axis="Rzx", detail_axis="X")
    report = _report(tmp_path / "mixed-axes.pdf", rows)

    assert report.issues
    assert not report.records


def test_label_only_page_can_carry_marker_into_next_page(tmp_path):
    report = _report(tmp_path / "label-page.pdf", [[(43, "#BUB_54")]],
                     _record("54", "59", "PIN-S", "8", "Diameter"))

    assert report.issues == ()
    record, = report.records
    assert (record.balloon_label, record.balloon_location) == ("#BUB_54", (1, 8))


@pytest.mark.parametrize("second_marker", ["BUB_91", "#BuB _ 91"])
def test_legacy_transfer_holds_conflicting_alternate_balloon_payload(tmp_path, second_marker):
    def set_identity(_, sheet):
        sheet["B3"], sheet["B4"], sheet["B5"] = "TEST-K71", "B", "SAMPLE-Z"

    source = make_balloon_workbook(tmp_path / "job.xlsx", mutate=set_identity)
    rows = [*_record("73", "63", "PIN-J", "12", "Diameter"), [(43, "#BUB_91")], [(43, "6.3418")]]
    canonical_pdf = tmp_path / "canonical.pdf"
    _report(canonical_pdf, rows, units="mm")
    canonical = transfer(source, canonical_pdf, tmp_path / "canonical-draft.xlsx")
    with closing(load_workbook(canonical.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value == "6.3418"

    mixed_pdf = tmp_path / "mixed.pdf"
    mixed = _report(mixed_pdf, rows + [[(43, second_marker)], [(43, "6.3598")]], units="mm")
    assert not mixed.issues
    assert [a.balloon_label for a in mixed.annotations] == ["#BUB_91", "#BUB_91", second_marker, second_marker]
    outcome = transfer(source, mixed_pdf, tmp_path / "mixed-draft.xlsx")
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G22"].value is None
        assert book["AS9102 Form 3"]["J22"].value is None
    assert outcome.blocked and outcome.transferred == 0
    assert any("LEGACY_BALLOON_LABEL_UNSUPPORTED" in message for message in outcome.messages)


@pytest.mark.parametrize(("last_feature", "expected_context", "expected_preceding_dim"), [
    ("PIN_H_3", "possible_continuation", "64"),
    ("PIN_H_2", "unidentified", ""),
])
def test_blank_dim_candidate_follows_adjacent_record_across_page(tmp_path, last_feature, expected_context, expected_preceding_dim):
    first = [
        *_record("64", "125", "PIN_H_1", "61", "Position", axis="X", detail_axis="Y"),
        *_record("", "136", "PIN_H_2", "62", "Position", axis="X", detail_axis="Y"),
    ]
    second = _record("", "147", last_feature, "63", "Position", axis="X", detail_axis="Y")
    report = _report(tmp_path / "sequence.pdf", first, second)

    assert report.issues == ()
    assert [(r.dim_no, r.blank_dim_context, r.preceding_dim_no) for r in report.records] == [
        ("64", "", ""),
        ("", "possible_continuation", "64"),
        ("", expected_context, expected_preceding_dim),
    ]


def test_conflicting_drawing_does_not_inherit_page_context(tmp_path):
    before = [*_record("54", "59", "PIN-S", "8", "Diameter"), [(43, "#BUB_55")]]
    after = [[(43, "7.71830")], *_record("55", "60", "PIN-T", "9", "Diameter")]
    report = _report(tmp_path / "conflicting-drawing.pdf", before, after,
                     drawings=("TEST-K71", "TEST-OTHER"))

    assert any("conflicting drawing" in issue for issue in report.issues)
    record = report.records[1]
    assert (record.balloon_label, record.balloon_location) == ("", None)
    assert report.annotations[-1].balloon_label == ""


def test_blank_dim_context_does_not_follow_invalid_diameter(tmp_path):
    numbered = _record("74", "41", "BORE_S_1", "21", "Diameter")
    numbered[0] = [(left, value) for left, value in numbered[0] if left != 303]
    following = _record("", "52", "BORE_S_2", "22", "Diameter")
    report = _report(tmp_path / "invalid-preceding-diameter.pdf", numbered + following)

    assert any("missing diameter nominal" in issue for issue in report.issues)
    record = report.records[-1]
    assert (record.dim_no, record.blank_dim_context, record.preceding_dim_no) == ("", "unidentified", "")
