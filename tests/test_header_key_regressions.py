"""Exercise workbook identity and characteristic keys through the transfer service."""

from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.formula import ArrayFormula
import pytest

from am_cmm.service import transfer
from tools.generate_fixtures import make_workbook


PDF = Path(__file__).parent / "fixtures" / "geopak.pdf"


def _review_reasons(draft):
    review = draft["CMM Review"]
    assert review.sheet_state == "visible"
    return [cell.value for (cell,) in review.iter_rows(min_row=9, min_col=5, max_col=5) if cell.value]


@pytest.mark.parametrize(
    ("layout", "shifted", "sheet_name", "result", "tooling", "body_row"),
    [
        ("candidate", False, "AS9102 Form 3", "G17", "J17", 24),
        ("v512", False, "Sheet1", "F17", "I17", 24),
        ("candidate", True, "Inspection lot draft", "I21", "L21", 28),
    ],
)
def test_body_label_cannot_supply_missing_drawing(tmp_path, layout, shifted, sheet_name, result, tooling, body_row):
    def mutate(_, form):
        form["B3"] = None
        form[f"N{body_row}"] = "Drawing Number"
        form[f"O{body_row}"] = "AM-SYN-001"

    source = make_workbook(tmp_path / "form.xlsx", layout, shifted=shifted, mutate=mutate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 0
    assert outcome.blocked
    draft = load_workbook(output)
    assert draft[sheet_name][result].value is None
    assert draft[sheet_name][tooling].value is None
    assert any("no verified common drawing or part identifier" in reason for reason in _review_reasons(draft))


@pytest.mark.parametrize("crossing", ["adjacent heading row", "label merge", "value merge"])
def test_metadata_pair_cannot_cross_discovered_heading_row(tmp_path, crossing):
    def mutate(_, form):
        form["A3"] = None
        form["B3"] = None
        form["N15"] = "Drawing Number"
        if crossing == "adjacent heading row":
            form["N16"] = "AM-SYN-001"
        else:
            form["O15"] = "AM-SYN-001"
            form.merge_cells("N15:N16" if crossing == "label merge" else "O15:O16")

    source = make_workbook(tmp_path / "form.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 0
    assert outcome.blocked
    draft = load_workbook(output)
    assert draft["AS9102 Form 3"]["G17"].value is None
    assert draft["AS9102 Form 3"]["J17"].value is None
    assert any("no verified common drawing or part identifier" in reason for reason in _review_reasons(draft))


@pytest.mark.parametrize(
    ("label", "value", "merge"),
    [
        pytest.param("N24", "O24", None, id="body-label"),
        pytest.param("N15", "N16", None, id="value-on-heading-row"),
        pytest.param("N15", "N17", "N15:N16", id="merged-label-with-value-below-heading"),
        pytest.param("N15", "O15", "O15:O16", id="merged-value-crossing-heading"),
    ],
)
def test_conflicting_measurement_units_still_block_writes_anywhere_on_form(tmp_path, label, value, merge):
    def mutate(_, form):
        form[label] = "Measurement Units"
        form[value] = "in"
        if merge:
            form.merge_cells(merge)

    source = make_workbook(tmp_path / "form.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 0
    assert outcome.blocked
    draft = load_workbook(output)
    form = draft["AS9102 Form 3"]
    assert form["G17"].value is None
    assert form["J17"].value is None
    assert any("competing values for units" in reason and f"AS9102 Form 3!{value}" in reason
               for reason in _review_reasons(draft))


@pytest.mark.parametrize(
    ("shifted", "formula"),
    [(False, "=Metadata!A2"), (True, "=Metadata!A2"), (False, "=P24")],
)
def test_explicit_header_identity_reference_works_with_conflicting_body_label(tmp_path, shifted, formula):
    label, value = ("N18", "O18") if shifted else ("A3", "B3")
    sheet_name = "Inspection lot draft" if shifted else "AS9102 Form 3"
    result, tooling = ("I21", "L21") if shifted else ("G17", "J17")
    body_row = 28 if shifted else 24

    def mutate(_, form):
        form["A3"] = None
        form["B3"] = None
        form[label] = "Drawing Number"
        form[value] = formula
        form[f"N{body_row}"] = "Drawing Number"
        form[f"O{body_row}"] = "AM-SYN-999"
        form[f"P{body_row}"] = "AM-SYN-001"

    source = make_workbook(tmp_path / "form.xlsx", shifted=shifted, mutate=mutate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 1
    assert not outcome.blocked
    draft = load_workbook(output)
    form = draft[sheet_name]
    assert form[value].value == formula
    assert form[result].value == "10.0042"
    assert form[tooling].value == "CMM"


@pytest.mark.parametrize("formula", ["=C17", "=SUM(C17)"])
def test_formula_characteristic_number_blocks_all_writes(tmp_path, formula):
    def mutate(_, form):
        form["C22"] = formula
        form["E22"] = "Diameter"
        form["F22"] = "Ø10.000 +0.010/-0.000"
        form.merge_cells("G22:I22")
        form.merge_cells("J22:L22")

    source = make_workbook(tmp_path / "form.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"
    original_workbook, original_pdf = source.read_bytes(), PDF.read_bytes()

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 0
    assert outcome.blocked
    draft = load_workbook(output)
    form = draft["AS9102 Form 3"]
    assert all(form[cell].value is None for cell in ("G17", "J17", "G22", "J22"))
    assert form["C17"].value == 12
    assert form["C22"].value == formula
    assert source.read_bytes() == original_workbook
    assert PDF.read_bytes() == original_pdf
    assert any("AS9102 Form 3!C22" in reason and "formula" in reason and "duplicate" in reason
               for reason in _review_reasons(draft))


@pytest.mark.parametrize("stored_value", [None, 12])
def test_formula_range_blocks_writes_without_treating_stored_value_as_key(tmp_path, stored_value):
    def mutate(_, form):
        form["B22"] = ArrayFormula("B22:C22", "={1,12}")
        form["C22"] = stored_value
        form["E22"] = "Diameter"
        form["F22"] = "Ø10.000 +0.010/-0.000"

    source = make_workbook(tmp_path / "form.xlsx", mutate=mutate)
    output = tmp_path / "draft.xlsx"

    outcome = transfer(source, PDF, output)

    assert outcome.transferred == 0
    assert outcome.blocked
    draft = load_workbook(output)
    form = draft["AS9102 Form 3"]
    assert form["G17"].value is None
    assert form["J17"].value is None
    assert form["B22"].value.ref == "B22:C22"
    assert form["C22"].value == stored_value
    assert any("AS9102 Form 3!C22" in reason and "formula" in reason and "duplicate" in reason
               for reason in _review_reasons(draft))
    assert not any("DUPLICATE_CHAR_NO" in reason for reason in _review_reasons(draft))
