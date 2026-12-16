"""Associate one reported PASS with a complete verified Form 3 group."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
import re
from string import ascii_uppercase
from typing import TYPE_CHECKING

from .annotations import inventory_annotations
from .models import ParsedReport, ReportAnnotation

if TYPE_CHECKING:
    from .workbook import Form3


_PARENT = re.compile(r"[0-9]+")
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


@dataclass(frozen=True)
class GroupPass:
    parent: str
    annotation_index: int
    targets: tuple[str, ...]


@dataclass(frozen=True)
class GroupPassResolution:
    groups: dict[str, GroupPass]
    errors: dict[str, str]


def _valid_cell(address: str) -> bool:
    match = _CELL.fullmatch(address) if isinstance(address, str) else None
    if match is None or int(match[2]) > 1_048_576:
        return False
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - ord("A") + 1
    return column <= 16_384


def group_target_keys(form: "Form3", parent: str) -> tuple[str, ...]:
    """Return the whole structural scope, including targets with prior Results.

    Global document authorization belongs to the service. Optional inspection
    fields likewise do not establish or invalidate the Results group scope.
    """
    if not isinstance(parent, str) or not _PARENT.fullmatch(parent):
        return ()
    targets = []
    for target in form.targets:
        match = _PARENT.match(target.char_no) if isinstance(target.char_no, str) else None
        if match and match[0] == parent:
            targets.append(target)
    keys = tuple(sorted(target.char_no for target in targets))
    if not keys or len(set(keys)) != len(keys):
        return ()
    if keys != (parent,) and keys != tuple(parent + letter for letter in ascii_uppercase[:len(keys)]):
        return ()
    if any(target.issue or not isinstance(target.type_label, str)
           or not target.type_label.strip() or target.type_label.strip().casefold() == "note"
           for target in targets):
        return ()

    results = Counter(target.results_cell for target in form.targets)
    tooling = Counter(target.tooling_cell for target in form.targets)
    for target in targets:
        if (not _valid_cell(target.results_cell) or not _valid_cell(target.tooling_cell)
                or results[target.results_cell] != 1 or tooling[target.tooling_cell] != 1
                or target.results_cell in tooling or target.tooling_cell in results):
            return ()
    return keys


def _valid_position(annotation: ReportAnnotation) -> bool:
    return (type(annotation.page) is int and annotation.page > 0
            and bool(annotation.visual_lines)
            and all(type(line) is int and line > 0 for line in annotation.visual_lines)
            and all(first < second for first, second in pairwise(annotation.visual_lines)))


def resolve_group_passes(
    form: "Form3", report: ParsedReport, blocked_parents: Iterable[str] = (),
) -> GroupPassResolution:
    """Resolve reported verdict ownership without choosing by measurement values.

    Errors describe refused literal-PASS candidates only. Numeric readings and
    other annotation text remain the responsibility of their existing policies.
    Annotation indices are one-based positions in the unchanged raw inventory.
    """
    result = GroupPassResolution({}, {})
    inventory = inventory_annotations(report.annotations)
    blocked = set(blocked_parents)
    machine_parents = {record.dim_no for record in report.records}
    for parent, indices in inventory.by_characteristic.items():
        if not any(inventory.payloads[index].text == "PASS" for index in indices):
            continue
        label = f"#BUB_{parent}"
        if parent in blocked:
            result.errors[parent] = "explicit instance mapping remains unresolved"
        elif inventory.labels[label] != 1:
            result.errors[parent] = "require exactly one occurrence of the exact balloon label"
        elif len(indices) != 1:
            result.errors[parent] = "require exactly one literal PASS payload and no other payloads"
        elif parent in machine_parents:
            result.errors[parent] = "machine readings compete under the same parent"
        else:
            index, = indices
            payload = inventory.payloads[index]
            raw_label = next(annotation for annotation in report.annotations
                             if annotation.text == annotation.balloon_label == label)
            if (not _valid_position(raw_label) or not _valid_position(payload)
                    or raw_label.page != payload.page
                    or raw_label.visual_lines[-1] >= payload.visual_lines[0]):
                result.errors[parent] = "label and PASS require valid same-page positions with label before PASS"
            elif not (targets := group_target_keys(form, parent)):
                result.errors[parent] = (
                    "Form 3 group requires unique bare or contiguous lettered measurement targets "
                    "and exclusive Results/Tooling destinations"
                )
            else:
                group = GroupPass(parent, index, targets)
                result.groups.update(dict.fromkeys(targets, group))
    return result
