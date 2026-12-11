"""Inventory balloon text and recognize its supported printed result tokens."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from .models import ReportAnnotation


_BALLOON = re.compile(r"#BUB_([0-9]+)")
_NUMBER = r"\+?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_UNITS = {
    "distance": "",
    "diameter": "",
    "radius": "",
    "radii": "",
    "angle": "°",
    "surface": "Ra",
    "surface finish": "Ra",
    "surface roughness": "Ra",
}


@dataclass(frozen=True)
class AnnotationInventory:
    labels: Counter[str]
    payloads: dict[int, ReportAnnotation]
    by_characteristic: dict[str, list[int]]


def inventory_annotations(annotations: tuple[ReportAnnotation, ...]) -> AnnotationInventory:
    labels, payloads, by_characteristic = Counter(), {}, defaultdict(list)
    for index, annotation in enumerate(annotations, 1):
        label = _BALLOON.fullmatch(annotation.balloon_label)
        if annotation.text == annotation.balloon_label:
            if label:
                labels[annotation.balloon_label] += 1
            continue
        payloads[index] = annotation
        if label:
            by_characteristic[label[1]].append(index)
    return AnnotationInventory(labels, payloads, dict(by_characteristic))


def supports_printed_value(type_label: str, text: str) -> bool:
    units = _UNITS.get(" ".join(type_label.casefold().split()))
    return units is not None and re.fullmatch(_NUMBER + units, text) is not None
