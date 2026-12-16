"""A reported PASS owns a complete verified group, never selected readings."""

from dataclasses import replace

import pytest

from am_cmm.models import Measurement, ParsedReport, ReportAnnotation
from am_cmm.verdicts import GroupPass, group_target_keys as scope, resolve_group_passes as resolve
from am_cmm.workbook import Form3, Target


def form(*keys):
    return Form3("Synthetic form", "xl/worksheets/sheet1.xml", tuple(
        Target(key, "Position", "synthetic requirement", f"G{row}", f"J{row}", None, False, "", False)
        for row, key in enumerate(keys, 17)
    ), {}, "mm", (), (), "a" * 64)


def report(parent="07", text="PASS"):
    label = f"#BUB_{parent}"
    return ParsedReport("synthetic.pdf", "b" * 64, annotations=(
        ReportAnnotation(1, (4,), label, label, "Synthetic label"),
        ReportAnnotation(1, (5,), text, label, "Synthetic payload"),
    ))


def reading(dim="07"):
    return Measurement(dim, "210", "8", "Diameter", "10.000", "+0.010", "-0.010",
                       "10.0042", "", 1, (9, 10), "synthetic machine rows")


def test_one_reported_pass_owns_the_complete_group_in_canonical_order():
    resolution = resolve(form("07B", "07A"), report())

    assert resolution.groups == {
        "07A": GroupPass("07", 2, ("07A", "07B")),
        "07B": GroupPass("07", 2, ("07A", "07B")),
    }
    assert resolution.errors == {}


@pytest.mark.parametrize("keys, expected", [
    (("07",), ("07",)),
    (("07A",), ("07A",)),
    (("07C", "07A", "07B"), ("07A", "07B", "07C")),
    (("7A", "07B", "7B", "07A"), ("07A", "07B")),
])
def test_scope_is_complete_and_preserves_exact_parent_strings(keys, expected):
    assert scope(form(*keys), "07") == expected


@pytest.mark.parametrize("parent", ["", "07A", " 07", "7.0", 7, None])
def test_scope_requires_an_exact_numeric_parent_string(parent):
    assert scope(form("07A", "07B"), parent) == ()


@pytest.mark.parametrize("keys", [
    (), ("7A", "7B"), ("07B",), ("07A", "07C"), ("07Z",),
    ("07A", "07A"), ("07", "07"), ("07", "07A", "07B"),
    ("07A", "07B", "07a"), ("07A", "07B", "07AA"),
    ("07A", "07B", "07-1"), ("07A", "07B", "07 C"),
    ("07A", "07B", "07.0"),
])
def test_missing_duplicate_mixed_or_unsupported_scope_is_never_partial(keys):
    source_form = form(*keys)

    assert scope(source_form, "07") == ()
    resolution = resolve(source_form, report())
    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}


@pytest.mark.parametrize("kind", ["Note", " NOTE ", "nOtE", "", " \t "])
def test_note_or_empty_type_in_any_target_holds_the_entire_group(kind):
    source_form = form("07A", "07B")
    source_form = replace(source_form, targets=(source_form.targets[0],
                          replace(source_form.targets[1], type_label=kind)))

    assert scope(source_form, "07") == ()
    resolution = resolve(source_form, report())
    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}


@pytest.mark.parametrize("kind", ["Position", "Flatness", "Thread", "Chamfer", "Distance", "Profile of surface"])
def test_reported_pass_accepts_an_explicit_measurement_type_without_numeric_family_rules(kind):
    source_form = form("07A", "07B")
    source_form = replace(source_form, targets=tuple(replace(target, type_label=kind)
                                                    for target in source_form.targets))

    resolution = resolve(source_form, report())

    assert set(resolution.groups) == {"07A", "07B"}
    assert resolution.errors == {}


@pytest.mark.parametrize("existing", [None, 0, "=1+2", "prior measurement"])
def test_target_issue_holds_scope_even_when_the_affected_result_already_exists(existing):
    source_form = form("07A", "07B")
    source_form = replace(source_form, targets=(source_form.targets[0], replace(
        source_form.targets[1], issue="UNVERIFIED_REQUIREMENT_FORMAT",
        existing_result=existing, results_present=existing is not None,
    )))

    assert scope(source_form, "07") == ()
    resolution = resolve(source_form, report())
    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}


@pytest.mark.parametrize("affected, change", [
    (1, {"results_cell": "G17"}),
    (1, {"tooling_cell": "J17"}),
    (1, {"results_cell": "J17"}),
    (1, {"tooling_cell": "G17"}),
    (0, {"tooling_cell": "G17"}),
    (2, {"results_cell": "G17"}),
    (2, {"tooling_cell": "J17"}),
    (2, {"results_cell": "J17"}),
    (2, {"tooling_cell": "G17"}),
])
def test_results_or_tooling_sharing_with_any_form_target_holds_the_whole_group(affected, change):
    source_form = form("07A", "07B", "99")
    targets = list(source_form.targets)
    targets[affected] = replace(targets[affected], **change)
    source_form = replace(source_form, targets=tuple(targets))

    assert scope(source_form, "07") == ()
    resolution = resolve(source_form, report())
    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}


@pytest.mark.parametrize("field, address", [
    ("results_cell", ""), ("tooling_cell", ""), ("results_cell", "G0"),
    ("tooling_cell", "J17:J18"), ("results_cell", "XFE17"),
    ("tooling_cell", "J1048577"),
])
def test_group_scope_requires_verified_single_cell_destinations(field, address):
    source_form = form("07A", "07B")
    source_form = replace(source_form, targets=(replace(source_form.targets[0], **{field: address}),
                                               source_form.targets[1]))
    assert scope(source_form, "07") == ()


@pytest.mark.parametrize("existing", [0, "=1+2", "PASS", "prior measurement"])
def test_existing_entries_do_not_remove_targets_or_reassign_the_shared_source(existing):
    source_form = form("07A", "07B")
    source_form = replace(source_form, targets=(replace(
        source_form.targets[0], existing_result=existing, results_present=True,
        existing_tooling="Height gauge", tooling_present=True,
    ), source_form.targets[1]))

    resolution = resolve(source_form, report())

    assert scope(source_form, "07") == ("07A", "07B")
    assert set(resolution.groups) == {"07A", "07B"}
    assert resolution.groups["07A"].targets == ("07A", "07B")
    assert resolution.groups["07A"].annotation_index == resolution.groups["07B"].annotation_index == 2
    assert resolution.errors == {}
    assert source_form.targets[0].existing_result == existing


@pytest.mark.parametrize("extra", ["PASS", "FAIL", "0.001", "1 X 45°", ""])
def test_every_payload_under_the_parent_counts_against_unique_pass_evidence(extra):
    source_report = report()
    source_report = replace(source_report, annotations=source_report.annotations + (
        ReportAnnotation(1, (6,), extra, "#BUB_07", "Synthetic competing payload"),
    ))

    resolution = resolve(form("07A", "07B"), source_report)

    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}
    assert "payload" in resolution.errors["07"].casefold()


@pytest.mark.parametrize("annotations", [
    report().annotations[1:],
    report().annotations + (report().annotations[0],),
    (replace(report().annotations[0], text="#BUB_7"), report().annotations[1]),
])
def test_pass_requires_exactly_one_raw_matching_label(annotations):
    resolution = resolve(form("07A", "07B"), replace(report(), annotations=annotations))

    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}
    assert "label" in resolution.errors["07"].casefold()


@pytest.mark.parametrize("changes", [
    {}, {"actual": ""}, {"element_name": "07A"}, {"characteristic": "Unsupported"},
])
def test_any_machine_reading_under_the_exact_parent_blocks_group_pass(changes):
    source_report = replace(report(), records=(replace(reading(), **changes),))

    resolution = resolve(form("07A", "07B"), source_report)

    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}
    assert "machine" in resolution.errors["07"].casefold()


def test_other_numeric_parent_text_and_machine_sources_do_not_compete():
    source_report = replace(report(), records=(reading("7"),),
                            annotations=report("7", "FAIL").annotations + report().annotations)

    resolution = resolve(form("7A", "7B", "07B", "07A"), source_report)

    assert set(resolution.groups) == {"07A", "07B"}
    assert resolution.groups["07A"].parent == "07"
    assert resolution.groups["07A"].annotation_index == 4
    assert resolution.errors == {}


@pytest.mark.parametrize("blocked", [("07",), {"07": "unresolved explicit mapping"}, ["07"]])
def test_explicit_mapping_error_cannot_fall_back_to_group_pass(blocked):
    resolution = resolve(form("07A", "07B"), report(), blocked_parents=blocked)

    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}
    assert "mapping" in resolution.errors["07"].casefold()


def test_blocked_parent_comparison_preserves_leading_zeros():
    resolution = resolve(form("07A", "07B"), report(), blocked_parents=("7",))

    assert set(resolution.groups) == {"07A", "07B"}
    assert resolution.errors == {}


@pytest.mark.parametrize("text", [
    "0.001", "1 X 45°", "FAIL", "UNABLE TO MEASURE", "Pass", "pass", " PASS", "PASS ", "PASS\n",
])
def test_only_literal_pass_is_a_group_verdict_and_normal_sources_do_not_add_group_errors(text):
    resolution = resolve(form("07A", "07B"), report(text=text), blocked_parents=("07",))

    assert resolution.groups == resolution.errors == {}


@pytest.mark.parametrize("label", ["BUB_07", "#BUB_07A", "#BUB_ 07", "#BUB_07 ", "#bub_07"])
def test_pass_with_an_unsupported_label_cannot_acquire_a_numeric_parent(label):
    source_report = report()
    source_report = replace(source_report, annotations=tuple(
        replace(annotation, balloon_label=label,
                text=label if index == 0 else annotation.text)
        for index, annotation in enumerate(source_report.annotations)
    ))

    assert resolve(form("07A", "07B"), source_report).groups == {}


def test_two_independent_pass_groups_preserve_their_own_source_indices_and_full_scope():
    source_report = replace(report(), annotations=report().annotations + report("08").annotations)

    resolution = resolve(form("08", "07B", "07A"), source_report)

    assert set(resolution.groups) == {"07A", "07B", "08"}
    assert resolution.groups["07A"].annotation_index == 2
    assert resolution.groups["07A"].targets == ("07A", "07B")
    assert resolution.groups["08"].annotation_index == 4
    assert resolution.groups["08"].targets == ("08",)
    assert resolution.errors == {}


def test_bad_candidate_group_does_not_hide_an_independent_verified_pass():
    source_report = replace(report(), annotations=report().annotations + report("08").annotations)

    resolution = resolve(form("08", "07A", "07C"), source_report)

    assert set(resolution.groups) == {"08"}
    assert set(resolution.errors) == {"07"}


def test_global_document_issues_are_left_for_service_checks_without_losing_association():
    source_form = replace(form("07A", "07B"), units="", identities={},
                          issues=("WORKBOOK_METADATA_UNVERIFIED",))
    source_report = replace(report(), units="in", identities={"drawing": "SYN-OTHER"},
                            issues=("Synthetic report issue",))

    resolution = resolve(source_form, source_report)

    assert set(resolution.groups) == {"07A", "07B"}
    assert resolution.errors == {}


def test_annotations_are_not_reordered_or_mutated_to_choose_a_destination():
    source_report = report()
    source_report = replace(source_report, annotations=source_report.annotations[::-1])
    source_form = form("07B", "07A")

    resolution = resolve(source_form, source_report)

    assert resolution.groups["07A"].annotation_index == 1
    assert resolution.groups["07B"].annotation_index == 1
    assert source_form.targets[0].char_no == "07B"
    assert source_report.annotations[0].text == "PASS"


@pytest.mark.parametrize("label_change, payload_change", [
    ({}, {"page": 2}),
    ({"page": 0}, {"page": 0}),
    ({}, {"visual_lines": (3,)}),
    ({}, {"visual_lines": (4,)}),
    ({"visual_lines": (4, 5)}, {"visual_lines": (5, 6)}),
    ({"visual_lines": ()}, {}),
    ({}, {"visual_lines": ()}),
    ({}, {"visual_lines": (0,)}),
    ({}, {"visual_lines": (6, 5)}),
])
def test_pass_requires_valid_printed_positions_after_its_label_on_the_same_page(label_change, payload_change):
    label, payload = report().annotations
    source_report = replace(report(), annotations=(replace(label, **label_change),
                                                   replace(payload, **payload_change)))

    resolution = resolve(form("07A", "07B"), source_report)

    assert resolution.groups == {}
    assert set(resolution.errors) == {"07"}
    assert "position" in resolution.errors["07"].casefold()


def test_unrelated_destination_collision_does_not_change_this_group_association():
    source_form = form("07A", "07B", "98", "99")
    source_form = replace(source_form, targets=source_form.targets[:3] + (
        replace(source_form.targets[3], results_cell="G19"),
    ))

    assert scope(source_form, "07") == ("07A", "07B")
