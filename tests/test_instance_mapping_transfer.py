"""Normal-importer saved-workbook tests for explicitly scoped instance rules."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from am_cmm.desktop import transfer_with_record
from am_cmm.parser import parse_cmm
from tools.generate_instance_mapping_demo import make_instance_report, make_instance_workbook, synthetic_mapping_record


def _run(tmp_path, *, layout="candidate", record_edit=None, workbook_edit=None, report_options=None, ordered_machine=False, explicit_text=False, with_record=True):
    source = make_instance_workbook(tmp_path / "job.xlsx", layout, mutate=workbook_edit)
    report = make_instance_report(tmp_path / "report.pdf", **(report_options or {}))
    assert not parse_cmm(report).issues
    decision = synthetic_mapping_record(source, report, ordered_machine=ordered_machine, explicit_text=explicit_text)
    if record_edit:
        record_edit(decision)
    record = tmp_path / "decision.json"
    record.write_text(json.dumps(decision))
    hashes = [sha256(p.read_bytes()).hexdigest() for p in (source, report)]
    outcome = transfer_with_record(source, report, tmp_path / "draft.xlsx", decision_path=record if with_record else None)
    assert hashes == [sha256(p.read_bytes()).hexdigest() for p in (source, report)]
    return outcome


def _review(book):
    sheet = book.worksheets[-1]
    headers = [c.value for c in sheet[8]]
    return [dict(zip(headers, row, strict=True)) for row in sheet.iter_rows(min_row=9, values_only=True)]


@pytest.mark.parametrize("layout,result,tool,sheet", [("candidate", "G", "J", "AS9102 Form 3"), ("v512", "F", "I", "Sheet1")])
def test_explicit_machine_and_ordered_text_groups_reach_saved_lettered_cells(tmp_path, layout, result, tool, sheet):
    outcome = _run(tmp_path, layout=layout)
    assert not outcome.blocked and outcome.test_only
    assert outcome.transferred == 6
    with closing(load_workbook(outcome.output_path)) as book:
        form, review = book[sheet], _review(book)
        for row, value in ((18, "7.0021"), (22, "7.0062"), (23, "2.0060"), (24, "2.0040")):
            assert form[f"{result}{row}"].value == value and form[f"{result}{row}"].data_type == "s"
            assert form[f"{tool}{row}"].value == ("CMM" if row in (18, 22) else None)
            trace, = [r for r in review if r.get("Destination") == f"'{sheet}'!{result}{row}" and str(r.get("Status", "")).startswith("TRANSFERRED")]
            assert trace["Instance mapping"] == ("explicit" if row in (18, 22) else "report-order")
            assert trace["Mapping parent"] == ("281" if row in (18, 22) else "282")
            assert trace["Mapping reference"]
        assert form[f"{result}17"].value == "10.0042" and form[f"{result}25"].value == "1.0020"
        assert form[f"{result}20"].value == 0
        assert form[f"{result}21"].data_type == "f"
    assert outcome.coverage["source_copied"] == outcome.coverage["source_total"] == 6


def test_no_rule_leaves_groups_unassigned_and_preserves_unrelated_machine_results(tmp_path):
    outcome = _run(tmp_path, with_record=False)
    assert outcome.transferred == 2
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{row}"].value is None for row in (18, 22, 23, 24))


def test_documented_quality_record_uses_mapping_without_experimental_override(tmp_path):
    outcome = _run(tmp_path, record_edit=lambda d: d.update(purpose="quality"))
    assert outcome.transferred == 6 and not outcome.test_only


@pytest.mark.parametrize("options,edit", [({"colliding_text": True}, None),
    ({}, lambda _, s: setattr(s["C26"], "value", "281"))])
def test_structural_conflict_holds_group_even_with_explicit_policy(tmp_path, options, edit):
    outcome = _run(tmp_path, report_options=options, workbook_edit=edit)
    assert outcome.transferred == 4 and outcome.instance_mapping_errors == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{row}"].value is None for row in (18, 22))


def test_unused_stale_rule_prevents_complete_coverage(tmp_path):
    def remove_existing(_, sheet):
        for row in (19, 20, 21):
            sheet[f"C{row}"] = None
    def add_stale(record):
        record["instance_mappings"].append(dict(parent="999", source_kind="machine", policy="report-order",
            suffix_semantics="result-slots", targets=["999A", "999B"], reference="SYN-STALE-SCOPE"))
    outcome = _run(tmp_path, workbook_edit=remove_existing, record_edit=add_stale)
    assert outcome.transferred == outcome.coverage["target_total"] == 6
    assert outcome.coverage["source_copied"] == outcome.coverage["source_total"] == 6
    assert outcome.coverage["status"] == "INCOMPLETE" and outcome.instance_mapping_errors == 1


@pytest.mark.parametrize("layout,result,sheet", [("candidate", "G", "AS9102 Form 3"), ("v512", "F", "Sheet1")])
def test_report_order_uses_printed_position_instead_of_program_line_or_value(tmp_path, layout, result, sheet):
    outcome = _run(tmp_path, ordered_machine=True, layout=layout)
    with closing(load_workbook(outcome.output_path)) as book:
        form = book[sheet]
        assert form[f"{result}18"].value == "7.0062" and form[f"{result}22"].value == "7.0021"


@pytest.mark.parametrize("layout,result,sheet", [("candidate", "G", "AS9102 Form 3"), ("v512", "F", "Sheet1")])
def test_explicit_text_uses_report_reference_instead_of_payload_order(tmp_path, layout, result, sheet):
    outcome = _run(tmp_path, explicit_text=True, layout=layout)
    with closing(load_workbook(outcome.output_path)) as book:
        assert book[sheet][f"{result}23"].value == "2.0040"
        assert book[sheet][f"{result}24"].value == "2.0060"


@pytest.mark.parametrize("options,blank_rows", [({"extra_machine": True}, (18, 22)), ({"extra_payload": True}, (23, 24))])
def test_count_mismatch_holds_whole_affected_group_not_other_groups(tmp_path, options, blank_rows):
    outcome = _run(tmp_path, report_options=options)
    assert outcome.transferred == 4
    with closing(load_workbook(outcome.output_path)) as book:
        form = book["AS9102 Form 3"]
        assert all(form[f"G{row}"].value is None and form[f"J{row}"].value is None for row in blank_rows)
        assert form["G17"].value == "10.0042" and form["G25"].value == "1.0020"
        assert any("INSTANCE_MAPPING" in str(r.get("Reason", "")) for r in _review(book) if r.get("Destination") == f"'AS9102 Form 3'!G{blank_rows[0]}")


def test_policy_cannot_override_existing_complete_same_parent_instance_names(tmp_path):
    outcome = _run(tmp_path, ordered_machine=True, report_options={"named_instances": True})
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value is None
        assert book["AS9102 Form 3"]["G22"].value is None
    assert outcome.transferred == 4


def test_existing_zero_does_not_shift_remaining_assignment(tmp_path):
    outcome = _run(tmp_path, workbook_edit=lambda _, s: setattr(s["G18"], "value", 0))
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value == 0
        assert book["AS9102 Form 3"]["G22"].value == "7.0062"


def test_mapping_does_not_bypass_tolerance_validation(tmp_path):
    outcome = _run(tmp_path, workbook_edit=lambda _, s: setattr(s["F18"], "value", "Ø7.000 ±0.020"))
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value is None
        assert book["AS9102 Form 3"]["G22"].value == "7.0062"
    assert outcome.transferred == 5


def test_mapped_out_of_tolerance_actual_transfers_unchanged(tmp_path):
    outcome = _run(tmp_path, report_options={"left_actual": "7.0150"})
    assert outcome.transferred == 6 and outcome.out_of_tolerance == 1
    with closing(load_workbook(outcome.output_path)) as book:
        assert book["AS9102 Form 3"]["G18"].value == "7.0150"
        row, = [r for r in _review(book) if r.get("Destination") == "'AS9102 Form 3'!G18"]
        assert row["Reason"] == "OUT_OF_TOLERANCE" and row["Instance mapping"] == "explicit"


@pytest.mark.parametrize("units", ["", "inch"])
def test_instance_policy_cannot_bypass_global_unit_checks(tmp_path, units):
    outcome = _run(tmp_path, report_options={"units": units})
    assert outcome.blocked and outcome.transferred == 0
    with closing(load_workbook(outcome.output_path)) as book:
        assert all(book["AS9102 Form 3"][f"G{r}"].value is None for r in (17, 18, 22, 23, 24, 25))


def test_stale_exact_input_record_publishes_no_draft(tmp_path):
    with pytest.raises(ValueError, match="fingerprint"):
        _run(tmp_path, record_edit=lambda d: d.update(report_sha256="0" * 64))
    assert not (tmp_path / "draft.xlsx").exists()


def test_changed_source_readings_change_mapped_saved_cells(tmp_path):
    for name, options, expected in (("first", {}, ("7.0021", "2.0060")),
                                    ("second", {"left_actual": "7.0043", "text_actual": "2.0080"}, ("7.0043", "2.0080"))):
        folder = tmp_path / name; folder.mkdir()
        outcome = _run(folder, report_options=options)
        with closing(load_workbook(outcome.output_path)) as book:
            assert (book["AS9102 Form 3"]["G18"].value, book["AS9102 Form 3"]["G23"].value) == expected


@pytest.mark.parametrize("destination", ["G18", "G23"])
@pytest.mark.parametrize("field,value", [("Mapping reference", "SYN-UNRELATED-REFERENCE"),
    ("Status", "REVIEW"), ("Report SHA256", "0" * 64), ("Value written", "7.9999"),
    ("remove-row", None), ("remove-mapping-fields", None), ("remove-all-proof", None)])
def test_writer_rejects_corrupt_mapped_transfer_evidence(destination, field, value, tmp_path):
    from dataclasses import replace
    from am_cmm.quality import load_quality_decision
    from am_cmm.service import plan_transfer
    from am_cmm.workbook import read_form3, write_draft
    source = make_instance_workbook(tmp_path / "job.xlsx")
    report = make_instance_report(tmp_path / "report.pdf")
    record = tmp_path / "decision.json"
    record.write_text(json.dumps(synthetic_mapping_record(source, report)))
    plan = plan_transfer(read_form3(source), parse_cmm(report), quality_decision=load_quality_decision(record))
    rows = [dict(row) for row in plan.review_rows]
    trace, = [r for r in rows if r.get("Destination") == f"'AS9102 Form 3'!{destination}"]
    metadata = dict(plan.metadata)
    if field in {"remove-row", "remove-all-proof"}:
        rows.remove(trace)
        if field == "remove-all-proof":
            metadata["instance_mapping_assignments"] = json.dumps([
                a for a in json.loads(metadata["instance_mapping_assignments"])
                if a["target"] != trace["Char No."]])
    elif field == "remove-mapping-fields":
        for key in ("Instance mapping", "Mapping parent", "Mapping reference"):
            trace.pop(key, None)
    else:
        trace[field] = value
    with pytest.raises(ValueError, match="outside a verified blank Result"):
        write_draft(source, replace(plan, review_rows=tuple(rows), metadata=metadata), tmp_path / "corrupt.xlsx")
    assert not (tmp_path / "corrupt.xlsx").exists()


def test_writer_rejects_reuse_of_a_mapped_source_identity(tmp_path):
    from dataclasses import replace
    from am_cmm.quality import load_quality_decision
    from am_cmm.service import plan_transfer
    from am_cmm.workbook import read_form3, write_draft
    source = make_instance_workbook(tmp_path / "job.xlsx")
    report = make_instance_report(tmp_path / "report.pdf")
    record = tmp_path / "decision.json"
    record.write_text(json.dumps(synthetic_mapping_record(source, report)))
    plan = plan_transfer(read_form3(source), parse_cmm(report), quality_decision=load_quality_decision(record))
    metadata, rows = dict(plan.metadata), [dict(row) for row in plan.review_rows]
    assignments = json.loads(metadata["instance_mapping_assignments"])
    left, = [a for a in assignments if a["target"] == "281A"]
    right, = [a for a in assignments if a["target"] == "281B"]
    right["source_index"] = left["source_index"]
    row, = [r for r in rows if r.get("Destination") == "'AS9102 Form 3'!G22"]
    row["Source record"] = left["source_index"]
    metadata["instance_mapping_assignments"] = json.dumps(assignments)
    with pytest.raises(ValueError, match="instance mapping evidence"):
        write_draft(source, replace(plan, review_rows=tuple(rows), metadata=metadata), tmp_path / "corrupt.xlsx")
    assert not (tmp_path / "corrupt.xlsx").exists()
