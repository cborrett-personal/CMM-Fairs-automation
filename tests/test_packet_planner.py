from dataclasses import replace
from hashlib import sha256

import pytest

from am_cmm.models import Measurement, ParsedReport, ReportAnnotation
from am_cmm.packet import plan_packet
from am_cmm.packet_models import (
    ControlColumn, ManualGroupScope, ReportArticle, SourceRef, TargetBinding, TransferOptions,
    load_transfer_options,
)
from am_cmm.workbook import Form3, Target


DRAWING = {"drawing": "SYNTHETIC-DRAWING", "revision": "C"}


def digest(name):
    return sha256(name.encode()).hexdigest()


def target(key, row, kind="Distance", requirement="3.0", **fields):
    defaults = dict(existing_result=None, results_present=False, existing_tooling="", tooling_present=False)
    return Target(key, kind, requirement, f"G{row}", f"J{row}", **(defaults | fields))


def form(*targets, identities=None, units="mm", issues=()):
    return Form3("Form 3", "sheet.xml", targets, DRAWING if identities is None else identities,
                 units, issues, (), digest("synthetic fair"), reporting_groups=True)


def reading(dim, visual, value="3.0120", kind="Distance X", *, page=1, **fields):
    defaults = dict(line_no=str(visual), element_no=str(visual), characteristic=kind,
                    nominal="3.0", upper="0.20", lower="-0.20", actual=value, error="",
                    page=page, visual_lines=(visual, visual + 1), raw_text=f"dim {dim} {kind} {value}")
    return Measurement(dim_no=dim, **(defaults | fields))


def annotation(line, text, label=""):
    return ReportAnnotation(1, (line,), text, label, "synthetic manual entry")


def report(label="setup A", *records, serial="41", units="mm", identities=None, annotations=(), issues=()):
    identities = (DRAWING | {"serial": serial}) if identities is None else identities
    return ParsedReport(label, digest(label), identities, units, records, issues, (), annotations)


def options(**fields):
    return TransferOptions(**fields)


def machine_ref(source, index, column="Actual", **fields):
    return SourceRef(source.sha256, "machine", index, column, **fields)


def manual_ref(source, index, **fields):
    return SourceRef(source.sha256, "manual", index, "annotation", **fields)


def plan(workbook, *reports, **settings):
    return plan_packet(workbook, reports, options(**settings))


def test_explicit_scalar_and_zero_error_use_their_printed_column():
    workbook = form(target("4", 17), target("9", 18, "Parallelism"))
    source = report("setup A", reading("4", 11, "3.078200", deviation=".25"),
                    reading("9", 21, "", "Parallelism", error="0.000"))
    result = plan(workbook, source)
    assert dict(result.writes) == {"G17": "3.078200", "J17": "CMM", "G18": "0.000", "J18": "CMM"}
    assert [d.selections[0].resolved_column for d in result.decisions] == ["Actual", "Error"]


def test_articles_partition_before_dim_and_exact_duplicate_pdf_deduplicates():
    workbook = form(target("4", 17), target("9", 18))
    first = report("setup A", reading("4", 1, "3.010"), reading("9", 4, "3.080"))
    second = report("setup B", reading("4", 1, "3.110"), reading("9", 4, "3.180"), serial="42")
    assert plan(workbook, first, second).blocked
    assert plan(workbook, first, second, selected_article="unknown").blocked
    assert plan(workbook, first, second, report_articles=(
        ReportArticle(first.sha256, "custom"), ReportArticle(second.sha256, "custom"),
    )).blocked
    result = plan(workbook, replace(first, source="copy"), first, second, selected_article="42")
    assert dict(result.writes)["G17"] == "3.110"
    assert dict(result.writes)["G18"] == "3.180"
    assert result.coverage.source_items == 4
    assert result.coverage.other_article_sources == 2


def test_complementary_text_serials_require_explicit_article_mapping():
    workbook = form(target("1", 17), target("2", 18))
    first = report("setup A", reading("1", 1), serial="prototype left")
    second = report("setup B", reading("2", 1), serial="prototype right")
    assert plan(workbook, first, second).blocked
    mappings = (ReportArticle(first.sha256, "prototype"), ReportArticle(second.sha256, "prototype"))
    assert plan(workbook, first, second, report_articles=mappings).coverage.transferred_targets == 2
    conflicting = replace(second, identities=second.identities | {"revision": "D"})
    assert plan(workbook, first, conflicting, report_articles=mappings).blocked


def test_missing_metadata_confirmation_keeps_missing_evidence_and_cannot_override_conflict():
    workbook = form(target("1", 17), identities={}, units="",
                    issues=("IDENTITY_MISSING: drawing absent",))
    source = report("setup A", reading("1", 1))
    assert plan(workbook, source, dimensional_units="mm").blocked
    result = plan(workbook, source, dimensional_units="mm", pairing_confirmed=True)
    assert not result.blocked
    assert any("IDENTITY_MISSING" in warning for warning in result.warnings)
    assert any("UNITS" in warning for warning in result.warnings)
    assert plan(replace(workbook, identities={"drawing": "ANOTHER"}), source,
                dimensional_units="mm", pairing_confirmed=True).blocked
    assert plan(workbook, replace(source, units="in"), dimensional_units="mm", pairing_confirmed=True).blocked
    assert plan(replace(workbook, issues=("UNVERIFIED_CHAR_NO_FORMULA: C17",)), source,
                dimensional_units="mm", pairing_confirmed=True).blocked


def test_malformed_duplicate_report_and_unsupported_zero_record_package_block():
    workbook = form(target("1", 17))
    source = report("setup A", reading("1", 1))
    assert plan(workbook, source, replace(source, records=(reading("1", 1, "7.20"),))).blocked
    assert plan(workbook, report()).blocked


def test_formula_and_one_axis_position_copy_actual_while_polar_needs_control_mapping():
    workbook = form(target("4", 17), target("9", 18, "Position"), target("11", 19))
    source = report("setup A", reading("4", 1, "-3.0200", "Position X", axis="X"),
                    reading("9", 4, "1.1550", "Position", axis="Rzx", detail_axis="PH",
                            detail_actual="82.1", error="0.0170", deviation="0.0200"),
                    reading("11", 7, "5.020", "Formula calculation", element_no=""))
    result = plan(workbook, source)
    assert dict(result.writes) == {"G17": "-3.0200", "J17": "CMM", "G19": "5.020", "J19": "CMM"}
    assert "RESULT_COLUMN_UNRESOLVED" in result.decisions[1].reasons
    selected = plan(workbook, source, control_columns=(ControlColumn("9", "Error"),))
    assert dict(selected.writes)["G18"] == "0.0170"
    assert selected.sources[1].detail_actual == "82.1"


def test_magnitude_is_opt_in_and_transforms_negative_program_interval():
    workbook = form(target("1", 17, requirement="3.0 +0.10 / -0.20"),
                    target("2", 18, "Parallelism"))
    source = report("setup A", reading("1", 1, "-3.180", nominal="-3.0", upper="0.20", lower="-0.10"),
                    reading("2", 4, "-0.010", "Parallelism"))
    result = plan(workbook, source, scalar_magnitude=True)
    first, second = result.decisions
    assert first.rendered_value == "3.180"
    assert first.selections[0].raw_token == "-3.180"
    assert "PROGRAM_REQUIREMENT_TOLERANCE_CONFLICT" not in first.validation_flags
    assert "OUT_OF_TOLERANCE" in first.validation_flags
    assert second.rendered_value == "-0.010"


@pytest.mark.parametrize(("requirement", "flag"), [
    ("¡legacy glyph", "REQUIREMENT_DECODE_PENDING"),
    ("3.0", "TOLERANCE_NOT_VERIFIED"),
    ("=", "EQUALITY_VALIDATION_PENDING"),
    ("(3.0)", "REFERENCE"),
    ("[3.0]", "BASIC"),
    ("3.0 ±0.01 ALONG THE GROOVE", "OUT_OF_TOLERANCE"),
])
def test_requirement_validation_is_independent_of_direct_copy(requirement, flag):
    result = plan(form(target("6", 17, requirement=requirement)), report("setup A", reading("6", 1)))
    assert result.decisions[0].rendered_value == "3.0120"
    assert flag in result.decisions[0].validation_flags


def test_program_conflict_stays_visible_beside_valid_result():
    result = plan(form(target("6", 17, requirement="2.50 ±0.02")),
                  report("setup A", reading("6", 1)))
    assert result.decisions[0].rendered_value == "3.0120"
    assert {"PROGRAM_REQUIREMENT_NOMINAL_CONFLICT", "OUT_OF_TOLERANCE"} <= set(result.decisions[0].validation_flags)


def test_angle_with_conflicting_nominals_requires_a_verified_frame():
    workbook = form(target("6", 17, "Angle", "27.5° ±0.25°"))
    source = report("setup A", reading("6", 1, "117.6120", "ZX-angle", nominal="117.5"))
    result = plan(workbook, source)
    assert result.decisions[0].disposition == "unresolved"
    assert "TRANSFORM_UNVERIFIED" in result.decisions[0].reasons
    assert not result.writes
    assert result.sources[0].actual == "117.6120"


def test_explicit_same_angle_binding_preserves_actual_and_nominal_conflict():
    workbook = form(target("6", 17, "Angle", "27.5° ±0.25°"))
    source = report("setup A", reading("6", 1, "117.6120", "ZX-angle", nominal="117.5"))
    generic = TargetBinding("6", (machine_ref(source, 1),))
    assert plan(workbook, source, bindings=(generic,)).blocked
    identity = TargetBinding("6", (machine_ref(source, 1, role="angle", transform="identity"),))
    approved = plan(workbook, source, bindings=(identity,))
    assert dict(approved.writes)["G17"] == "117.6120"
    assert "PROGRAM_REQUIREMENT_NOMINAL_CONFLICT" in approved.decisions[0].validation_flags


def test_angle_with_undecoded_requirement_keeps_its_numbered_actual():
    workbook = form(target("6", 17, "Angle", "¡ unreadable glyph"))
    source = report("setup A", reading("6", 1, "117.6120", "ZX-angle", nominal="117.5"))
    result = plan(workbook, source)
    assert dict(result.writes)["G17"] == "117.6120"
    assert "REQUIREMENT_DECODE_PENDING" in result.decisions[0].validation_flags


def test_bare_list_preserves_equal_values_and_printed_order_across_interleaved_records():
    workbook = form(target("9", 17), target("10", 18))
    one = reading("9", 1, "3.1", line_no="90", element_no="3")
    mid = reading("10", 3, "4.00", element_no="3")
    two = reading("9", 5, "3.1", line_no="10")
    three = reading("9", 1, "3.4", page=2)
    original = plan(workbook, report("setup A", one, mid, two, three))
    changed = plan(workbook, report("setup changed", three, replace(mid, actual="4.011"), two, one))
    assert dict(original.writes)["G17"] == dict(changed.writes)["G17"] == "3.1\n3.1\n3.4"
    assert dict(changed.writes)["G18"] == "4.011"
    assert original.coverage.selected_readings == original.coverage.unique_selected_sources == 4


def test_slots_require_selection_allow_prefix_and_hold_remeasurements_or_excess():
    workbook = form(target("4A", 17), target("4B", 18), target("4C", 19))
    first = reading("4", 2, "1.100", element_no="30", line_no="70")
    second = reading("4", 9, "1.200", element_no="31", line_no="50")
    assert plan(workbook, report("setup A", first, second)).coverage.unresolved_targets == 3
    result = plan(workbook, report("setup A", second, first), reporting_slots=True)
    assert [d.disposition for d in result.decisions] == ["partial", "partial", "unresolved"]
    assert dict(result.writes)["G17"] == "1.100"
    assert dict(result.writes)["G18"] == "1.200"
    assert "PARTIAL_GROUP" in result.decisions[2].reasons
    repeated = replace(second, element_no=first.element_no)
    assert not plan(workbook, report("setup A", first, repeated), reporting_slots=True).writes
    excess = (first, second, reading("4", 15), reading("4", 20))
    assert not plan(workbook, report("setup A", *excess), reporting_slots=True).writes


def test_diameter_depth_and_explicit_chamfer_length_are_partial():
    workbook = form(target("1", 17, "Diameter/Depth"), target("2", 18, "Chamfer"))
    source = report("setup A", reading("1", 1, "1.120", "Diameter"), reading("2", 4, "0.710"))
    direct = plan(workbook, source)
    assert dict(direct.writes)["G17"] == "1.120"
    assert direct.decisions[0].disposition == "partial"
    assert direct.decisions[1].disposition == "unresolved"
    scoped = plan(workbook, source, bindings=(TargetBinding("2", (machine_ref(source, 2, role="length"),)),))
    assert dict(scoped.writes)["G18"] == "0.710"
    assert scoped.decisions[1].disposition == "partial"


def test_manual_tokens_and_duplicate_balloon_variants_keep_source_kind():
    workbook = form(target("1", 17, "Radius"), target("2", 18, "Surface Finish"),
                    target("3", 19, "Chamfer"), target("4", 20, "Angle"))
    source = report(annotations=(
        annotation(2, "R 2.020 mm", "#bub_1"), annotation(4, "Ra 1.20 µm", "BUB 2"),
        annotation(6, "0.80 × 31.00°", "BUB_3"), annotation(8, "+31.10°", "#BUB_4"),
    ))
    result = plan(workbook, source)
    assert dict(result.writes) == {"G17": "R 2.020 mm", "G18": "Ra 1.20 µm",
                                   "G19": "0.80 × 31.00°", "G20": "+31.10°"}
    repeated = replace(source, annotations=(
        annotation(1, "#BUB_1", "#BUB_1"), annotation(2, "R 2.020 mm", "#BUB_1"),
        annotation(3, "Bub 1", "Bub 1"), annotation(4, "R 2.050 mm", "Bub 1"),
    ))
    assert not plan(workbook, repeated, reporting_slots=True).writes


def test_manual_pass_quantity_and_approved_scope_require_suitable_targets():
    workbook = form(target("2A", 17, "Thread"), target("2B", 18, "Thread"),
                    target("3", 19, "Thread", "M3 × 0.5 (4 OFF)"), target("4", 20, "Distance"))
    source = report(annotations=(annotation(2, "PASS X2", "#BUB_2"), annotation(4, "PASS X4", "#BUB_3"),
                                 annotation(6, "PASS", "#BUB_4")))
    result = plan(workbook, source)
    assert dict(result.writes) == {"G17": "CONFORMS", "J17": "Thread Gauge",
                                   "G18": "CONFORMS", "J18": "Thread Gauge",
                                   "G19": "CONFORMS", "J19": "Thread Gauge"}
    assert "INFERRED_TOOLING" in result.decisions[0].validation_flags
    assert result.coverage.selected_readings == 3
    assert result.coverage.unique_selected_sources == 2
    no_quantity = replace(source, annotations=(annotation(2, "PASS", "#BUB_2"),))
    shared = plan(workbook, no_quantity)
    assert dict(shared.writes) == {"G17": "CONFORMS", "J17": "Thread Gauge",
                                   "G18": "CONFORMS", "J18": "Thread Gauge"}
    assert all(d.selections[0].rule == "SHARED_PARENT_READING" for d in shared.decisions[:2])
    scope = ManualGroupScope(manual_ref(no_quantity, 1, role="pass"), ("2A", "2B"))
    assert dict(plan(workbook, no_quantity, manual_group_scopes=(scope,)).writes)["G18"] == "CONFORMS"


@pytest.mark.parametrize(("quantity", "passes"), [
    ("3-OFF", True), ("3 - OFF", True), ("3.3-OFF", False), ("3,3-OFF", False),
    ("-3-OFF", False), ("− 3-OFF", False),
])
def test_thread_pass_quantity_accepts_hyphenated_positive_integer(quantity, passes):
    workbook = form(target("2", 17, "Thread", f"M3 × 0.5 ({quantity})"))
    source = report(annotations=(annotation(2, "PASS X3"),))
    scope = ManualGroupScope(manual_ref(source, 1, role="pass"), ("2",))
    result = plan(workbook, source, manual_group_scopes=(scope,))
    assert dict(result.writes) == ({"G17": "CONFORMS", "J17": "Thread Gauge"} if passes else {})


def test_bounded_chamfer_continuation_retains_printed_token_and_unit_pending():
    workbook = form(target("1", 17), target("2", 18, "Chamfer"), target("3", 19))
    token = "0.47 X45"
    source = report("setup A", reading("1", 3), reading("3", 12), annotations=(annotation(8, token),))
    pending = plan(workbook, source)
    assert dict(pending.writes)["G18"] == token
    assert dict(pending.writes)["J18"] == "CMM"
    assert pending.decisions[1].selections[0].rule == "NUMBERED_CONTINUATION"
    assert pending.sources[-1].candidate_targets == ("2",)
    assert pending.decisions[1].disposition == "transferred"
    approved = plan(workbook, source, bindings=(TargetBinding("2", (manual_ref(source, 1),)),))
    assert dict(approved.writes)["G18"] == token
    assert "J18" not in dict(approved.writes)
    assert "MANUAL_ANGLE_UNIT_NOT_PRINTED" in approved.decisions[1].validation_flags
    assert approved.decisions[1].selections[0].raw_token == token


@pytest.mark.parametrize("token", [
    "0.47 X", "X45", "0.47 X45 DEV", "−0.47 X45", "0.47 X-45",
    "0 X45", "1 X0", "1 X180", "1 X999", "0.000 X45°", "1 X180.000°",
])
def test_manual_chamfer_rejects_incomplete_wrong_and_out_of_range_compounds(token):
    workbook = form(target("2", 17, "Chamfer"))
    source = report(annotations=(annotation(8, token, "#BUB_2"),))
    result = plan(workbook, source)
    assert "G17" not in dict(result.writes)
    assert result.sources[-1].raw_text == token


@pytest.mark.parametrize(("token", "unprinted_unit"), [(".0001 X.0001", True), ("+1 mm × +179.999°", False)])
def test_manual_chamfer_keeps_valid_boundary_values_and_printed_spelling(token, unprinted_unit):
    workbook = form(target("2", 17, "Chamfer"))
    source = report(annotations=(annotation(8, token, "#BUB_2"),))
    result = plan(workbook, source)
    assert dict(result.writes)["G17"] == token
    assert ("MANUAL_ANGLE_UNIT_NOT_PRINTED" in result.decisions[0].validation_flags) == unprinted_unit


def test_explicit_unable_interval_never_expands_backwards_and_does_not_supply_tool():
    workbook = form(*(target(str(key), row, "Radius") for row, key in enumerate((7, 8, 9, 10, 11), 17)))
    source = report(annotations=(annotation(2, "UNABLE TO CHECK BUB 8–10", "BUB_7"),))
    result = plan(workbook, source)
    assert dict(result.writes) == {f"G{row}": "UNABLE TO CHECK BUB 8–10" for row in (18, 19, 20)}
    assert result.decisions[0].disposition == result.decisions[-1].disposition == "source_absent"


def test_unlabelled_bounded_gap_proposes_without_authorizing():
    workbook = form(target("1", 17), target("2", 18), target("3", 19))
    source = report("setup A", reading("1", 3), reading("3", 12),
                    annotations=(annotation(8, "2.10"),))
    result = plan(workbook, source, proposed_bindings=(TargetBinding("2", (manual_ref(source, 1),)),))
    assert "G18" not in dict(result.writes)
    assert result.sources[-1].candidate_targets == ("2",)
    assert result.coverage.grouped_unassigned_sources == 1
    approved = plan(workbook, source, bindings=(TargetBinding("2", (manual_ref(source, 1),)),))
    assert dict(approved.writes)["G18"] == "2.10"
    assert "J18" not in dict(approved.writes)


def test_machine_manual_collision_requires_explicit_selection():
    workbook = form(target("1", 17))
    source = report("setup A", reading("1", 4), annotations=(annotation(2, "4.10", "BUB_1"),))
    assert not plan(workbook, source).writes
    authorized = plan(workbook, source, bindings=(TargetBinding("1", (machine_ref(source, 1),)),))
    assert dict(authorized.writes)["G17"] == "3.0120"
    assert authorized.coverage.grouped_unassigned_sources == 1


def test_existing_results_are_replaced_and_shared_destinations_stay_held():
    workbook = form(target("1", 17, existing_result=0, results_present=True),
                    target("2", 18, existing_result='=""', results_present=True),
                    target("3", 19, existing_result=" ", results_present=True),
                    target("4", 20, existing_tooling="Comparator", tooling_present=True),
                    target("5", 21, shared_results=True),
                    replace(target("6", 22, shared_results=True), results_cell="G21"))
    source = report("setup A", *(reading(str(index), index * 2) for index in range(1, 7)))
    result = plan(workbook, source)
    assert dict(result.writes) == {"G17": "3.0120", "J17": "CMM", "G18": "3.0120", "J18": "CMM",
                                   "G19": "3.0120", "J19": "CMM", "G20": "3.0120"}
    assert result.coverage.existing_targets == 0
    assert all('EXISTING_RESULT_REPLACED' in d.reasons for d in result.decisions[:3])
    assert result.coverage.target_rows == 6
    assert result.coverage.result_cells == 5
    assert "EXISTING_TOOLING_CONFLICT" in result.decisions[3].validation_flags


def test_shared_blank_tooling_requires_agreement_from_every_owner():
    workbook = form(target("1", 17, shared_tooling=True),
                    replace(target("2", 18, shared_tooling=True), tooling_cell="J17"))
    first, second = reading("1", 2), reading("2", 6)
    all_machine = plan(workbook, report("setup A", first, second))
    assert dict(all_machine.writes) == {"G17": "3.0120", "G18": "3.0120", "J17": "CMM"}
    manual = plan(workbook, report("setup A", first, annotations=(annotation(9, "2.10", "BUB_2"),)))
    assert dict(manual.writes) == {"G17": "3.0120", "G18": "2.10"}
    assert "SHARED_TOOLING_UNRESOLVED" in manual.decisions[0].validation_flags
    assert "J17" not in dict(plan(workbook, report("setup A", first)).writes)


def test_invalid_binding_cannot_fall_back_to_automatic_selection():
    workbook = form(target("1", 17))
    first = report("setup A", reading("1", 2))
    second = report("setup B", reading("1", 2, "4.90"), serial="42")
    for selector in (machine_ref(second, 1), machine_ref(first, 2),
                     machine_ref(first, 1, "Error"), machine_ref(first, 1, role="angle")):
        result = plan(workbook, first, second, selected_article="41",
                      bindings=(TargetBinding("1", (selector,)),))
        assert result.blocked and not result.writes


def test_explicit_same_feature_reuse_requires_matching_declared_relationship():
    workbook = form(target("1", 17), target("2", 18))
    source = report("setup A", reading("1", 2))
    selector = machine_ref(source, 1)
    bindings = (TargetBinding("1", (selector,)), TargetBinding("2", (selector,)))
    assert plan(workbook, source, bindings=bindings).blocked
    approved = tuple(replace(binding, reuse_group="same measured face") for binding in bindings)
    result = plan(workbook, source, bindings=approved)
    assert result.coverage.unique_selected_sources == 1
    assert result.coverage.selected_readings == 2


@pytest.mark.parametrize("data", [
    '{"pairing_confirmed":"false"}',
    '{"pairing_confirmed":true,"pairing_confirmed":false}',
    '{"arbitrary":1}',
    '{"reporting_slots":1}',
    '{"control_columns":[{"target_key":"1","column":"Nominal"}]}',
    '{"bindings":[{"target_key":"1","sources":[]}]}',
    '{"report_articles":{}}',
])
def test_options_loader_rejects_corrupted_or_ambiguous_configuration(tmp_path, data):
    path = tmp_path / "rules.json"
    path.write_text(data)
    with pytest.raises(ValueError):
        load_transfer_options(path)


@pytest.mark.parametrize(("source_kind", "target_kind"), [
    ("ZX-angle", "Angle"), ("Angle X", "Angle"), ("Circularity", "Roundness"),
    ("Circular runout", "Run-out"),
])
def test_narrow_machine_designator_aliases_preserve_actual(source_kind, target_kind):
    result = plan(form(target("1", 17, target_kind)), report("setup A", reading("1", 3, "1.0340", source_kind)))
    assert dict(result.writes)["G17"] == "1.0340"


def test_shared_feature_name_does_not_hide_distinct_printed_element_ids():
    workbook = form(target("4A", 17), target("4B", 18))
    source = report("setup A", reading("4", 2, "1.100", element_no="30", element_name="FACE"),
                    reading("4", 9, "1.200", element_no="31", element_name="FACE"))
    result = plan(workbook, source, reporting_slots=True)
    assert [d.rendered_value for d in result.decisions] == ["1.100", "1.200"]


def test_control_column_cannot_bind_a_different_explicit_position_axis():
    workbook = form(target("1", 17, "Position X"))
    source = report("setup A", reading("1", 3, "0.040", "Position Y", axis="Y", error="0.01"))
    result = plan(workbook, source, control_columns=(ControlColumn("1", "Actual"),))
    assert not result.writes


def test_marker_alone_supplies_no_reading_even_if_report_has_other_measurements():
    workbook = form(target("1", 17), target("2", 18))
    source = report("setup A", reading("2", 3),
                    annotations=(annotation(2, "BUB_1", "BUB_1"),))
    result = plan(workbook, source)
    assert result.decisions[0].disposition == "source_absent"
    assert result.sources[-1].disposition == "marker"


def test_proposed_alternative_for_approved_target_never_counts_as_second_write():
    workbook = form(target("1", 17))
    source = report("setup A", reading("1", 4, "3.00"), reading("1", 6, "3.10"))
    approved = TargetBinding("1", (machine_ref(source, 1),))
    proposal = TargetBinding("1", (machine_ref(source, 2),))
    result = plan(workbook, source, bindings=(approved,), proposed_bindings=(proposal,))
    assert dict(result.writes)["G17"] == "3.00"
    assert result.coverage.unique_selected_sources == 1
    assert result.sources[-1].candidate_targets == ("1",)
    with pytest.raises(ValueError):
        options(bindings=(approved,), proposed_bindings=(approved,))


def test_control_plain_printed_maximum_can_identify_oot_independently():
    workbook = form(target("1", 17, "Circularity", "0.03 MAX"))
    source = report("setup A", reading("1", 2, "", "Roundness", error="0.050"))
    result = plan(workbook, source)
    assert result.decisions[0].rendered_value == "0.050"
    assert "OUT_OF_TOLERANCE" in result.decisions[0].validation_flags


def test_unsafe_nonempty_identity_field_stays_blocked_after_pairing_confirmation():
    workbook = form(target("1", 17), identities={},
                    issues=("WORKBOOK_METADATA_UNVERIFIED: drawing at Form 3!A3",))
    assert plan(workbook, report("setup A", reading("1", 1)), pairing_confirmed=True).blocked


def test_bare_target_keeps_explicit_repeated_readings_even_for_possible_remeasurement():
    workbook = form(target("1", 17))
    source = report("setup A", reading("1", 2, "3.01", element_no="30"),
                    reading("1", 8, "3.02", element_no="30"))
    result = plan(workbook, source)
    assert dict(result.writes)["G17"] == "3.01\n3.02"
    assert "POSSIBLE_REMEASUREMENT" in result.decisions[0].validation_flags


def test_numbered_source_flags_program_oot_even_with_unreadable_drawing_requirement():
    workbook = form(target("1", 17, requirement="¡unreadable"))
    source = report("setup A", reading("1", 1, "-3.21", nominal="-3.0"))
    result = plan(workbook, source, scalar_magnitude=True)
    assert dict(result.writes)["G17"] == "3.21"
    assert "PROGRAM_OUT_OF_TOLERANCE" in result.decisions[0].validation_flags
    assert "REQUIREMENT_DECODE_PENDING" in result.decisions[0].validation_flags


def test_mapped_control_preserves_printed_roles_with_unambiguous_scoped_control_field():
    workbook = form(target("2A", 17, "Position"), target("2B", 18, "Position"))
    first = reading("2", 2, "1.106", "Position", axis="Ryz", detail_axis="PH", detail_actual="2", error="0.040")
    second = reading("2", 8, "0.210", "Position", axis="X", detail_axis="Z", detail_actual="3", error="0.010")
    result = plan(workbook, report("setup A", first, second), reporting_slots=True,
                  control_columns=(ControlColumn("2", "control"),))
    assert [d.rendered_value for d in result.decisions] == ["0.040", "0.010"]
    assert all(d.selections[0].resolved_column == "Error" for d in result.decisions)
    ambiguous = plan(workbook, report("setup A", replace(first, deviation="0.015"), second),
                     reporting_slots=True, control_columns=(ControlColumn("2", "control"),))
    assert not ambiguous.writes


def test_scoped_distance_control_is_not_a_final_profile_result():
    workbook = form(target("1", 17, "Profile"))
    source = report("setup A", reading("1", 1, "-0.031", "Distance"))
    assert not plan(workbook, source).writes
    binding = TargetBinding("1", (machine_ref(source, 1, role="control"),))
    result=plan(workbook, source, bindings=(binding,), scalar_magnitude=True)
    assert not result.blocked and not result.writes
    assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons


@pytest.mark.parametrize(("actual", "magnitude"), [("-0.02480", "0.02480"), ("0.01820", "0.01820")])
def test_explicit_profile_offset_is_preserved_as_evidence_only(actual, magnitude):
    workbook = form(target("1", 17, "Profile", "¡ unreadable glyph"))
    source = report("setup A", reading("1", 1, actual, "Distance", nominal="0.0", error="0.002"))
    assert not plan(workbook, source, scalar_magnitude=True).writes
    binding = TargetBinding("1", (machine_ref(source, 1, role="profile_offset", transform="magnitude"),))
    result = plan(workbook, source, bindings=(binding,))
    assert not result.blocked and not result.writes
    assert result.sources[0].actual == actual
    assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons
    assert result.sources[0].mapping_proposals


@pytest.mark.parametrize(("source_kind", "column", "target_kind", "details"), [
    ("Flatness", "Actual", "Profile", {}),
    ("Position X", "Actual", "Profile", {}),
    ("Distance", "Error", "Profile", {}),
    ("Distance", "Actual", "Profile", {"detail_axis": "Y", "detail_actual": "1.20"}),
    ("Distance", "Actual", "Distance", {}),
])
def test_profile_offset_binding_requires_scalar_distance_actual_and_profile_target(
    source_kind, column, target_kind, details,
):
    workbook = form(target("1", 17, target_kind))
    source = report("setup A", reading("1", 1, "-0.02480", source_kind, error="0.002", **details))
    binding = TargetBinding("1", (machine_ref(source, 1, column, role="profile_offset", transform="magnitude"),))
    result = plan(workbook, source, bindings=(binding,))
    assert not result.writes
    if target_kind == "Profile":
        assert not result.blocked
        assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons
    else:
        assert result.blocked


def test_generic_profile_control_binding_still_rejects_magnitude():
    workbook = form(target("1", 17, "Profile"))
    source = report("setup A", reading("1", 1, "-0.02480", "Distance"))
    binding = TargetBinding("1", (machine_ref(source, 1, role="control", transform="magnitude"),))
    result=plan(workbook, source, bindings=(binding,))
    assert not result.blocked and not result.writes
    assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons


@pytest.mark.parametrize(("source_kind", "column", "target_kind", "transform", "details"), [
    ("Distance", "Error", "Profile", "identity", {}),
    ("Distance", "Deviation", "Profile", "identity", {}),
    ("Distance", "Actual", "Profile", "magnitude", {}),
    ("Distance", "Actual", "Profile", "identity", {"detail_axis": "Y", "detail_actual": "1.20"}),
    ("Position X", "Actual", "Profile", "identity", {}),
    ("Distance", "Actual", "Distance", "identity", {}),
])
def test_profile_points_binding_requires_signed_scalar_distance_actual_and_profile_target(
    source_kind, column, target_kind, transform, details,
):
    workbook = form(target("1", 17, target_kind))
    source = report("setup A", reading("1", 1, "-0.02480", source_kind, error="0.002", **details))
    binding = TargetBinding("1", (machine_ref(source, 1, column, role="profile_points", transform=transform),))
    result = plan(workbook, source, bindings=(binding,))
    assert not result.writes
    if target_kind == "Profile":
        assert not result.blocked
        assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons
    else:
        assert result.blocked


@pytest.mark.parametrize("transform", ["supplement", "radius_difference", "180 - source"])
def test_unknown_arithmetic_transform_is_rejected(transform):
    source = report("setup A", reading("1", 1))
    with pytest.raises(ValueError, match="Unsupported transform"):
        machine_ref(source, 1, transform=transform)


def test_manual_selector_still_requires_identity_transform():
    source = report(annotations=(annotation(2, "1.40"),))
    with pytest.raises(ValueError, match="preserve their printed tokens"):
        manual_ref(source, 1, transform="unresolved")


def test_depth_component_can_be_copied_when_diameter_is_unsourced():
    workbook = form(target("1", 17, "Diameter/Depth"))
    result = plan(workbook, report("setup A", reading("1", 1, "3.20", "Depth")))
    assert result.decisions[0].disposition == "partial"
    assert result.decisions[0].selections[0].role == "depth"
    assert dict(result.writes)["G17"] == "3.20"


def test_scalar_form_will_not_default_to_a_multiaxis_actual():
    workbook = form(target("1", 17, "Flatness"))
    source = report("setup A", reading("1", 1, "3.20", "Flatness", axis="Y", detail_axis="Z", detail_actual="2.31"))
    assert not plan(workbook, source).writes


def test_invalid_numbered_source_context_or_duplicate_location_blocks_package():
    workbook = form(target("1", 17))
    source = report("setup A", reading("1", 1))
    assert plan(workbook, replace(source, records=(reading("not-a-dim", 1),))).blocked
    assert plan(workbook, replace(source, records=(*source.records, reading("1", 1, "4.20")))).blocked


def test_scalar_form_uses_actual_when_error_is_also_printed():
    workbook = form(target("1", 17, "Flatness", "0.100 MAX"))
    source = report("setup A", reading("1", 1, "0.250", "Flatness", error="0.000"))
    default = plan(workbook, source)
    assert dict(default.writes)["G17"] == "0.250"
    assert "OUT_OF_TOLERANCE" in default.decisions[0].validation_flags
    override = plan(workbook, source, control_columns=(ControlColumn("1", "Error"),))
    assert not override.writes
    binding = TargetBinding("1", (machine_ref(source, 1, "Error", role="control"),))
    rejected = plan(workbook, source, bindings=(binding,))
    assert rejected.blocked and not rejected.writes


def test_explicit_control_role_cannot_relabel_a_distance_error_as_perpendicularity():
    workbook = form(target("1", 17, "Perpendicularity", "0.100 MAX"))
    source = report("setup A", reading("1", 1, "4.00", "Distance X", error="0.000"))
    binding = TargetBinding("1", (machine_ref(source, 1, "Error", role="control"),))
    result = plan(workbook, source, bindings=(binding,))
    assert result.blocked and not result.writes


def test_scoped_profile_alias_uses_reported_distance_actual_not_its_error():
    workbook = form(target("1", 17, "Profile"))
    source = report("setup A", reading("1", 1, "-0.031", "Distance", error="0.001"))
    binding = TargetBinding("1", (machine_ref(source, 1, "Error", role="control"),))
    result = plan(workbook, source, bindings=(binding,))
    assert not result.blocked and not result.writes
    assert "PROFILE_FINAL_RESULT_NOT_ESTABLISHED" in result.decisions[0].reasons


def test_unsupported_profile_cannot_reach_scalar_form_error_fallback():
    workbook = form(target("1", 17, "Flatness"))
    source = report("setup A", reading("1", 1, "", "Flatness", error="0.020", actual_column="MEAS"))
    result = plan(workbook, source)
    assert not result.writes


def test_manual_numeric_singleton_cannot_use_machine_reuse_exception():
    workbook = form(target("1A", 17, "Radius"), target("1B", 18, "Radius"))
    source = report(annotations=(annotation(2, "R0.720", "BUB_1"),))
    selector = manual_ref(source, 1)
    bindings = tuple(TargetBinding(key, (selector,), reuse_group="shared face") for key in ("1A", "1B"))
    result = plan(workbook, source, bindings=bindings)
    assert result.blocked and not result.writes


def test_conflicting_printed_suffix_cannot_be_overridden_by_ordinal_slots():
    workbook = form(target("1A", 17), target("1B", 18))
    source = report("setup A", reading("1", 1, "3.18", element_name="1C"))
    result = plan(workbook, source, reporting_slots=True)
    assert not result.writes
    assert result.coverage.grouped_unassigned_sources == 1


@pytest.mark.parametrize(("quantity", "actuals"), [
    (4, ("5.0060",)),
    (4, ("5.0060", "5.0080")),
    (2, ("5.0060", "5.0080", "5.0010")),
])
def test_bare_list_quantity_mismatch_retains_sourced_readings_and_hold(quantity, actuals):
    workbook = form(target("1", 17, "Diameter", f"Ø5.000 ±0.010 ({quantity} OFF)"))
    source = report("setup A", *(
        reading("1", index * 2, value, "Diameter", nominal="5.000", upper="0.010", lower="-0.010")
        for index, value in enumerate(actuals, start=1)
    ))
    result = plan(workbook, source)
    decision = result.decisions[0]
    assert decision.rendered_value == "\n".join(actuals)
    assert decision.disposition == "partial"
    assert "PARTIAL_GROUP" in decision.reasons
    assert "TOLERANCE_NOT_VERIFIED" not in decision.validation_flags


def test_diameter_tolerance_in_degrees_remains_pending():
    workbook = form(target("1", 17, "Diameter", "Ø5.000 ±0.010°"))
    source = report("setup A", reading("1", 1, "5.0060", "Diameter", nominal="5.000",
                                       upper="0.010", lower="-0.010"))
    result = plan(workbook, source)
    assert dict(result.writes)["G17"] == "5.0060"
    assert {"TOLERANCE_NOT_VERIFIED", "REQUIREMENT_DECODE_PENDING"} <= set(result.decisions[0].validation_flags)


def test_list_validation_flags_preserve_per_reading_limits_evidence():
    workbook = form(target("1", 17, "Diameter", "Ø5.000 ±0.010"))
    source = report("setup A", *(
        reading("1", index * 2, value, "Diameter", nominal="5.000", upper="0.010", lower="-0.010")
        for index, value in enumerate(("5.2100", "5.0060"), start=1)
    ))
    decision = plan(workbook, source).decisions[0]
    failures = {"OUT_OF_TOLERANCE", "PROGRAM_OUT_OF_TOLERANCE"}
    assert failures <= set(decision.validation_flags)
    assert failures <= set(decision.selections[0].validation_flags)
    assert decision.selections[1].validation_flags == ()


def _baseline_pdf(path, page_header):
    from reportlab.pdfgen.canvas import Canvas
    from test_parser import DETAILS, HEADER, SUBHEADER, VALUES, _draw_row

    canvas = Canvas(str(path), pagesize=(595, 842), invariant=True)
    canvas.setFont("Helvetica", 9)
    for y, line in ((810, "GEOPAK"), (796, "Measurement Report"),
                    (780, "Drawing No.: SYNTHETIC-DRAWING  Issue No.: C  Serial No.: 41"),
                    (766, page_header)):
        canvas.drawString(30, y, line)
    for y, row in ((740, HEADER), (728, SUBHEADER), (688, VALUES), (676, DETAILS)):
        _draw_row(canvas, row, y)
    canvas.save()
    return path


def test_baseline_geopak_genuine_units_omission_needs_package_mm_decision(tmp_path):
    from am_cmm.parser import parse_cmm
    from am_cmm.quality import QualityDecision, document_checks

    workbook = form(target("12", 17, "Diameter"))
    source = parse_cmm(_baseline_pdf(tmp_path / "absent.pdf", "Page 1 of 1"))
    assert plan(workbook, source).blocked
    confirmed = plan(workbook, source, dimensional_units="mm")
    assert dict(confirmed.writes)["G17"] == "10.0042"
    assert any("missing explicit report units" in warning for warning in confirmed.warnings)
    strict_decision = QualityDecision(workbook.sha256, source.sha256, "documented mm", dimensional_units="mm")
    strict_issues, _, _ = document_checks(workbook, source, strict_decision)
    assert any("missing explicit report units" in issue for issue in strict_issues)


@pytest.mark.parametrize("header", ["Units: 123  Page 1 of 1", "Units: in  Page 1 of 1", "Page 1 of 2"])
def test_package_mm_decision_preserves_other_baseline_pdf_failures(tmp_path, header):
    from am_cmm.parser import parse_cmm

    workbook = form(target("12", 17, "Diameter"))
    source = parse_cmm(_baseline_pdf(tmp_path / "unsupported.pdf", header))
    result = plan(workbook, source, dimensional_units="mm")
    assert result.blocked and not result.writes


def test_contextual_plane_alias_preserves_flatness_actual_precedence():
    workbook = form(target("1", 17, "Plane", "0.100 MAX"))
    source = report("setup A", reading("1", 1, "0.250", "Flatness", error="0.000"))
    direct = TargetBinding("1", (machine_ref(source, 1, "Actual", role="control"),))
    override = TargetBinding("1", (machine_ref(source, 1, "Error", role="control"),))
    assert dict(plan(workbook, source, bindings=(direct,)).writes)["G17"] == "0.250"
    assert plan(workbook, source, bindings=(override,)).blocked


def test_angle_cleanup_does_not_join_digits_across_a_degree_mark():
    workbook = form(target("1", 17, "Angle", "31°0 ±0.02"))
    source = report("setup A", reading("1", 1, "31.00", "Angle", nominal="31"))
    result = plan(workbook, source)
    assert dict(result.writes)["G17"] == "31.00"
    assert "TOLERANCE_NOT_VERIFIED" in result.decisions[0].validation_flags
