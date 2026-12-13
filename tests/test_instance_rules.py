"""Repeated-instance rules resolve ownership independent of measurement values."""

from dataclasses import asdict, replace
import json

import pytest

from am_cmm.instances import InstanceBinding, InstanceMapping, MappingEvidence, resolve_instance_mappings
from am_cmm.models import Measurement, ParsedReport, ReportAnnotation
from am_cmm.quality import load_quality_decision
from am_cmm.workbook import Form3, Target


def decision_payload():
    return {
        "workbook_sha256": "a" * 64,
        "report_sha256": "b" * 64,
        "reference": "SYN-QUALITY-INSTANCES",
        "instance_mappings": [{
            "parent": "07",
            "source_kind": "machine",
            "policy": "explicit",
            "suffix_semantics": "physical-locations",
            "targets": ["07A", "07B"],
            "reference": "SYN-DRAWING-LOCATIONS",
            "bindings": [
                {"target": "07A", "element_no": "02", "element_name": "Right hole", "characteristic": "Diameter"},
                {"target": "07B", "element_no": "01", "element_name": "Left hole", "characteristic": "Diameter"},
            ],
        }],
    }


def load_payload(tmp_path, payload):
    path = tmp_path / "decision.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return load_quality_decision(path)


def test_mapping_only_quality_record_round_trips_with_typed_immutable_rules(tmp_path):
    decision = load_payload(tmp_path, decision_payload())
    assert decision.instance_mappings == (
        InstanceMapping("07", "machine", "explicit", "physical-locations", ("07A", "07B"),
                        "SYN-DRAWING-LOCATIONS", (
                            InstanceBinding("07A", "02", "Right hole", "Diameter"),
                            InstanceBinding("07B", "01", "Left hole", "Diameter"),
                        )),
    )
    assert load_payload(tmp_path, asdict(decision)) == decision


@pytest.mark.parametrize("field, value", [
    ("instance_mappings", None),
    ("instance_mappings", {"07": {}}),
    ("rule.parent", 7),
    ("rule.source_kind", "annotation"),
    ("rule.suffix_semantics", "result-slots"),
    ("rule.policy", "report-order"),
    ("rule.reference", " "),
    ("rule.targets", "07A"),
    ("rule.targets", ["7A", "07B"]),
    ("rule.targets", ["07AA", "07B"]),
    ("rule.actual", "4.001"),
    ("binding.actual", "4.001"),
    ("binding.characteristic", ""),
    ("binding.pdf_page", True),
    ("binding.visual_line", 0),
    ("binding.pdf_page", 1),
    ("rule.bindings", None),
    ("rule.bindings", [{"target": "07A", "pdf_page": 1, "visual_line": 6}]),
])
def test_malformed_rule_fields_are_rejected_before_use(tmp_path, field, value):
    payload = decision_payload()
    rule = payload["instance_mappings"][0]
    if field.startswith("rule."):
        rule[field[5:]] = value
    elif field.startswith("binding."):
        rule["bindings"][0][field[8:]] = value
    else:
        payload[field] = value
    with pytest.raises(ValueError):
        load_payload(tmp_path, payload)


@pytest.mark.parametrize("key", ["workbook_sha256", "parent", "element_no"])
def test_duplicate_json_keys_are_rejected_at_every_level(tmp_path, key):
    prefix = f'"{key}": '
    raw = json.dumps(decision_payload()).replace(prefix, f'{prefix}null, {prefix}', 1)
    path = tmp_path / "duplicate.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate.*" + key):
        load_quality_decision(path)


def test_duplicate_parent_is_invalid_across_source_kinds(tmp_path):
    payload = decision_payload()
    payload["instance_mappings"].append({
        "parent": "07", "source_kind": "balloon-text", "policy": "report-order",
        "suffix_semantics": "result-slots", "targets": ["07A", "07B"], "reference": "SYN-ORDER",
    })
    with pytest.raises(ValueError, match="Duplicate.*parent"):
        load_payload(tmp_path, payload)


def test_mapping_approval_does_not_authorize_unapproved_reporting_flags(tmp_path):
    with pytest.raises(ValueError, match="test-only"):
        load_payload(tmp_path, {**decision_payload(), "distance_reporting": "magnitude"})


def test_report_order_rule_cannot_include_explicit_bindings(tmp_path):
    payload = decision_payload()
    payload["instance_mappings"][0].update(policy="report-order", suffix_semantics="result-slots")
    with pytest.raises(ValueError, match="report-order"):
        load_payload(tmp_path, payload)


def form(*keys):
    return Form3("Synthetic form", "xl/worksheets/sheet1.xml", tuple(
        Target(key, "Diameter", "Ø4.000 ±0.010", f"G{row}", f"J{row}", None, False, "", False)
        for row, key in enumerate(keys, 17)
    ), {}, "mm", (), (), "a" * 64)


def machine_pair():
    return ParsedReport("synthetic.pdf", "b" * 64, records=(
        Measurement("07", "200", "01", "Diameter", "4.000", "+0.010", "-0.010", "4.001", "0",
                    1, (4, 5), "left", "Left hole"),
        Measurement("07", "100", "02", "Diameter", "4.000", "+0.010", "-0.010", "4.001", "0",
                    2, (2, 3), "right", "Right hole"),
    ))


def text_pair():
    return ParsedReport("synthetic.pdf", "b" * 64, annotations=(
        ReportAnnotation(2, (2,), "4.001", "#BUB_07", "Synthetic reading"),
        ReportAnnotation(1, (3,), "#BUB_07", "#BUB_07", "Synthetic label"),
        ReportAnnotation(1, (6,), "4.001", "#BUB_07", "Synthetic reading"),
    ))


def report_order(source_kind):
    return InstanceMapping("07", source_kind, "report-order", "result-slots", ("07A", "07B"), "SYN-ORDER")


def test_explicit_machine_selects_exact_identity_despite_report_order_and_equal_values(tmp_path):
    rules = load_payload(tmp_path, decision_payload()).instance_mappings
    report = machine_pair()
    for changed in (report, replace(report, records=(replace(report.records[0], actual="4.009"), report.records[1]))):
        result = resolve_instance_mappings(form("07A", "07B"), changed, rules)
        assert result.machine == {"07A": 1, "07B": 0}
        assert result.annotations == result.errors == {}
        assert result.parents == ("07",)
        assert result.evidence == {
            "07A": MappingEvidence("07", "explicit", "SYN-DRAWING-LOCATIONS", "machine"),
            "07B": MappingEvidence("07", "explicit", "SYN-DRAWING-LOCATIONS", "machine"),
        }


@pytest.mark.parametrize("same_page", [True, False])
def test_machine_order_uses_pdf_coordinates_and_preserves_original_record_index(same_page):
    report = machine_pair()
    first, second = report.records
    if same_page:
        second = replace(second, page=1, visual_lines=(8, 9))
    report = replace(report, records=(second, first))
    result = resolve_instance_mappings(form("07B", "07A"), report, (report_order("machine"),))
    assert result.machine == {"07A": 1, "07B": 0}
    assert result.errors == {}


def test_explicit_text_cannot_select_an_annotation_in_another_parent():
    rule = InstanceMapping("07", "balloon-text", "explicit", "physical-locations", ("07A", "07B"),
                           "SYN-TEXT-REFERENCE", (InstanceBinding("07A", pdf_page=2, visual_line=10),
                                                  InstanceBinding("07B", pdf_page=1, visual_line=6)))
    report = text_pair()
    foreign = ReportAnnotation(2, (10,), "4.001", "#BUB_7", "Different parent")
    report = replace(report, annotations=report.annotations + (foreign,))
    result = resolve_instance_mappings(form("07A", "07B"), report, (rule,))
    assert result.annotations == result.evidence == {}
    assert set(result.errors) == {"07"}


def test_text_order_preserves_original_indices_across_label_and_shuffled_payloads():
    result = resolve_instance_mappings(form("07A", "07B"), text_pair(), (report_order("balloon-text"),))
    assert result.annotations == {"07A": 3, "07B": 1}
    assert result.machine == result.errors == {}


def test_explicit_text_uses_exact_report_position_within_parent():
    rule = InstanceMapping("07", "balloon-text", "explicit", "physical-locations", ("07A", "07B"),
                           "SYN-TEXT-REFERENCE", (InstanceBinding("07A", pdf_page=2, visual_line=2),
                                                  InstanceBinding("07B", pdf_page=1, visual_line=6)))
    report = text_pair()
    distractor = ReportAnnotation(2, (2,), "4.009", "#BUB_7", "Different parent")
    report = replace(report, annotations=(distractor,) + report.annotations)
    result = resolve_instance_mappings(form("07A", "07B"), report, (rule,))
    assert result.annotations == {"07A": 2, "07B": 4}
    assert result.errors == {}


@pytest.mark.parametrize("keys", [
    ("07A",), ("07A", "07B", "07C"), ("07A", "07B", "07A"), ("07", "07A", "07B"), ("7A", "7B"),
])
def test_mapping_with_incomplete_duplicate_or_competing_targets_holds_group(keys):
    result = resolve_instance_mappings(form(*keys), machine_pair(), (report_order("machine"),))
    assert result.machine == result.annotations == result.evidence == {}
    assert set(result.errors) == {"07"}


@pytest.mark.parametrize("targets", [("07B", "07A"), ("07A", "07C")])
def test_report_order_requires_contiguous_targets_in_canonical_order(targets):
    result = resolve_instance_mappings(form(*targets), machine_pair(), (replace(report_order("machine"), targets=targets),))
    assert result.machine == {}
    assert set(result.errors) == {"07"}


@pytest.mark.parametrize("change", [
    {"dim_no": "7"},
    {"element_no": "01", "characteristic": " DIAMETER "},
    {"page": 1, "visual_lines": (5, 6)},
    {"page": 1, "visual_lines": (4, 5)},
    {"element_name": "07a"},
])
def test_conflicting_machine_evidence_holds_all_assignments(change):
    report = machine_pair()
    report = replace(report, records=(report.records[0], replace(report.records[1], **change)))
    result = resolve_instance_mappings(form("07A", "07B"), report, (report_order("machine"),))
    assert result.machine == result.evidence == {}
    assert set(result.errors) == {"07"}


def test_existing_complete_other_parent_name_does_not_override_dim():
    report = machine_pair()
    report = replace(report, records=(replace(report.records[0], element_name="7B"),
                                      replace(report.records[1], element_name="07b")))
    result = resolve_instance_mappings(form("07A", "07B", "7B"), report, (report_order("machine"),))
    assert result.machine == {"07A": 0, "07B": 1}
    assert result.errors == {}


@pytest.mark.parametrize("bindings_change", ["partial", "duplicate-target", "duplicate-source", "stale-name", "stale-element", "stale-characteristic"])
def test_explicit_binding_must_cover_every_source_and_target_exactly_once(tmp_path, bindings_change):
    rule, = load_payload(tmp_path, decision_payload()).instance_mappings
    first, second = rule.bindings
    bindings = {
        "partial": (first,),
        "duplicate-target": (first, replace(second, target="07A")),
        "duplicate-source": (first, replace(first, target="07B")),
        "stale-name": (first, replace(second, element_name="Left")),
        "stale-element": (first, replace(second, element_no="1")),
        "stale-characteristic": (first, replace(second, characteristic="diameter")),
    }[bindings_change]
    result = resolve_instance_mappings(form("07A", "07B"), machine_pair(), (replace(rule, bindings=bindings),))
    assert result.machine == result.evidence == {}
    assert set(result.errors) == {"07"}


@pytest.mark.parametrize("change", ["duplicate-label", "no-label", "extra-payload", "machine"])
def test_ambiguous_text_population_holds_the_whole_group(change):
    report = text_pair()
    first, label, second = report.annotations
    report = {
        "duplicate-label": replace(report, annotations=(first, label, second, replace(label, page=2))),
        "no-label": replace(report, annotations=(first, second)),
        "extra-payload": replace(report, annotations=(first, label, second, replace(second, visual_lines=(8,)))),
        "machine": replace(report, records=machine_pair().records),
    }[change]
    result = resolve_instance_mappings(form("07A", "07B"), report, (report_order("balloon-text"),))
    assert result.machine == result.annotations == result.evidence == {}
    assert set(result.errors) == {"07"}


def test_absent_group_error_does_not_hold_unrelated_mapping():
    absent = InstanceMapping("8", "machine", "report-order", "result-slots", ("8A", "8B"), "SYN-UNAVAILABLE")
    result = resolve_instance_mappings(form("07A", "07B"), machine_pair(), (absent, report_order("machine")))
    assert result.machine == {"07A": 0, "07B": 1}
    assert result.parents == ("8", "07")
    assert set(result.errors) == {"8"}
