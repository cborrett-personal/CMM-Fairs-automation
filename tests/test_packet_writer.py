"""Saved-workbook and proof tests with invented source documents."""

from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest
from reportlab.pdfgen.canvas import Canvas

from am_cmm import service, workbook
from am_cmm.desktop import _format_outcome
from am_cmm.packet_models import SourceRef, TargetBinding, TransferOptions
from test_geopak_layout import _DETAIL_HEADINGS, _HEADINGS, _HEIGHT, _text
from tools.generate_fixtures import FORMULA, make_workbook


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _pdf(path, *, serial="41", first="10.0042", list_actuals=("5.0060", "5.0040"), dims=None, manual=True,
         manual_entries=("#BUB_17", "PASS", "Bub 18", "R 1.82"), measurements=None):
    canvas = Canvas(str(path), pagesize=(595, _HEIGHT), invariant=True)
    canvas.setFont("Helvetica", 9)
    canvas.drawCentredString(298, _HEIGHT - 35, "Measurement Report")
    for top, left, right in (
        (53, "Date / time: 2033-02-03", "Customer: Sample Works"),
        (70, "Drawing No.: AM-SYN-001", f"Serial No.: {serial}"),
        (87, "Issue No.: A", "Inspector: Example Operator"),
        (104, "Title: Sample flange", "Notes:"),
    ):
        _text(canvas, top, [(31, left), (300, right)])
    _text(canvas, 121, [(31, "Units: mm")])
    _text(canvas, 132, _HEADINGS)
    _text(canvas, 142, _DETAIL_HEADINGS)
    canvas.setFont("Helvetica", 8)
    records = measurements if measurements is not None else [
        ("12", "100", "1", "Diameter", "10.000", first),
        ("13", "190", "1", "Diameter", "5.000", list_actuals[0]),
        ("14", "130", "5", "Distance", "25.000", "25.0600"),
        ("13", "110", "2", "Diameter", "5.000", list_actuals[1]),
        ("15", "140", "6", "Distance", "0.000", "0.0500"),
        ("16", "150", "7", "Distance", "1.000", "1.0000"),
    ]
    if dims is not None:
        records = [record for record in records if record[0] in dims]
    for index, (dim, line, number, kind, nominal, actual) in enumerate(records):
        top = 165 + 20 * index
        _text(canvas, top, [(68, dim), (92, line), (117, f"FEATURE_{number}"), (303, nominal),
                            (358, "+0.100"), (411, actual), (463, "+0.001")])
        _text(canvas, top + 10, [(92, number), (117, kind), (358, "-0.100"), (463, "0.002")])
    entries = manual_entries if manual else ()
    for index, text in enumerate(entries):
        _text(canvas, 335 + index * 10, [(43, text)])
    canvas.setFont("Helvetica", 9)
    _text(canvas, 805, [(43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, "- Page 1 of 1 -")])
    canvas.save()
    return path


def _form(path, layout="candidate", *, shared_tooling=False, char_labels=(),
          list_requirement="¡ legacy requirement symbol"):
    char = 3 if layout == "candidate" else 2

    def edit(_, sheet):
        sheet["B3"] = None
        sheet["B5"] = None
        sheet.cell(17, char + 2).value = "Diameter/Depth"
        sheet.cell(17, char + 3).value = "Ø10 × 1.75 deep"
        sheet.cell(18, char + 3).value = list_requirement
        for row, value in [(19, 0), (20, FORMULA), (21, " ")]:
            sheet.cell(row, char + 4).value = value
        for row, number, kind, requirement in [(22, 17, "Thread", "M4 × 0.7"), (23, 18, "Radius", "R1.8")]:
            for offset, value in [(0, number), (2, kind), (3, requirement), (10, "Retain NCR"), (11, 0)]:
                sheet.cell(row, char + offset, value)
        sheet.cell(16, char + 11, "12. Additional Comments")
        for row, label in char_labels:
            sheet.cell(row, char).value = label
        if shared_tooling:
            sheet.unmerge_cells(start_row=17, start_column=char + 7, end_row=17, end_column=char + 9)
            sheet.unmerge_cells(start_row=18, start_column=char + 7, end_row=18, end_column=char + 9)
            sheet.merge_cells(start_row=17, start_column=char + 7, end_row=18, end_column=char + 9)
        return sheet

    return make_workbook(path, layout, mutate=edit)


def _review(book):
    rows = list(book["CMM Review"].values)
    return [dict(zip(rows[7], row, strict=True)) for row in rows[8:]]


def test_saved_manual_chamfer_requires_a_valid_length_and_angle(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    with closing(load_workbook(form)) as source:
        sheet = source["AS9102 Form 3"]
        sheet["E22"] = sheet["E23"] = "Chamfer"
        source.save(form)
    invalid, valid = "1 X180", "0.47 X45"
    pdf = _pdf(tmp_path / "chamfer.pdf", dims={"12"}, manual_entries=("#BUB_17", invalid, "#BUB_18", valid))
    outcome = service.transfer_package(form, pdf, tmp_path / "draft.xlsx",
                                       options=TransferOptions(pairing_confirmed=True))
    assert not outcome.blocked
    with closing(load_workbook(outcome.output_path)) as saved:
        sheet = saved["AS9102 Form 3"]
        assert sheet["G22"].value is None
        assert sheet["G23"].value == valid
        rows = _review(saved)
        assert any(row["Status"] == "SOURCE" and row["Source value"] == invalid for row in rows)
        selected, = [row for row in rows if row["Component value"] == valid]
        assert "MANUAL_ANGLE_UNIT_NOT_PRINTED" in selected["Validation"]


def test_saved_profile_points_keep_explicit_order_sign_and_current_source_fingerprint(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    with closing(load_workbook(form)) as source:
        sheet = source["AS9102 Form 3"]
        sheet["E17"] = "Profile"
        sheet["F17"] = "unreadable profile requirement"
        source.save(form)

    def measurements(tokens):
        return [("12", str(i * 10), str(i), "Distance", "0.0000", token) for i, token in enumerate(tokens, 1)]

    def options_for(pdf):
        digest = _digest(pdf)
        refs = tuple(SourceRef(digest, "machine", i, "Actual", "profile_points") for i in (3, 1, 2))
        return TransferOptions(pairing_confirmed=True, bindings=(TargetBinding("12", refs),),
                               report_sha256s=(digest,), scalar_magnitude=True)

    initial = _pdf(tmp_path / "first.pdf", manual=False, measurements=measurements(("-0.04121", "+0.03104", "0.00200")))
    revised = _pdf(tmp_path / "revised.pdf", manual=False, measurements=measurements(("-0.03221", "+0.02504", "0.00100")))
    first_options = options_for(initial)
    unbound = service.transfer_package(form, initial, tmp_path / "unbound-profile.xlsx",
                                       options=TransferOptions(pairing_confirmed=True))
    assert not unbound.blocked and unbound.target_outcomes[0].rendered_value is None

    binding, = first_options.bindings
    for field, value in (("column", "Error"), ("transform", "magnitude"), ("transform", "unresolved")):
        invalid = replace(binding.sources[0], **{field: value})
        options = replace(first_options, bindings=(replace(binding, sources=(invalid, *binding.sources[1:])),))
        held = service.transfer_package(form, initial, tmp_path / f"held-{value}.xlsx", options=options)
        assert held.target_outcomes[0].rendered_value is None
        with closing(load_workbook(held.output_path)) as book:
            assert book["AS9102 Form 3"]["G17"].value is None

    stale = service.transfer_package(form, revised, tmp_path / "stale.xlsx", options=first_options)
    assert stale.blocked and stale.transferred == 0
    assert any("REPORT_FINGERPRINT_MISMATCH" in message for message in stale.messages)

    for index, (pdf, options, expected) in enumerate((
        (initial, first_options, ["0.00200", "-0.04121", "+0.03104"]),
        (revised, options_for(revised), ["0.00100", "-0.03221", "+0.02504"]),
    )):
        result = service.transfer_package(form, pdf, tmp_path / f"profile-{index}.xlsx", options=options)
        assert not result.blocked and result.transferred == 1
        assert result.target_outcomes[0].disposition == "partial"
        assert "PROFILE_AGGREGATION_UNVERIFIED" in result.target_outcomes[0].validation_flags
        with closing(load_workbook(result.output_path)) as book:
            sheet = book["AS9102 Form 3"]
            assert sheet["G17"].value == "\n".join(expected)
            assert sheet["J17"].value == "CMM"
            rows = [row for row in _review(book) if row["Component value"]]
            assert [row["Source value"] for row in rows] == expected
            assert [row["Source record"] for row in rows] == ["3", "1", "2"]
            assert {row["Source column"] for row in rows} == {"Actual"}
            assert {row["Source role"] for row in rows} == {"profile_points"}
            assert all("PROFILE_AGGREGATION_UNVERIFIED" in row["Validation"] for row in rows)


@pytest.mark.parametrize(("layout", "name", "char"), [
    ("candidate", "AS9102 Form 3", 3),
    ("v512", "Sheet1", 2),
])
def test_saved_packet_keeps_source_parts_and_traces_lists_and_manual_values(tmp_path, layout, name, char):
    form = _form(tmp_path / "input.xlsx", layout)
    report = _pdf(tmp_path / "measurements.pdf")
    old_hashes = (_digest(form), _digest(report))

    draft = service.transfer_package(form, (report,), tmp_path / "draft.xlsx",
                                     options=TransferOptions(pairing_confirmed=True, test_only=True))

    assert not draft.blocked and draft.test_only
    assert draft.transferred == 7
    assert draft.kept_existing == 0
    assert draft.coverage["replaced_targets"] == 3
    assert draft.coverage["selected_readings"] == 8
    assert draft.coverage["list_targets"] == 1
    assert draft.coverage["partial_targets"] == 1
    assert draft.out_of_tolerance == 0
    with closing(load_workbook(draft.output_path)) as saved, closing(load_workbook(form)) as original:
        sheet = saved[name]
        assert [sheet.cell(row, char + 4).value for row in range(17, 24)] == [
            "10.0042", "5.0060\n5.0040", "25.0600", "0.0500", "1.0000", "CONFORMS", "R 1.82",
        ]
        assert sheet.cell(17, char + 4).data_type == "s"
        assert sheet.cell(17, char + 4).fill.fgColor.rgb == "FFFFF2CC"
        assert [sheet.cell(row, char + 7).value for row in (17, 18, 22, 23)] == [
            "CMM", "CMM", "Thread Gauge", None,
        ]
        for row in range(17, 24):
            for offset in (0, 1, 2, 3, 10, 11):
                before = original[name].cell(row, char + offset)
                after = sheet.cell(row, char + offset)
                assert (after.value, after._style) == (before.value, before._style)
        rows = _review(saved)
        selection = [row for row in rows if row["Component value"]]
        assert [row["Component value"] for row in selection] == ["10.0042", "5.0060", "5.0040", "25.0600", "0.0500", "1.0000", "CONFORMS", "R 1.82"]
        assert "REQUIREMENT_DECODE_PENDING" in selection[1]["Validation"]
        assert selection[0]["Target disposition"] == "partial"
        assert selection[0]["Source Actual"] == "10.0042"
        assert selection[0]["Source Deviation"] == "+0.001"
        thread=next(row for row in selection if row['Char No.']=='17')
        assert "INFERRED_TOOLING" in thread["Validation"]
        assert thread["Report SHA256"] == old_hashes[1]
        assert thread["Source value"] == "PASS"
        assert thread["CMM line"] is None
        inventory = [row for row in rows if row["Status"] == "SOURCE"]
        assert len(inventory) == len({row["Source ID"] for row in inventory}) == 10
        assert "TEST ONLY" in saved["CMM Review"]["A1"].value
    with ZipFile(form) as source, ZipFile(draft.output_path) as saved:
        changed = {name for name in source.namelist() if source.read(name) != saved.read(name)}
        assert changed == {
            "xl/worksheets/sheet2.xml", "xl/styles.xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
            "[Content_Types].xml",
        }
    assert (_digest(form), _digest(report)) == old_hashes


def test_selected_article_owns_every_selection_and_duplicate_upload_is_counted_once(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    first = _pdf(tmp_path / "alpha.pdf", serial="41")
    second = _pdf(tmp_path / "beta.pdf", serial="42", first="10.0200")
    copy = tmp_path / "beta-copy.pdf"
    copy.write_bytes(second.read_bytes())
    report_paths = [first, second, copy]
    blocked = service.transfer_package(form, report_paths, tmp_path / "blocked.xlsx",
                                       options=TransferOptions(pairing_confirmed=True))
    assert blocked.blocked and blocked.transferred == 0
    with closing(load_workbook(blocked.output_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value is None
        assert len([row for row in _review(saved) if row["Status"] == "SOURCE"]) == 20
    paired = service.transfer(form, report_paths, tmp_path / "chosen.xlsx",
                              options=TransferOptions(pairing_confirmed=True, selected_article="42"))
    unpaired = service.transfer_package(form, (first,), tmp_path / "unpaired.xlsx")
    assert unpaired.blocked and unpaired.transferred == 0
    assert not paired.blocked and paired.coverage["other_article_sources"] == 10
    with closing(load_workbook(paired.output_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value == "10.0200"
        assert {row["Report SHA256"] for row in _review(saved) if row["Component value"]} == {_digest(second)}
        assert all(string in saved["CMM Review"]["A2"].value for string in ("alpha.pdf", "beta.pdf", "beta-copy.pdf"))


def test_shared_tooling_needs_agreement_from_every_owner(tmp_path):
    form = _form(tmp_path / "input.xlsx", shared_tooling=True)
    report = _pdf(tmp_path / "input.pdf")
    agreed = service.transfer_package(form, [report], tmp_path / "agreed.xlsx",
                                      options=TransferOptions(pairing_confirmed=True))
    with closing(load_workbook(agreed.output_path)) as saved:
        assert saved["AS9102 Form 3"]["J17"].value == "CMM"
    missing_list = _pdf(tmp_path / "missing-list.pdf", dims={"12", "14", "15", "16"})
    held = service.transfer_package(form, [missing_list], tmp_path / "held.xlsx",
                                    options=TransferOptions(pairing_confirmed=True))
    with closing(load_workbook(held.output_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value == "10.0042"
        assert saved["AS9102 Form 3"]["G18"].value is None
        assert saved["AS9102 Form 3"]["J17"].value is None


def test_unmatched_count_excludes_associated_sources_awaiting_assignment(tmp_path):
    form = _form(tmp_path / "input.xlsx", char_labels=((18, "13A"), (19, "99")))
    report = _pdf(tmp_path / "input.pdf", dims={"12", "13", "14"}, manual=False)
    result = service.transfer_package(form, (report,), tmp_path / "draft.xlsx",
                                      options=TransferOptions(pairing_confirmed=True))

    assert not result.blocked
    assert result.coverage["grouped_unassigned_sources"] == 2
    assert result.coverage["orphan_sources"] == result.unmatched_source_count == 1
    summary = _format_outcome(result)
    assert "2 associated but unassigned sources" in summary
    assert "1 orphan" in summary
    with closing(load_workbook(result.output_path)) as saved:
        evidence = [row for row in _review(saved) if row["Status"] == "SOURCE"]
        assert [(row["CMM Dim No."], row["Candidate targets"]) for row in evidence
                if row["Source disposition"] == "grouped_unassigned"] == [("13", "13A"), ("13", "13A")]
        assert [row["CMM Dim No."] for row in evidence if row["Source disposition"] == "orphan"] == ["14"]


def test_saved_list_validates_each_reading_and_marks_its_result_cell_for_review(tmp_path):
    form = _form(tmp_path / "input.xlsx", list_requirement="Ø5.000 ±0.100")
    report = _pdf(tmp_path / "input.pdf", list_actuals=("5.2100", "5.0060"), dims={"13"}, manual=False)
    outcome = service.transfer_package(form, (report,), tmp_path / "draft.xlsx",
                                       options=TransferOptions(pairing_confirmed=True))

    assert not outcome.blocked
    assert outcome.out_of_tolerance == outcome.validation_review_count == 1
    with closing(load_workbook(outcome.output_path)) as saved:
        result = saved["AS9102 Form 3"]["G18"]
        assert result.value == "5.2100\n5.0060"
        assert result.fill.fgColor.rgb == "FFFFF2CC"
        failed, passed = [row for row in _review(saved) if row["Component value"]]
        assert set(failed["Validation"].split("; ")) == {"OUT_OF_TOLERANCE", "PROGRAM_OUT_OF_TOLERANCE"}
        assert passed["Validation"] is None
        for row, actual, line in ((failed, "5.2100", "190"), (passed, "5.0060", "110")):
            assert row["Component value"] == row["Source value"] == row["Source Actual"] == actual
            assert row["CMM line"] == line
            assert row["Destination"] == "'AS9102 Form 3'!G18"
            assert row["Value written"] == "5.2100\n5.0060"
            assert {"OUT_OF_TOLERANCE", "PROGRAM_OUT_OF_TOLERANCE"} <= set(row["Target validation"].split("; "))


def test_same_article_traces_each_report_and_inherits_test_only(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    machine = _pdf(tmp_path / "machine.pdf", manual=False)
    manual = _pdf(tmp_path / "manual.pdf", dims=set())
    result = service.transfer_package(form, (machine, manual), tmp_path / "draft.xlsx",
                                      options=TransferOptions(pairing_confirmed=True, test_only=True))
    with closing(load_workbook(result.output_path)) as saved:
        selections = {row["Char No."]: row for row in _review(saved) if row["Component value"]}
        assert selections["12"]["Report SHA256"] == _digest(machine)
        assert selections["17"]["Report SHA256"] == _digest(manual)
        assert result.coverage["status"] == "INCOMPLETE"
    rerun = service.transfer_package(result.output_path, (machine, manual), tmp_path / "rerun.xlsx",
                                     options=TransferOptions(pairing_confirmed=True))
    assert rerun.test_only and rerun.transferred == 5
    assert rerun.coverage['replaced_targets']==5
    assert rerun.kept_existing==2  # Existing manual-only entries have no CMM Actual replacement.
    with closing(load_workbook(rerun.output_path)) as saved:
        assert "TEST ONLY" in saved["CMM Review 2"]["A1"].value


@pytest.mark.parametrize("change", [
    "missing", "untyped", "selector", "source token", "source report", "article", "options", "value", "list order",
    "tooling", "populated", "accountability", "metadata", "review", "source fingerprint", "missing fill", "extra fill",
    "blocked review", "source validation",
])
def test_corrupted_packet_draft_never_publishes(tmp_path, monkeypatch, change):
    from am_cmm import packet_writer

    form = _form(tmp_path / "input.xlsx")
    report = _pdf(tmp_path / "input.pdf")
    output = tmp_path / "draft.xlsx"

    def corrupt(input_path, draft, output_path):
        proof = draft.packet_proof
        plan = proof.packet_plan
        first, *others = plan.decisions
        if change in {"selector", "source token", "source validation"}:
            selection, = first.selections
            if change == "selector":
                selection = replace(selection, ref=replace(selection.ref, column="Deviation"))
            elif change == "source token":
                selection = replace(selection, raw_token="0.001")
            else:
                selection = replace(selection, validation_flags=("WITHIN_LIMITS",))
            first = replace(first, selections=(selection,))
            plan = replace(plan, decisions=(first, *others))
        if change == "source report":
            plan = replace(plan, reports=(replace(plan.reports[0], source="wrong.pdf"),))
        if change == "article":
            plan = replace(plan, article="42")
        if change == "options":
            plan = replace(plan, options=replace(plan.options, pairing_confirmed=False))
        proof = replace(proof, packet_plan=plan)
        if change == "source fingerprint":
            proof = replace(proof, report_inputs=((report, "a" * 64),))
        draft = replace(draft, packet_proof=None if change == "missing" else object() if change == "untyped" else proof)
        for name, address, value in [
            ("value", "G17", "+0.001"), ("list order", "G18", "5.0040\n5.0060"),
            ("tooling", "J22", "CMM"), ("populated", "G19", "999.9999"), ("accountability", "M22", "PASS"),
        ]:
            if change == name:
                draft = replace(draft, writes=dict(draft.writes) | {address: value})
        if change == "metadata":
            draft = replace(draft, metadata=draft.metadata | {"identity": "approved by metadata"})
        if change in {"review", "blocked review"}:
            draft = replace(draft, review_rows=draft.review_rows[:-1])
        if change == "missing fill":
            draft = replace(draft, highlights=())
        if change == "extra fill":
            draft = replace(draft, highlights=draft.highlights + ("M22",))
        return workbook.write_draft(input_path, draft, output_path)

    monkeypatch.setattr(packet_writer, "write_draft", corrupt)
    with pytest.raises(ValueError, match="proof|canonical|changed|fingerprint"):
        service.transfer_package(form, (report,), output,
                                 options=TransferOptions(pairing_confirmed=change != "blocked review"))
    assert not output.exists()


def test_rechecks_pdf_after_draft_reopen_before_publication(tmp_path, monkeypatch):
    form = _form(tmp_path / "input.xlsx")
    report = _pdf(tmp_path / "input.pdf")
    output = tmp_path / "draft.xlsx"
    reopen = workbook._reopen

    def change_pdf(*args):
        reopen(*args)
        _pdf(report, first="10.0990")

    monkeypatch.setattr(workbook, "_reopen", change_pdf)
    with pytest.raises(ValueError, match="PDF changed"):
        service.transfer_package(form, [report], output, options=TransferOptions(pairing_confirmed=True))
    assert not output.exists()
    assert not any(tmp_path.glob(".cmm-draft-*"))


def test_write_packet_rejects_selector_without_source_inventory(tmp_path):
    from am_cmm.packet import plan_packet
    from am_cmm.packet_writer import write_packet
    from am_cmm.parser import parse_cmm

    form = _form(tmp_path / "input.xlsx")
    report = _pdf(tmp_path / "input.pdf")
    output = tmp_path / "draft.xlsx"
    plan = plan_packet(workbook.read_form3(form, reporting_groups=True), (parse_cmm(report),),
                       TransferOptions(pairing_confirmed=True))
    decision, *others = plan.decisions
    selection, = decision.selections
    unknown = replace(selection, ref=replace(selection.ref, source_index=99))
    corrupted = replace(plan, decisions=(replace(decision, selections=(unknown,)), *others))
    with pytest.raises(ValueError, match="proof"):
        write_packet(form, [report], corrupted, output)
    assert not output.exists()


@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_report_alias_never_becomes_an_output(tmp_path, alias):
    form = _form(tmp_path / "input.xlsx")
    report = _pdf(tmp_path / "input.pdf")
    output = tmp_path / "draft.xlsx"
    if alias == "same":
        output = report
    elif alias == "symlink":
        output.symlink_to(report)
    else:
        output.hardlink_to(report)
    expected = _digest(report)
    with pytest.raises((ValueError, FileExistsError)):
        service.transfer_package(form, [report], output, options=TransferOptions(pairing_confirmed=True))
    assert _digest(report) == expected


def test_package_dispatch_rejects_a_legacy_quality_decision(tmp_path):
    source = Path("unused.pdf")
    with pytest.raises(ValueError, match="quality_decision"):
        service.transfer(tmp_path / "form.xlsx", [source], tmp_path / "output.xlsx", quality_decision=object())
