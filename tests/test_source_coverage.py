"""Transfer coverage partitions distinct readings and measurement targets."""

from contextlib import closing
from dataclasses import replace

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm.service import plan_transfer, transfer
from tools.generate_balloon_text_demo import _record
from tools.generate_fixtures import make_workbook
from tools.generate_template_demo import _header, _text

from test_annotation_policy import form_report, payload, reading, target


def _coverage(plan):
    return {key.removeprefix("coverage_"): value for key, value in plan.metadata.items()
            if key.startswith("coverage_")}


def test_coverage_counts_payloads_and_records_once_despite_multiple_review_rows():
    targets = [
        replace(target("42", "Diameter"), requirement="Ø10.000 +0.010/-0.000"),
        target("43", "Angle", 18),
        target("44", "Distance", 19, result=0),
        target("45A", "Distance", 20),
        target("45B", "Distance", 21),
        target("46", "Note", 22),
        target("47", "Position", 23),
        target("50", "Note", 24),
    ]
    annotations = (
        payload("44.0752°", label="#BUB_43")
        + payload("5.1000", label="#BUB_44")
        + payload("5.1000", label="#BUB_45")
        + payload("5.1000", label="#BUB_45", page=3)
        + payload("PASS", label="#BUB_46")
        + payload(".001", label="#BUB_99")
        + (payload(label="#BUB_50")[0],)
    )
    records = (reading(), reading("48"), reading("48"))

    plan = plan_transfer(*form_report(targets, annotations, records=records))

    assert _coverage(plan) == {
        "status": "INCOMPLETE",
        "machine_records": "3", "annotation_payloads": "6", "source_total": "9",
        "source_copied": "2", "source_retained_unverified": "1",
        "source_held": "3", "source_orphans": "3",
        "target_total": "7", "target_written": "2", "target_existing": "1",
        "target_blank": "4", "note_rows": "1",
    }


def test_complete_coverage_can_still_require_quality_review():
    plan = plan_transfer(*form_report([target(), target("50", "Note", 18)], payload()))

    assert _coverage(plan) == {
        "status": "COMPLETE",
        "machine_records": "0", "annotation_payloads": "1", "source_total": "1",
        "source_copied": "1", "source_retained_unverified": "0",
        "source_held": "0", "source_orphans": "0",
        "target_total": "1", "target_written": "1", "target_existing": "0",
        "target_blank": "0", "note_rows": "1",
    }
    assert plan.metadata["validation_review"] == "1"


def test_populated_measurement_target_does_not_verify_retained_source():
    plan = plan_transfer(*form_report([target(result="same as report")], payload()))

    coverage = _coverage(plan)
    assert coverage["status"] == "INCOMPLETE"
    assert coverage["source_retained_unverified"] == coverage["target_existing"] == "1"
    assert coverage["source_copied"] == coverage["target_blank"] == "0"


def test_machine_source_claimed_by_blank_and_existing_targets_is_held_once():
    record = replace(reading(), element_name="42A")
    plan = plan_transfer(*form_report(
        [target(kind="Diameter", result=0), target("42A", "Diameter", 18)], (),
        records=(record,),
    ))

    coverage = _coverage(plan)
    assert coverage["source_total"] == coverage["source_held"] == "1"
    assert coverage["source_retained_unverified"] == coverage["source_orphans"] == "0"
    assert coverage["target_existing"] == coverage["target_blank"] == "1"


def test_ambiguous_machine_readings_do_not_count_as_retained_for_one_existing_result():
    plan = plan_transfer(*form_report(
        [target(kind="Diameter", result=0)], (),
        records=(reading(), replace(reading(), line_no="220", actual="10.0060")),
    ))

    coverage = _coverage(plan)
    assert coverage["source_held"] == "2"
    assert coverage["source_retained_unverified"] == coverage["source_orphans"] == "0"
    assert coverage["target_existing"] == "1"


def test_existing_target_without_source_cannot_establish_complete_coverage():
    plan = plan_transfer(*form_report([target("43", row=18, result=0), target()], payload()))

    coverage = _coverage(plan)
    assert coverage["source_copied"] == coverage["source_total"] == "1"
    assert coverage["target_existing"] == "1"
    assert coverage["target_blank"] == "0"
    assert coverage["status"] == "INCOMPLETE"


def test_document_block_prevents_complete_coverage_without_blank_measurement_rows():
    form, report = form_report([target(kind="Note")], ())
    plan = plan_transfer(form, replace(report, issues=("malformed synthetic report",)))

    coverage = _coverage(plan)
    assert coverage["status"] == "INCOMPLETE"
    assert coverage["source_total"] == coverage["target_total"] == "0"
    assert coverage["note_rows"] == "1"


def _transfer_form_with_source_less_note(tmp_path, *, display_format="General", result=None, inherited=None):
    def edit(_book, form):
        form["B3"], form["B5"] = "SYN-DWG-482", "SYN-SN-614"
        form["E18"], form["F18"], form["G18"] = "Note", "Synthetic note", result
        form["E18"].number_format = display_format
        if inherited:
            form["C18"].number_format = "0"
            form["F18"].number_format = "@"
            form["E17"].number_format = "@"
            if inherited == "row":
                form.row_dimensions[18].number_format = '0;0;0;"Distance"'
            else:
                form.column_dimensions["E"].number_format = '0;0;0;"Distance"'
        for row in (19, 20, 21):
            form[f"C{row}"] = None

    source = make_workbook(tmp_path / "form.xlsx", mutate=edit)
    pdf = tmp_path / "report.pdf"
    canvas = Canvas(str(pdf), pagesize=(595, 842), invariant=True)
    top = _header(canvas, 1, serial="SYN-SN-614", units="mm")
    _record(canvas, top, "12", "240", "31", "Diameter", "10.000", "10.0042", "+0.010", "-0.000")
    _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 1 -")))
    canvas.showPage()
    canvas.save()
    return transfer(source, pdf, tmp_path / "draft.xlsx")


def _review_of_char_13(book):
    review = book.worksheets[-1]
    headers = [cell.value for cell in review[8]]
    [row] = [dict(zip(headers, values, strict=True))
             for values in review.iter_rows(min_row=9, values_only=True) if values[1] == "13"]
    return row


def test_unverified_note_display_is_included_in_measurement_coverage(tmp_path):
    outcome = _transfer_form_with_source_less_note(tmp_path, display_format='0;0;0;"Distance"')

    assert outcome.transferred == 1
    coverage = outcome.coverage
    assert coverage["status"] == "INCOMPLETE"
    assert coverage["target_total"] == 2
    assert coverage["target_blank"] == 1
    assert coverage["note_rows"] == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value is None
        row = _review_of_char_13(book)
        assert row["Status"] == "NEEDS_REVIEW"
        assert "UNVERIFIED_REQUIREMENT_FORMAT" in row["Reason"]


@pytest.mark.parametrize("inherited", ["row", "column"])
def test_inherited_note_type_format_cannot_make_coverage_complete(tmp_path, inherited):
    outcome = _transfer_form_with_source_less_note(tmp_path, inherited=inherited)
    assert outcome.transferred == 1
    assert outcome.coverage["status"] == "INCOMPLETE"
    assert outcome.coverage["target_total"] == 2 and outcome.coverage["target_blank"] == 1
    assert outcome.coverage["note_rows"] == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert "UNVERIFIED_REQUIREMENT_FORMAT" in _review_of_char_13(book)["Reason"]


@pytest.mark.parametrize("existing", [None, "Retained inspector note"])
def test_literal_note_without_source_has_its_own_review_status(tmp_path, existing):
    outcome = _transfer_form_with_source_less_note(tmp_path, result=existing)

    assert outcome.review_count == 0
    assert outcome.coverage["status"] == "COMPLETE"
    assert outcome.coverage["target_total"] == 1
    assert outcome.coverage["target_existing"] == outcome.coverage["target_blank"] == 0
    assert outcome.coverage["note_rows"] == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value == existing
        assert _review_of_char_13(book)["Status"] == "NOTE"
