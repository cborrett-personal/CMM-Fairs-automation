"""Exercise transfer decisions using the parser's report evidence model."""

from dataclasses import replace

import pytest

from am_cmm.models import Measurement, ParsedReport, ReportAnnotation
from am_cmm.service import plan_transfer
from am_cmm.workbook import Form3, Target


IDENTITY = {"drawing": "SYN-ANNOTATION", "revision": "A", "serial": "SYN-01"}


def target(char="42", kind="Distance", row=17, *, result=None, tooling=None, issue=""):
    return Target(char, kind, "synthetic requirement", f"G{row}", f"J{row}", result,
                  result is not None, "" if tooling is None else tooling, tooling is not None, issue)


def reading(dim="42"):
    return Measurement(dim, "210", "8", "Diameter", "10.000", "+0.010", "-0.000",
                       "10.0042", "", 1, (9, 10), "synthetic machine rows", deviation="+0.0042")


def payload(text="+.00420", *, label="#BUB_42", page=2):
    return (ReportAnnotation(page, (11,), label, label, "Typed balloon label."),
            ReportAnnotation(page, (12,), text, label, "Typed report text."))


def form_report(targets, annotations, *, records=()):
    return (Form3("Synthetic form", "xl/worksheets/sheet1.xml", tuple(targets), IDENTITY,
                  "mm", (), (), "a" * 64),
            ParsedReport("synthetic.pdf", "b" * 64, IDENTITY, "mm", records,
                         annotations=tuple(annotations)))


@pytest.mark.parametrize(("kind", "token"), [
    ("Distance", "+.00420"),
    ("Diameter", "001.2000"),
    ("Radius", "0.000"),
    ("Radii", "1.2000"),
    ("Angle", "44.0752°"),
    ("Surface", "0.8975Ra"),
    ("Surface Finish", "+0.9000Ra"),
    ("Surface Roughness", ".9000Ra"),
])
def test_unique_exact_compatible_balloon_copies_printed_token(kind, token):
    plan = plan_transfer(*form_report([target(kind=kind)], payload(token)))

    assert plan.writes == {"G17": token}
    [write] = [row for row in plan.review_rows if row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"]
    assert write["Source kind"] == write["Source column"] == "Balloon text"
    assert write["Source annotation"] == 2
    assert write["Balloon label"] == "#BUB_42"
    assert write["Source value"] == write["Value written"] == token
    assert write["PDF page"] == 2
    assert write["Visual lines"] == "12–12"
    assert write["Report SHA256"] == "b" * 64
    assert write["Destination"] == "'Synthetic form'!G17"
    assert write["Tooling destination"] == "'Synthetic form'!J17"
    assert not write["CMM line"]
    assert "ANNOTATION_REPORTED_VALUE" in write["Reason"]
    assert "REQUIREMENT_VALIDATION_PENDING" in write["Reason"]
    assert "TOOLING_NOT_VERIFIED" in write["Validation"]
    assert plan.metadata["validation_review"] == "1"
    assert plan.metadata["oot"] == "0"
    assert [(row["Source annotation"], row["Source value"])
            for row in plan.review_rows if row["Status"] == "ANNOTATION"] == [(1, "#BUB_42"), (2, token)]


@pytest.mark.parametrize("token", [
    "1.000 X 45°",
    "01.2000x044.5000°",
    ".1250×.5000°",
    "+.2500 X +89.9990°",
    "2.50   ×  30.000°",
    "1X179.999999999999999999999999999999999999999°",
    "." + "0" * 400 + "1X45°",
])
def test_complete_positive_chamfer_preserves_entire_token_with_pending_review(token):
    plan = plan_transfer(*form_report([target(kind="Chamfer")], payload(token)))

    assert plan.writes == {"G17": token}
    [write] = [row for row in plan.review_rows if row["Status"] == "TRANSFERRED_REVIEW_REQUIRED"]
    assert write["Source kind"] == write["Source column"] == "Balloon text"
    assert write["Source value"] == write["Value written"] == token
    assert write["Source annotation"] == 2
    assert write["Balloon label"] == "#BUB_42"
    assert not write["CMM line"]
    assert "ANNOTATION_REPORTED_VALUE" in write["Reason"]
    assert "REQUIREMENT_VALIDATION_PENDING" in write["Reason"]
    assert "conformity pending independent review" in write["Validation"]
    assert "TOOLING_NOT_VERIFIED" in write["Validation"]
    assert plan.metadata["validation_review"] == "1"
    assert plan.metadata["oot"] == "0"


@pytest.mark.parametrize("token", [
    "-1X45°", "−1X45°", "-0.000X45°", "+0.000X45°", "0X45°",
    "1X-45°", "1X−45°", "1X-0.000°", "1X+0.000°", "1X0°",
    "1X180°", "1X180.000°", "1X180.000000000000000000000000000000000000001°", "1X181°",
    "NaNX45°", "infX45°", "InfinityX45°", "1XNaN°", "1Xinf°", "1XInfinity°",
    "1e-3X45°", "1X4.5e1°", "1mmX45°", "1X45deg", "1X45°mm",
    "1X45", "X45°", "1X°", "1X45° TYP", "1X45° note", "1X45°X2",
    "1X2X45°", "1XX45°", "1,25X45°", "1.X45°", "1X45.°",
    " 1X45°", "1X45° ", "1\tX45°", "1X\t45°", "1\nX45°", "1\u00a0X45°",
])
def test_incomplete_or_nonpositive_chamfer_remains_unresolved(token):
    plan = plan_transfer(*form_report([target(kind="Chamfer")], payload(token)))

    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert "ANNOTATION_VALUE_UNSUPPORTED" in review["Reason"]
    assert review["Source value"] == token


@pytest.mark.parametrize("kind", [
    "Distance", "Diameter", "Radius", "Radii", "Angle", "Surface", "Note", "Chamfer detail",
])
def test_complete_chamfer_requires_explicit_chamfer_type(kind):
    plan = plan_transfer(*form_report([target(kind=kind)], payload("1.000 X 45°")))

    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert "ANNOTATION_VALUE_UNSUPPORTED" in review["Reason"]


def test_complete_chamfer_stays_held_on_machine_source_collision():
    plan = plan_transfer(*form_report(
        [target(kind="Chamfer")], payload("1.000 X 45°"), records=(reading(),),
    ))

    assert not plan.writes
    reviews = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert {row["Source kind"] for row in reviews} == {"Machine record", "Balloon text"}
    assert all("ANNOTATION_SOURCE_COLLISION" in row["Reason"] for row in reviews)


@pytest.mark.parametrize("annotations", [
    payload("1.000 X 45°") + (payload(page=3)[0],),
    payload("1.000 X 45°") + (payload("1.000 X 45°")[1],),
    (payload("1.000 X 45°")[1],),
])
def test_complete_chamfer_requires_one_label_and_one_payload(annotations):
    plan = plan_transfer(*form_report([target(kind="Chamfer")], annotations))

    assert not plan.writes
    assert all("ANNOTATION_SOURCE_AMBIGUOUS" in row["Reason"]
               for row in plan.review_rows if row["Char No."] == "42")


def test_complete_chamfer_is_not_broadcast_to_suffix_targets():
    plan = plan_transfer(*form_report(
        [target("42A", "Chamfer"), target("42B", "Chamfer", row=18)], payload("1.000 X 45°"),
    ))

    assert not plan.writes
    reviews = [row for row in plan.review_rows if row["Char No."] in {"42A", "42B"}]
    assert len(reviews) == 2
    assert all("INSTANCE_MAPPING_UNVERIFIED" in row["Reason"] for row in reviews)


@pytest.mark.parametrize(("kind", "token"), [
    ("Distance", "-0.000"),
    ("Diameter", "-0.500"),
    ("Radius", "−0.000"),
    ("Distance", "1.000 X 45°"),
    ("Distance", "1.23 mm"),
    ("Distance X", "1.23"),
    ("Distance", "40.00°"),
    ("Angle", "40.00"),
    ("Surface Finish", "0.500"),
    ("Angle", "0.500Ra"),
    ("Position", "0.500"),
    ("Note", "0.500"),
])
def test_unsupported_text_is_annotation_backed_but_unresolved(kind, token):
    plan = plan_transfer(*form_report([target(kind=kind)], payload(token)))
    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert "ANNOTATION_" in review["Reason"]
    assert "NO_CMM_RECORD" not in review["Reason"]
    assert review["Source value"] == token


@pytest.mark.parametrize("annotations", [
    payload() + (payload(page=3)[0],),
    payload() + (payload()[1],),
    (payload()[1],),
    payload(label="BUB_42"),
])
def test_unverified_label_occurrence_or_payload_count_prevents_transfer(annotations):
    plan = plan_transfer(*form_report([target()], annotations))
    assert not plan.writes


def test_duplicate_exact_targets_do_not_authorize_an_annotation_write():
    plan = plan_transfer(*form_report([target(), target(row=18)], payload()))
    assert not plan.writes
    reviews = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert len(reviews) == 2
    assert all("ANNOTATION_" in row["Reason"] for row in reviews)


def test_balloon_payload_cannot_be_broadcast_to_suffixes():
    plan = plan_transfer(*form_report([target("42A"), target("42B", row=18)], payload()))
    assert not plan.writes
    for key in ("42A", "42B"):
        [evidence] = [row for row in plan.review_rows if row["Char No."] == key]
        assert "ANNOTATION_" in evidence["Reason"] and "INSTANCE_MAPPING_UNVERIFIED" in evidence["Reason"]
        assert evidence["Candidate targets"] == "42A, 42B"


def test_machine_text_collision_holds_both_even_when_reported_values_are_equal():
    plan = plan_transfer(*form_report(
        [target(kind="Diameter")], payload("10.0042"), records=(reading(),),
    ))
    assert not plan.writes
    reviews = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert {row["Source kind"] for row in reviews} == {"Machine record", "Balloon text"}
    assert all("ANNOTATION_SOURCE_COLLISION" in row["Reason"] for row in reviews)


@pytest.mark.parametrize("tool", ["Height gauge", "=OTHER!B4"])
def test_annotation_can_fill_result_without_replacing_existing_method(tool):
    plan = plan_transfer(*form_report([target(tooling=tool)], payload()))
    assert plan.writes == {"G17": "+.00420"}


@pytest.mark.parametrize("result", [0, "=1+2"])
def test_existing_result_has_annotation_trace_but_is_never_validated(result):
    plan = plan_transfer(*form_report([target(result=result)], payload()))
    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert review["Status"] == "KEPT_EXISTING"
    assert review["Existing value"] == result
    assert review["Source annotation"] == 2
    assert "REQUIREMENT_VALIDATION_PENDING" not in review["Reason"]


def test_document_block_remains_in_effect_for_supported_text():
    form, report = form_report([target()], payload())
    plan = plan_transfer(form, replace(report, units="in"))
    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert review["Status"] == "BLOCKED"
    assert "UNIT_CONFLICT_OR_UNSUPPORTED" in review["Reason"]
    assert review["Source annotation"] == 2


def test_local_target_issue_remains_in_effect_for_supported_text():
    plan = plan_transfer(*form_report([target(issue="UNVERIFIED_REQUIREMENT_FORMAT")], payload()))
    assert not plan.writes
    [review] = [row for row in plan.review_rows if row["Char No."] == "42"]
    assert "UNVERIFIED_REQUIREMENT_FORMAT" in review["Reason"]
    assert "ANNOTATION_" in review["Reason"]


def test_unique_printed_pass_is_a_highlighted_reported_group_verdict():
    plan=plan_transfer(*form_report([target()],payload("PASS")))
    assert plan.writes=={"G17":"PASS","J17":"N/A"}
    assert set(plan.highlights)=={"G17","J17"}
    [row]=[row for row in plan.review_rows if row["Char No."]=="42"]
    assert row["Group verdict"]=="PASS" and row["Group targets"]=="42"
    assert "REPORTED_GROUP_PASS" in row["Reason"] and "ENGINEER_REVIEW_REQUIRED" in row["Reason"]
