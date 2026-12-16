"""Document-wide authorization is independent from locally verified candidates."""

from dataclasses import replace

import pytest

from am_cmm.models import Measurement, ParsedReport
from am_cmm.workbook import Form3, Target


def pair():
    form = Form3("Synthetic form", "xl/worksheets/sheet1.xml", (
        Target("42", "Diameter", "Ø10.000 +0.010/-0.000", "G17", "J17", None, False, "", False),
    ), {"drawing": "SYN-DWG-104", "revision": "A", "serial": "N/A"}, "", (), (), "a" * 64)
    report = ParsedReport("synthetic.pdf", "b" * 64,
        {"drawing": "SYN-DWG-104", "revision": "A", "serial": "SYN-ARTICLE-7"}, "", (
            Measurement("42", "210", "8", "Diameter", "10.000", "+0.010", "-0.000", "10.0042", "0.0042", 2, (9, 10), "synthetic measurement"),
        ))
    return form, report


def decision(**changes):
    from am_cmm.quality import QualityDecision
    return QualityDecision(**{
        "workbook_sha256": "a" * 64, "report_sha256": "b" * 64,
        "reference": "SYN-QUALITY-001", "dimensional_units": "mm",
        "serial_pair": ("N/A", "SYN-ARTICLE-7"), **changes,
    })


def test_missing_quality_decisions_keep_verified_candidate_without_writing():
    from am_cmm.service import plan_transfer
    form, report = pair()
    plan = plan_transfer(form, report)
    assert plan.writes == {}
    assert plan.metadata["verified_held"] == "1"
    [candidate] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert candidate["Value written"] == ""
    assert candidate["Source value"] == "10.0042"
    assert candidate["Destination"].endswith("!G17")
    assert "LOCAL_DIAMETER_VERIFIED" in candidate["Validation"]
    assert any("SERIAL_QUALITY_REQUIRED" in message for message in plan.messages)
    assert any("UNITS_UNVERIFIED" in message for message in plan.messages)


def test_documented_bound_decision_authorizes_only_resolved_exceptions():
    from am_cmm.service import plan_transfer
    form, report = pair()
    plan = plan_transfer(form, report, quality_decision=decision())
    assert plan.writes == {"G17": "10.0042", "J17": "CMM"}
    assert plan.metadata["verified_held"] == "0"
    assert any("SYN-QUALITY-001" in row["Reason"] for row in plan.review_rows)


@pytest.mark.parametrize("missing", ["dimensional_units", "serial_pair"])
def test_confirming_one_exception_does_not_hide_the_other(missing):
    from am_cmm.service import plan_transfer
    form, report = pair()
    plan = plan_transfer(form, report, quality_decision=decision(**{missing: None}))
    assert not plan.writes
    assert plan.metadata["verified_held"] == "1"


@pytest.mark.parametrize("change", [
    {"identities": {"drawing": "SYN-DWG-OTHER", "revision": "A", "serial": "SYN-ARTICLE-7"}},
    {"units": "in"},
    {"issues": ("PDF measurement page is malformed",)},
])
def test_quality_cannot_override_other_document_conflicts(change):
    from am_cmm.service import plan_transfer
    form, report = pair()
    plan = plan_transfer(form, replace(report, **change), quality_decision=decision())
    assert not plan.writes
    assert plan.metadata["status"] == "BLOCKED"


def test_quality_cannot_override_an_ambiguous_measurement():
    from am_cmm.service import plan_transfer
    form, report = pair()
    report = replace(report, records=report.records * 2)
    plan = plan_transfer(form, report, quality_decision=decision())
    assert not plan.writes
    assert plan.metadata["verified_held"] == "0"


def test_decision_is_bound_to_both_unchanged_input_fingerprints():
    from am_cmm.service import plan_transfer
    form, report = pair()
    with pytest.raises(ValueError, match="fingerprint"):
        plan_transfer(form, report, quality_decision=decision(report_sha256="c" * 64))


def test_a_different_real_serial_is_not_a_nonapplicable_exception():
    from am_cmm.service import plan_transfer
    form, report = pair()
    form = replace(form, identities={**form.identities, "serial": "SYN-ARTICLE-OTHER"})
    plan = plan_transfer(form, report, quality_decision=decision(serial_pair=None))
    assert not plan.writes
    assert any("IDENTITY_CONFLICT: serial" in message for message in plan.messages)


def test_typed_reading_on_same_balloon_requires_review_even_after_quality():
    from am_cmm.models import ReportAnnotation
    from am_cmm.service import plan_transfer
    form, report = pair()
    report = replace(report, annotations=(ReportAnnotation(2, (12,), "10.0099", "#BUB_42", "Typed reading"),))
    plan = plan_transfer(form, report, quality_decision=decision())
    assert not plan.writes
    assert any("ANNOTATED_CHARACTERISTIC_REVIEW" in row["Reason"] for row in plan.review_rows)


def test_quality_json_loader_rejects_unknown_fields_and_preserves_exact_pair(tmp_path):
    import json
    from dataclasses import asdict
    from am_cmm.quality import load_quality_decision
    path = tmp_path / "decision.json"
    payload = asdict(decision())
    path.write_text(json.dumps(payload))
    assert load_quality_decision(path) == decision()
    payload["allow_wrong_drawing"] = True
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="Unrecognized"):
        load_quality_decision(path)


def test_cli_accepts_a_bound_documented_quality_record(tmp_path):
    import json
    import subprocess
    import sys
    from hashlib import sha256
    from pathlib import Path
    from openpyxl import load_workbook
    root = Path(__file__).resolve().parents[1]
    source, pdf = root / "tests/fixtures/form3-candidate.xlsx", root / "tests/fixtures/geopak.pdf"
    path, output = tmp_path / "decision.json", tmp_path / "draft.xlsx"
    path.write_text(json.dumps({
        "workbook_sha256": sha256(source.read_bytes()).hexdigest(),
        "report_sha256": sha256(pdf.read_bytes()).hexdigest(),
        "reference": "SYN-QUALITY-CLI-001", "dimensional_units": "mm",
    }))
    result = subprocess.run([sys.executable, "-m", "am_cmm", "transfer", "--form3", str(source), "--report", str(pdf),
                             "--output", str(output), "--quality-decision", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    book = load_workbook(output)
    assert book["AS9102 Form 3"]["G17"].value == "10.0042"
    assert "SYN-QUALITY-CLI-001" in result.stdout


def test_saved_template_holds_verified_candidates_until_both_quality_decisions(tmp_path):
    """The normal transfer must enforce Quality before publishing result cells."""
    from contextlib import closing
    from hashlib import sha256
    from zipfile import ZipFile

    from openpyxl import load_workbook

    from am_cmm.quality import QualityDecision
    from am_cmm.service import transfer
    from tools.generate_template_demo import TEMPLATE, make_report, seed_workbook

    def digest(path):
        return sha256(path.read_bytes()).hexdigest()

    def review_rows(book):
        review = book["CMM Review"]
        headings = [cell.value for cell in review[8]]
        return [dict(zip(headings, values, strict=True))
                for values in review.iter_rows(min_row=9, values_only=True) if values[0] is not None]

    template_hash = digest(TEMPLATE)
    seeded = seed_workbook(tmp_path / "seeded-job.xlsx")
    source = tmp_path / "quality-job.xlsx"
    # These are generated public examples: remove the printed units and give the
    # FAIR a non-applicable serial, leaving the numbered PDF article unresolved.
    with ZipFile(seeded) as original, ZipFile(source, "x") as fixture:
        for entry in original.infolist():
            contents = original.read(entry)
            if entry.filename == "xl/worksheets/sheet3.xml":
                assert contents.count(b"<t>SYN-SN-614</t>") == 1
                contents = contents.replace(b"<t>SYN-SN-614</t>", b"<t>N/A</t>")
            elif entry.filename == "xl/worksheets/sheet5.xml":
                assert contents.count(b"<t>mm</t>") == 1
                contents = contents.replace(b"<t>mm</t>", b"<t></t>")
            fixture.writestr(entry, contents)
    pdf = make_report(tmp_path / "report.pdf", serial="SYN-ARTICLE-7", units=None)
    workbook_hash, report_hash = digest(source), digest(pdf)
    expected = (
        ("1", "G17", "J17", "10.0042"),
        ("5", "G30", "J30", "8.0020"),
        ("10", "G43", "J43", "12.0101"),
    )

    pending = transfer(source, pdf, tmp_path / "pending.xlsx")

    assert pending.blocked
    assert pending.transferred == 0
    assert pending.verified_held_count == 3
    with closing(load_workbook(pending.output_path)) as draft:
        form = draft["AS9102 Form 3"]
        ledger = review_rows(draft)
        held = [row for row in ledger if "LOCAL_DIAMETER_VERIFIED" in (row["Validation"] or "")]
        assert len(held) == 3
        assert not any(row["Status"] == "TRANSFERRED" for row in ledger)
        for char, result, tooling, actual in expected:
            assert form[result].value is form[tooling].value is None
            candidate, = [row for row in held if str(row["Char No."]) == char]
            assert candidate["Status"] == "BLOCKED"
            assert candidate["Destination"] == f"'AS9102 Form 3'!{result}"
            assert candidate["Source value"] == actual
            assert candidate["Value written"] in (None, "")
            assert candidate["Report SHA256"] == report_hash
            assert "SERIAL_QUALITY_REQUIRED" in candidate["Reason"]
            assert "UNITS_UNVERIFIED" in candidate["Reason"]
        assert form["G44"].value is form["J44"].value is None

    approval = QualityDecision(
        workbook_sha256=workbook_hash, report_sha256=report_hash,
        reference="SYN-QUALITY-TEMPLATE-001", dimensional_units="mm",
        serial_pair=("N/A", "SYN-ARTICLE-7"),
    )
    authorized = transfer(source, pdf, tmp_path / "authorized.xlsx", quality_decision=approval)

    assert not authorized.blocked, authorized.messages
    assert authorized.transferred == 7
    assert authorized.verified_held_count == 0
    assert authorized.out_of_tolerance == 1
    with closing(load_workbook(authorized.output_path)) as draft:
        form = draft["AS9102 Form 3"]
        ledger = review_rows(draft)
        written = [row for row in ledger if row["Status"] == "TRANSFERRED"]
        assert len(written) == 3
        verdicts=[row for row in ledger if row.get("Group verdict")=="PASS"
                  and row["Status"]=="TRANSFERRED_REVIEW_REQUIRED"]
        assert {row["Char No."] for row in verdicts}=={"13A","13B","13C","13D"}
        for row in verdicts:
            address=row["Destination"].rsplit("!",1)[1]
            tool=row["Tooling destination"].rsplit("!",1)[1]
            assert form[address].value=="PASS" and form[tool].value=="N/A"
            assert form[address].fill.fgColor.rgb=="FFFFF2CC"
        for char, result, tooling, actual in expected:
            assert form[result].value == actual
            assert form[result].data_type == "s"
            assert form[tooling].value == "CMM"
            evidence, = [row for row in written if str(row["Char No."]) == char]
            assert evidence["Source value"] == evidence["Value written"] == actual
            assert evidence["Report SHA256"] == report_hash
        assert form["G44"].value is form["J44"].value is None
        ambiguous = [row for row in ledger if str(row["Char No."]) == "11"]
        assert {row["Source value"] for row in ambiguous} == {"6.0013", "6.0037"}
        assert all(row["Status"] == "NEEDS_REVIEW" and "AMBIGUOUS_DIM_NUMBER" in row["Reason"]
                   and row["Value written"] in (None, "") for row in ambiguous)
        record, = [row for row in ledger if "SYN-QUALITY-TEMPLATE-001" in (row["Reason"] or "")]
        assert workbook_hash in record["Reason"] and report_hash in record["Reason"]

    assert (digest(TEMPLATE), digest(source), digest(pdf)) == (template_hash, workbook_hash, report_hash)
