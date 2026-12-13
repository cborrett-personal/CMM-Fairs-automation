"""Validate opt-in rules and resolve repeated-instance source ownership."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise
import re
from string import ascii_uppercase
from typing import TYPE_CHECKING

from .annotations import inventory_annotations
from .models import Measurement, ParsedReport, ReportAnnotation

if TYPE_CHECKING:
    from .workbook import Form3


_PARENT = re.compile(r"[0-9]+")
_TARGET = re.compile(r"([0-9]+)[A-Z]")
_NAMED_TARGET = re.compile(r"([0-9]+)[a-z]")
_SEMANTICS = {"explicit": "physical-locations", "report-order": "result-slots"}


@dataclass(frozen=True)
class InstanceBinding:
    target: str
    element_no: str = ""
    element_name: str = ""
    characteristic: str = ""
    pdf_page: int | None = None
    visual_line: int | None = None

    def __post_init__(self):
        if not isinstance(self.target, str) or not _TARGET.fullmatch(self.target):
            raise ValueError("An instance binding requires a complete lettered target key")
        machine_fields = (self.element_no, self.element_name, self.characteristic)
        position_fields = (self.pdf_page, self.visual_line)
        if any(not isinstance(value, str) for value in machine_fields):
            raise ValueError("Machine selector fields must be exact printed strings")
        if position_fields == (None, None) and all(value.strip() for value in machine_fields):
            return
        if not any(machine_fields) and all(type(value) is int and value > 0 for value in position_fields):
            return
        raise ValueError("An instance binding requires either all three printed machine fields or a positive PDF page and visual line")


@dataclass(frozen=True)
class InstanceMapping:
    parent: str
    source_kind: str
    policy: str
    suffix_semantics: str
    targets: tuple[str, ...]
    reference: str
    bindings: tuple[InstanceBinding, ...] = ()

    def __post_init__(self):
        if not isinstance(self.parent, str) or not _PARENT.fullmatch(self.parent):
            raise ValueError("An instance mapping requires an exact numeric parent string")
        if not isinstance(self.source_kind, str) or self.source_kind not in ("machine", "balloon-text"):
            raise ValueError("Instance mapping source_kind must be machine or balloon-text")
        if not isinstance(self.policy, str) or self.policy not in _SEMANTICS:
            raise ValueError("Instance mapping policy must be explicit or report-order")
        if not isinstance(self.suffix_semantics, str) or self.suffix_semantics != _SEMANTICS[self.policy]:
            raise ValueError(f"Instance mapping policy {self.policy} requires {_SEMANTICS[self.policy]} suffix semantics")
        if not isinstance(self.reference, str) or not self.reference.strip():
            raise ValueError("An instance mapping requires a documented reference")
        if (not isinstance(self.targets, tuple) or not self.targets
                or any(not isinstance(target, str) or not _TARGET.fullmatch(target) or target[:-1] != self.parent
                       for target in self.targets)):
            raise ValueError("Instance mapping targets must be lettered keys under the exact declared parent")
        if not isinstance(self.bindings, tuple) or any(not isinstance(binding, InstanceBinding) for binding in self.bindings):
            raise ValueError("Instance mapping bindings must be a tuple of instance selectors")
        if self.policy == "report-order" and self.bindings:
            raise ValueError("The report-order policy cannot include explicit bindings")
        if any((binding.pdf_page is None) != (self.source_kind == "machine") for binding in self.bindings):
            raise ValueError("Instance binding selector fields must match the declared source kind")


def validate_instance_mappings(rules: tuple[InstanceMapping, ...]) -> None:
    if not isinstance(rules, tuple) or any(not isinstance(rule, InstanceMapping) for rule in rules):
        raise ValueError("Instance mappings must be a tuple of mapping rules")
    if len({rule.parent for rule in rules}) != len(rules):
        raise ValueError("Duplicate instance mapping parent rules")


def load_instance_mappings(data: object) -> tuple[InstanceMapping, ...]:
    if not isinstance(data, list):
        raise ValueError("Instance mappings must be a JSON array")
    rules = []
    for rule in data:
        if not isinstance(rule, dict) or not isinstance(rule.get("targets"), list):
            raise ValueError("An instance mapping must be a JSON object with a targets array")
        bindings = rule.get("bindings", [])
        if not isinstance(bindings, list) or any(not isinstance(binding, dict) for binding in bindings):
            raise ValueError("Instance bindings must be a JSON array of selector objects")
        try:
            rules.append(InstanceMapping(**{
                **rule, "targets": tuple(rule["targets"]),
                "bindings": tuple(InstanceBinding(**binding) for binding in bindings),
            }))
        except TypeError as error:
            raise ValueError("Missing or unrecognized instance mapping or binding fields") from error
    result = tuple(rules)
    validate_instance_mappings(result)
    return result


@dataclass(frozen=True)
class MappingEvidence:
    parent: str
    policy: str
    reference: str
    source_kind: str


@dataclass(frozen=True)
class MappingResolution:
    machine: dict[str, int]
    annotations: dict[str, int]
    evidence: dict[str, MappingEvidence]
    errors: dict[str, str]
    parents: tuple[str, ...]


class _GroupError(ValueError):
    """The rule is valid but cannot establish ownership for its actual group."""


def _report_order(rule: InstanceMapping, sources: Mapping[int, Measurement | ReportAnnotation]) -> dict[str, int]:
    if rule.targets != tuple(rule.parent + letter for letter in ascii_uppercase[:len(rule.targets)]):
        raise _GroupError("report-order requires contiguous suffixes from A in canonical order")
    positions = []
    for index, source in sources.items():
        lines = source.visual_lines
        if not lines or source.page < 1 or lines[0] < 1 or lines[-1] < lines[0]:
            raise _GroupError("source has no valid printed PDF page and visual line range")
        positions.append((source.page, lines[0], lines[-1], index))
    positions.sort(key=lambda position: position[:3])
    for first, second in pairwise(positions):
        if first[0] == second[0] and first[2] >= second[1]:
            raise _GroupError("source visual ranges overlap or occupy the same position")
    return dict(zip(rule.targets, (position[3] for position in positions), strict=True))


def _selector_matches(binding: InstanceBinding, source: Measurement | ReportAnnotation) -> bool:
    if isinstance(source, Measurement):
        return (binding.element_no, binding.element_name, binding.characteristic) == (
            source.element_no, source.element_name, source.characteristic,
        )
    return binding.pdf_page == source.page and binding.visual_line in source.visual_lines


def _explicit(rule: InstanceMapping, sources: Mapping[int, Measurement | ReportAnnotation]) -> dict[str, int]:
    if Counter(binding.target for binding in rule.bindings) != Counter(rule.targets):
        raise _GroupError("explicit bindings must identify every target exactly once")
    assigned = {}
    consumed = set()
    for binding in rule.bindings:
        matches = [index for index, source in sources.items() if _selector_matches(binding, source)]
        if len(matches) != 1:
            raise _GroupError(f"explicit selector for {binding.target} does not match exactly one source under this parent")
        index, = matches
        if index in consumed:
            raise _GroupError("explicit bindings select the same source more than once")
        assigned[binding.target] = index
        consumed.add(index)
    return assigned


def _resolve_group(
    rule: InstanceMapping,
    targets: Counter[str],
    has_unsuffixed_target: bool,
    machine: dict[int, Measurement],
    text: dict[int, ReportAnnotation],
    labels: int,
) -> dict[str, int]:
    if has_unsuffixed_target:
        raise _GroupError("the Form 3 contains a competing unsuffixed parent destination")
    if len(set(rule.targets)) != len(rule.targets) or Counter(rule.targets) != targets:
        raise _GroupError("declared target keys must cover the complete Form 3 suffix group exactly once")
    if machine and text:
        raise _GroupError("machine readings and balloon text compete under the same parent")
    sources = machine if rule.source_kind == "machine" else text
    if len(sources) != len(rule.targets):
        raise _GroupError(f"expected {len(rule.targets)} {rule.source_kind} sources under this parent, found {len(sources)}")
    if rule.source_kind == "balloon-text" and labels != 1:
        raise _GroupError("balloon-text mapping requires exactly one occurrence of the parent label")
    features = [(rec.element_no, " ".join(rec.characteristic.casefold().split()))
                for rec in machine.values() if rec.element_no]
    if len(features) != len(set(features)):
        raise _GroupError("repeated element number and characteristic require independent instance identities")

    assigned = _explicit(rule, sources) if rule.policy == "explicit" else _report_order(rule, sources)
    if machine:
        for target, index in assigned.items():
            element_name = machine[index].element_name
            name = element_name.casefold()
            named = _NAMED_TARGET.fullmatch(name)
            if named and named[1] == rule.parent and name != target.casefold():
                raise _GroupError(f"assignment for {target} contradicts the existing element-name identity {element_name!r}")
    return assigned


def resolve_instance_mappings(form: "Form3", report: ParsedReport, rules: tuple[InstanceMapping, ...]) -> MappingResolution:
    """Resolve each complete group without evaluating values or mutating the inputs."""
    validate_instance_mappings(rules)
    result = MappingResolution({}, {}, {}, {}, tuple(rule.parent for rule in rules))
    if not rules:
        return result

    targets_by_parent = defaultdict(Counter)
    unsuffixed_targets = set()
    for target in form.targets:
        suffix = _TARGET.fullmatch(target.char_no)
        if suffix:
            targets_by_parent[suffix[1]][target.char_no] += 1
        else:
            unsuffixed_targets.add(target.char_no)
    records_by_parent = defaultdict(dict)
    for index, record in enumerate(report.records):
        records_by_parent[record.dim_no][index] = record
    annotations = inventory_annotations(report.annotations)

    for rule in rules:
        parent = rule.parent
        text = {index: annotations.payloads[index] for index in annotations.by_characteristic.get(parent, ())}
        try:
            assigned = _resolve_group(rule, targets_by_parent[parent], parent in unsuffixed_targets,
                                      records_by_parent[parent], text, annotations.labels[f"#BUB_{parent}"])
        except _GroupError as error:
            result.errors[parent] = str(error)
            continue
        destination = result.machine if rule.source_kind == "machine" else result.annotations
        destination.update(assigned)
        evidence = MappingEvidence(parent, rule.policy, rule.reference, rule.source_kind)
        result.evidence.update(dict.fromkeys(assigned, evidence))
    return result
