"""Verify the public two-file transfer against independently authored documents."""

from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
from PIL import Image, ImageDraw
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.service import transfer
from tools.generate_fixtures import make_pdf, make_workbook


FIXTURES = Path(__file__).parent / "fixtures"
NS = {"sheet": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _review_rows(workbook):
    review = workbook["CMM Review"]
    assert review.sheet_state == "visible"
    headings = [cell.value for cell in review[8]]
    return [
        dict(zip(headings, values, strict=True))
        for values in review.iter_rows(min_row=9, values_only=True)
        if values[0] is not None
    ]


@pytest.mark.parametrize(
    ("name", "sheet_name", "result", "tool", "next_result", "next_tool", "preserved"),
    [
        (
            "form3-candidate.xlsx", "AS9102 Form 3", "G17", "J17", "G18", "J18",
            ("G19", "J19", "G20", "J20", "G21", "J21"),
        ),
        (
            "form3-v512.xlsx", "Sheet1", "F17", "I17", "F18", "I18",
            ("F19", "I19", "F20", "I20", "F21", "I21"),
        ),
    ],
)
def test_transfers_one_diameter_and_reviews_each_other_entry(
    tmp_path, name, sheet_name, result, tool, next_result, next_tool, preserved
):
    form3 = FIXTURES / name
    pdf = FIXTURES / "geopak.pdf"
    original_hashes = (sha256(form3.read_bytes()).hexdigest(), sha256(pdf.read_bytes()).hexdigest())
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, pdf, output)

    assert outcome.output_path == output
    assert outcome.transferred == 1
    assert outcome.blocked is False
    assert outcome.review_count == 1
    assert outcome.kept_existing == 3
    draft = load_workbook(output)
    sheet = draft[sheet_name]
    assert sheet[result].value == "10.0042"
    assert sheet[result].data_type == "s"
    assert sheet[tool].value == "CMM"
    assert sheet[next_result].value is None
    assert sheet[next_tool].value is None
    assert tuple(sheet[cell].value for cell in preserved) == (
        "25.0500", "Vernier", 0, "CMM", '=IF(1=1,"","x")', "CMM",
    )
    assert (sha256(form3.read_bytes()).hexdigest(), sha256(pdf.read_bytes()).hexdigest()) == original_hashes

    ledger = _review_rows(draft)
    assert len(ledger) == 6
    written = [row for row in ledger if row["Value written"] == "10.0042"]
    assert len(written) == 1
    evidence = written[0]
    assert evidence["Status"] == "TRANSFERRED"
    assert str(evidence["Char No."]) == "12"
    assert evidence["Destination"].replace("'", "").endswith(f"{sheet_name}!{result}")
    assert evidence["Report"] == "geopak.pdf"
    assert evidence["Report SHA256"] == original_hashes[1]
    assert str(evidence["PDF page"]) == "1"
    assert str(evidence["CMM line"]) == "100"
    assert str(evidence["Element No."]) == "1"
    assert evidence["Visual lines"].replace("–", "-") == "7-8"
    assert evidence["Source column"] == "Actual"
    assert evidence["Source value"] == "10.0042"
    assert "WITHIN_LIMITS" in evidence["Validation"]
    assert evidence["Rule"]

    ambiguous = [row for row in ledger if str(row["Char No."]) == "13"]
    assert {(str(row["CMM line"]), row["Source value"]) for row in ambiguous} == {
        ("110", "5.0040"), ("120", "5.0060"),
    }
    assert all("AMBIGUOUS_DIM_NUMBER" in row["Reason"] for row in ambiguous)
    assert all(row["Status"] == "NEEDS_REVIEW" for row in ambiguous)
    assert all(row["Value written"] in (None, "") for row in ambiguous)
    retained = [row for row in ledger if str(row["Char No."]) in {"14", "15", "16"}]
    assert sorted(str(row["Char No."]) for row in retained) == ["14", "15", "16"]
    assert all(row["Value written"] in (None, "") for row in retained)
    assert all(row["Status"] == "KEPT_EXISTING" for row in retained)


def test_finds_renamed_reordered_sheet_and_shifted_columns(tmp_path):
    def add_cover_sheet(workbook, _form):
        workbook.create_sheet("Cover", index=0)["A1"] = "Synthetic inspection lot"

    form3 = make_workbook(tmp_path / "shifted.xlsx", shifted=True, mutate=add_cover_sheet)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 1
    draft = load_workbook(output)
    assert draft.worksheets[2].title == "Inspection lot draft"
    assert draft["Inspection lot draft"]["I21"].value == "10.0042"
    assert draft["Inspection lot draft"]["L21"].value == "CMM"
    assert draft["Metadata"]["D3"].value == "=D2*2"


def _assert_no_candidate_writes(output):
    draft = load_workbook(output)
    sheet = draft["AS9102 Form 3"]
    assert all(sheet[cell].value is None for cell in ("G17", "J17", "G18", "J18"))
    assert "CMM Review" in draft.sheetnames
    return draft


@pytest.mark.parametrize(
    "headers",
    [
        {"drawing": "Drawing No.: AM-SYN-009"},
        {"drawing": "Part Number: AM-SYN-001"},
        {"revision": "Issue No.: B"},
        {"serial": "Serial No.: SYN-002"},
    ],
    ids=("drawing-conflict", "part-is-not-drawing", "revision-conflict", "serial-conflict"),
)
def test_unverified_document_identity_blocks_all_writes(tmp_path, headers):
    pdf = make_pdf(tmp_path / "identity.pdf", header_overrides=headers)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked is True
    assert outcome.transferred == 0
    _assert_no_candidate_writes(output)


def test_missing_revision_and_serial_warn_without_blocking_eligible_transfer(tmp_path):
    pdf = make_pdf(
        tmp_path / "drawing-only.pdf", header_overrides={"revision": "", "serial": ""}
    )
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked is False
    assert outcome.transferred == 1
    draft = load_workbook(output)
    warnings = [row["Reason"] for row in _review_rows(draft) if row["Status"] == "WARNING"]
    assert any("revision" in warning.lower() for warning in warnings)
    assert any("serial" in warning.lower() for warning in warnings)
    assert draft["AS9102 Form 3"]["G17"].value == "10.0042"


def test_later_page_identity_conflict_blocks_valid_first_page(tmp_path):
    pdf = make_pdf(
        tmp_path / "conflict.pdf",
        page_break_at=3,
        next_header_overrides={"serial": "Serial No.: SYN-002"},
    )
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked is True
    assert outcome.transferred == 0
    draft = _assert_no_candidate_writes(output)
    assert any("conflicting serial" in row["Reason"] for row in _review_rows(draft))


def test_unreferenced_worksheet_cannot_supply_form_identity(tmp_path):
    def mutate(workbook, form):
        form["B3"] = '=CONCAT("OTHER","-DRAWING")'
        archived = workbook.create_sheet("Archived order")
        archived.sheet_state = "hidden"
        archived["A3"], archived["B3"] = "Drawing Number", "AM-SYN-001"

    source = make_workbook(tmp_path / "archived-identity.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, FIXTURES / "geopak.pdf", output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("WORKBOOK_METADATA_UNVERIFIED" in row["Reason"] and "B3" in row["Reason"] for row in rows)


def test_unverified_present_revision_blocks_while_absent_revision_can_warn(tmp_path):
    def mutate(_, form):
        form["B4"] = '=CONCAT("B", "1")'

    source = make_workbook(tmp_path / "formula-revision.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, FIXTURES / "geopak.pdf", output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("WORKBOOK_METADATA_UNVERIFIED: revision" in row["Reason"] for row in rows)


def test_number_format_on_identity_reference_cannot_verify_its_raw_value(tmp_path):
    def mutate(workbook, form):
        workbook["Metadata"]["A2"] = 12
        form["B3"].number_format = "0000"

    source = make_workbook(tmp_path / "formatted-identity.xlsx", mutate=mutate)
    pdf = make_pdf(tmp_path / "drawing-12.pdf", header_overrides={"drawing": "Drawing No.: 12"})
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, pdf, output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("WORKBOOK_METADATA_UNVERIFIED: drawing" in row["Reason"] for row in rows)


def test_competing_adjacent_identity_values_are_ambiguous(tmp_path):
    def mutate(_, form):
        form["A3"], form["B3"] = "1. Part Number", "AM-SYN-001"
        form["A4"], form["B4"] = "DIFFERENT-PART", None

    source = make_workbook(tmp_path / "ambiguous-part.xlsx", mutate=mutate)
    pdf = make_pdf(tmp_path / "part.pdf", header_overrides={"drawing": "Part Number: AM-SYN-001"})
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, pdf, output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("WORKBOOK_METADATA_AMBIGUOUS" in row["Reason"] and "DIFFERENT-PART" in row["Reason"] for row in rows)


def test_merged_and_stacked_metadata_uses_its_explicit_cell_reference(tmp_path):
    def mutate(workbook, form):
        form["A3"], form["B3"] = None, None
        form["D3"] = "Drawing Number"
        form.merge_cells("D3:E3")
        form["D4"] = "=Metadata!A2"
        form["F3"], form["F4"] = "Part Number", "PART-A"
        workbook["Metadata"].sheet_state = "hidden"
        workbook.active = form

    source = make_workbook(tmp_path / "stacked.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, FIXTURES / "geopak.pdf", output)

    assert not outcome.blocked and outcome.transferred == 1
    assert load_workbook(output)["AS9102 Form 3"]["G17"].value == "10.0042"


def test_unverified_numeric_char_format_cannot_authorize_raw_number(tmp_path):
    def mutate(_, form):
        form["C17"].number_format = "0000"

    source = make_workbook(tmp_path / "formatted-char.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, FIXTURES / "geopak.pdf", output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("UNVERIFIED_CHAR_NO_FORMAT" in row["Reason"] for row in rows)


def test_unverified_numeric_char_format_cannot_hide_a_duplicate_visible_key(tmp_path):
    def mutate(_, form):
        form["C17"].number_format = "0000"
        form["C18"], form["F18"] = "0012", form["F17"].value

    source = make_workbook(tmp_path / "duplicate-visible-char.xlsx", mutate=mutate)
    pdf = make_pdf(tmp_path / "dim-0012.pdf", record_overrides={0: {"dim": "0012"}})
    output = tmp_path / "draft.xlsx"
    outcome = transfer(source, pdf, output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("UNVERIFIED_CHAR_NO_FORMAT" in row["Reason"] for row in rows)


@pytest.mark.parametrize("first_identifier", ["Part Number: UNRELATED", ""], ids=["disconnected", "unidentified"])
def test_measurement_page_needs_linked_primary_identity(tmp_path, first_identifier):
    pdf = make_pdf(
        tmp_path / "unlinked-pages.pdf", page_break_at=1,
        header_overrides={"drawing": first_identifier, "revision": "", "serial": ""},
        next_header_overrides={"drawing": "Drawing No.: AM-SYN-001"},
    )
    output = tmp_path / "draft.xlsx"
    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked and outcome.transferred == 0
    rows = _review_rows(_assert_no_candidate_writes(output))
    assert any("PDF_PAGE_IDENTITY" in row["Reason"] and "page 1" in row["Reason"].lower() for row in rows)


def test_measurement_page_can_link_via_explicit_labelled_pair_on_another_page(tmp_path):
    pdf = make_pdf(
        tmp_path / "linked-pages.pdf", page_break_at=1,
        header_overrides={"drawing": "Part Number: PART-A"},
        next_header_overrides={"drawing": "Part Number: PART-A  Drawing No.: AM-SYN-001"},
    )
    output = tmp_path / "draft.xlsx"
    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert not outcome.blocked and outcome.transferred == 1
    assert load_workbook(output)["AS9102 Form 3"]["G17"].value == "10.0042"


@pytest.mark.parametrize("image_location", ["header-logo", "actual-heading-overlay", "second-diameter-in-table"])
def test_pdf_image_blocks_only_when_it_intersects_measurement_table(tmp_path, image_location):
    pdf = tmp_path / "image-report.pdf"
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=True)
    canvas.setFont("Helvetica", 9)
    for y, label in ((810, "GEOPAK"), (796, "Measurement Report"),
                     (780, "Drawing No.: AM-SYN-001  Issue No.: A  Serial No.: SYN-001"),
                     (766, "Units: mm  Page 1 of 1")):
        canvas.drawString(30, y, label)
    for y, row in (
        (740, ("Dim", "Line", "Element name", "Nominal", "Upper tol.", "Actual", "Deviation")),
        (728, ("No.", "El.no.", "Characteristic", "", "Lower tol.", "", "Error")),
        (688, ("12", "100", "CIRCLE_1", "10.000", "+0.010", "10.0042", "0.0042")),
        (676, ("", "1", "Diameter", "", "-0.000", "", "")),
    ):
        for x, token in zip((30, 65, 100, 280, 350, 420, 490), row, strict=True):
            canvas.drawString(x, y, token)
    if image_location == "second-diameter-in-table":
        image = Image.new("RGB", (510, 26), "white")
        draw = ImageDraw.Draw(image)
        draw.text((0, 0), "12    200    CIRCLE_7                    10.000    +0.010    10.0089    0.0089", fill="black")
        draw.text((0, 12), "      7      Diameter                             -0.000", fill="black")
        canvas.drawInlineImage(image, 30, 630)
    elif image_location == "actual-heading-overlay":
        image = Image.new("RGB", (60, 15), "white")
        ImageDraw.Draw(image).text((1, 0), "Error", fill="black")
        canvas.drawInlineImage(image, 420, 737)
    else:
        image = Image.new("RGB", (36, 16), "#204960")
        canvas.drawInlineImage(image, 520, 800)
    canvas.save()
    output = tmp_path / "draft.xlsx"
    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked is (image_location != "header-logo")
    if image_location != "header-logo":
        assert outcome.transferred == 0
        rows = _review_rows(_assert_no_candidate_writes(output))
        assert any("PDF_TABLE_IMAGE_UNVERIFIED" in row["Reason"] and "page 1" in row["Reason"].lower() for row in rows)
    else:
        assert outcome.transferred == 1
        assert load_workbook(output)["AS9102 Form 3"]["G17"].value == "10.0042"


def test_complete_report_preserves_source_page_after_page_break(tmp_path):
    pdf = make_pdf(
        tmp_path / "two-pages.pdf",
        record_overrides={
            0: {"dim": "13", "nominal": "5.000", "lower": "-0.010", "actual": "5.0040"},
            2: {
                "dim": "12", "nominal": "10.000", "lower": "-0.000",
                "actual": "+10.0042", "deviation": "0.0042",
            },
        },
        page_break_at=2,
    )
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.transferred == 1
    draft = load_workbook(output)
    assert draft["AS9102 Form 3"]["G17"].value == "+10.0042"
    [evidence] = [row for row in _review_rows(draft) if row["Status"] == "TRANSFERRED"]
    assert str(evidence["PDF page"]) == "2"
    assert str(evidence["CMM line"]) == "120"
    assert evidence["Visual lines"].replace("–", "-") == "7-8"
    assert evidence["Source value"] == "+10.0042"


@pytest.mark.parametrize(
    "report_edit",
    [
        {"record_overrides": {5: {"actual": "1.0x"}}},
        {"record_overrides": {5: {"lower": ""}}},
        {"header_overrides": {"page": "Page 1 of 2"}},
        {"extra_line": "Unrecognized record at the end of the report"},
    ],
    ids=("malformed-number", "incomplete-record", "missing-page", "unknown-table-content"),
)
def test_incomplete_report_blocks_even_valid_first_record(tmp_path, report_edit):
    pdf = make_pdf(tmp_path / "malformed.pdf", **report_edit)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.blocked is True
    assert outcome.transferred == 0
    _assert_no_candidate_writes(output)


@pytest.mark.parametrize(
    ("actual", "deviation", "validation"),
    [
        ("10.0101", "0.0101", "OUT_OF_TOLERANCE"),
        ("10.0100", "0.0100", "WITHIN_LIMITS"),
    ],
)
def test_verified_actual_transfers_with_inclusive_tolerance_evidence(
    tmp_path, actual, deviation, validation
):
    pdf = make_pdf(
        tmp_path / "limit.pdf", record_overrides={0: {"actual": actual, "deviation": deviation}}
    )
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.transferred == 1
    assert outcome.out_of_tolerance == int(validation == "OUT_OF_TOLERANCE")
    draft = load_workbook(output)
    form = draft["AS9102 Form 3"]
    assert form["G17"].value == actual
    assert form["J17"].value == "CMM"
    assert form["M17"].value is None
    [evidence] = [row for row in _review_rows(draft) if row["Value written"] == actual]
    assert validation in evidence["Validation"]
    assert evidence["Source value"] == actual


@pytest.mark.parametrize(
    ("report_edit", "reason_fragment", "global_block"),
    [
        ({"record_overrides": {0: {"characteristic": "Distance"}}}, "type", False),
        ({"record_overrides": {0: {"nominal": "10.001"}}}, "nominal", False),
        ({"record_overrides": {0: {"upper": "+0.011"}}}, "tolerance", False),
        ({"header_overrides": {"units": "in"}}, "unit", True),
        ({"record_overrides": {0: {"actual": "", "error": "10.0042"}}}, "actual", False),
        ({"record_overrides": {0: {"element": "2"}}}, "element", False),
        ({"record_overrides": {0: {"dim": "", "line": "12", "element": "12"}}}, "no_cmm_record", False),
    ],
    ids=("type", "nominal", "tolerance", "units", "error-is-not-actual", "duplicate-element", "missing-dim"),
)
def test_unverified_measurement_leaves_result_and_tooling_blank(
    tmp_path, report_edit, reason_fragment, global_block
):
    pdf = make_pdf(tmp_path / "source.pdf", **report_edit)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(FIXTURES / "form3-candidate.xlsx", pdf, output)

    assert outcome.transferred == 0
    assert outcome.blocked is global_block
    draft = _assert_no_candidate_writes(output)
    [target] = [row for row in _review_rows(draft) if str(row["Char No."]) == "12"]
    assert reason_fragment in target["Reason"].lower()


def test_multiple_form3_tables_block_destination_selection(tmp_path):
    def add_second_table(workbook, form):
        workbook.copy_worksheet(form).title = "Second Form 3"

    form3 = make_workbook(tmp_path / "ambiguous.xlsx", mutate=add_second_table)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.blocked is True
    assert outcome.transferred == 0
    draft = _assert_no_candidate_writes(output)
    assert draft["Second Form 3"]["G17"].value is None
    assert draft["Second Form 3"]["J17"].value is None


def test_duplicate_target_after_blank_gap_is_not_missed(tmp_path):
    def add_duplicate(_workbook, form):
        form["C24"] = 12
        form["E24"] = "Diameter"
        form["F24"] = "Ø10.000 +0.010/-0.000"
        form.merge_cells("G24:I24")
        form.merge_cells("J24:L24")

    form3 = make_workbook(tmp_path / "gap.xlsx", mutate=add_duplicate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 0
    draft = _assert_no_candidate_writes(output)
    assert draft["AS9102 Form 3"]["G24"].value is None
    assert draft["AS9102 Form 3"]["J24"].value is None


def test_conflicting_tooling_prevents_diameter_write(tmp_path):
    def record_existing_tool(_workbook, form):
        form["J17"] = "Plug gauge"

    form3 = make_workbook(tmp_path / "tool.xlsx", mutate=record_existing_tool)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 0
    draft = load_workbook(output)
    assert draft["AS9102 Form 3"]["G17"].value is None
    assert draft["AS9102 Form 3"]["J17"].value == "Plug gauge"


def test_whitespace_result_is_an_existing_entry(tmp_path):
    def record_existing_result(_workbook, form):
        form["G17"] = " "

    form3 = make_workbook(tmp_path / "whitespace.xlsx", mutate=record_existing_result)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 0
    assert outcome.kept_existing == 4
    draft = load_workbook(output)
    assert draft["AS9102 Form 3"]["G17"].value == " "
    assert draft["AS9102 Form 3"]["J17"].value is None


@pytest.mark.parametrize(
    ("first_merge", "second_merge", "shared_merge"),
    [
        ("G17:I17", "G18:I18", "G17:I18"),
        ("J17:L17", "J18:L18", "J17:L18"),
    ],
    ids=("shared-result", "shared-tooling"),
)
def test_cross_row_destination_merge_prevents_writes(
    tmp_path, first_merge, second_merge, shared_merge
):
    def share_destination(_workbook, form):
        form.unmerge_cells(first_merge)
        form.unmerge_cells(second_merge)
        form.merge_cells(shared_merge)

    form3 = make_workbook(tmp_path / "merged.xlsx", mutate=share_destination)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 0
    _assert_no_candidate_writes(output)


def _form_xml_under_write_boundary(zip_file):
    form = ET.fromstring(zip_file.read("xl/worksheets/sheet2.xml"))
    for row in form.findall("./sheet:sheetData/sheet:row", NS):
        for cell in list(row):
            if cell.get("r") in {"G17", "J17"}:
                row.remove(cell)
    return ET.tostring(form)


def test_draft_preserves_package_payload_outside_approved_writes(tmp_path):
    def add_prior_review(workbook, _form):
        workbook.create_sheet("CMM Review")["A1"] = "Earlier draft review"

    form3 = make_workbook(tmp_path / "original.xlsx", mutate=add_prior_review)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(form3, FIXTURES / "geopak.pdf", output)

    assert outcome.transferred == 1
    permitted_members = {
        "[Content_Types].xml",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        "xl/worksheets/sheet2.xml",
    }
    with ZipFile(form3) as original, ZipFile(output) as draft:
        assert set(original.namelist()) <= set(draft.namelist())
        assert len(set(draft.namelist()) - set(original.namelist())) == 1
        for name in set(original.namelist()) - permitted_members:
            assert original.read(name) == draft.read(name), name
        assert _form_xml_under_write_boundary(original) == _form_xml_under_write_boundary(draft)
    draft = load_workbook(output)
    assert draft["CMM Review"]["A1"].value == "Earlier draft review"
    assert len(draft.sheetnames) == 4
    assert draft.worksheets[-1].sheet_state == "visible"
    original_cell = load_workbook(form3)["AS9102 Form 3"]["G17"]
    draft_cell = draft["AS9102 Form 3"]["G17"]
    assert original_cell.style_id == draft_cell.style_id
    assert original_cell.number_format == draft_cell.number_format


def test_existing_output_cannot_be_overwritten(tmp_path):
    output = tmp_path / "existing.xlsx"
    output.write_bytes(b"existing draft")

    with pytest.raises(FileExistsError):
        transfer(FIXTURES / "form3-candidate.xlsx", FIXTURES / "geopak.pdf", output)

    assert output.read_bytes() == b"existing draft"


@pytest.mark.parametrize("source", ["workbook", "report"])
def test_output_cannot_alias_input(tmp_path, source):
    form3 = tmp_path / "form3.xlsx"
    pdf = tmp_path / "report.pdf"
    copyfile(FIXTURES / "form3-candidate.xlsx", form3)
    copyfile(FIXTURES / "geopak.pdf", pdf)
    output = form3 if source == "workbook" else pdf
    original_bytes = output.read_bytes()

    with pytest.raises(ValueError):
        transfer(form3, pdf, output)

    assert output.read_bytes() == original_bytes


@pytest.mark.parametrize(
    "unsupported_member", ["xl/vbaProject.bin", "_xmlsignatures/sig1.xml"],
    ids=("macro-project", "digital-signature"),
)
def test_unsupported_workbook_package_is_never_published(tmp_path, unsupported_member):
    form3 = tmp_path / "unsupported.xlsx"
    copyfile(FIXTURES / "form3-candidate.xlsx", form3)
    with ZipFile(form3, "a") as package:
        package.writestr(unsupported_member, b"Synthetic unsupported package marker")
    output = tmp_path / "draft.xlsx"

    with pytest.raises(ValueError):
        transfer(form3, FIXTURES / "geopak.pdf", output)

    assert not output.exists()
