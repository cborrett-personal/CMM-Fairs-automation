"""Verify the public two-file transfer against independently authored documents."""

from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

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
