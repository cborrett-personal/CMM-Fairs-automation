"""Read the supported English two-line GEOPAK measurement report."""

import re
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError
from pdfplumber.page import Page
from pdfplumber.utils.exceptions import PdfminerException

from .models import Measurement, ParsedReport


_HEADING = ("Dim", "Line", "Element name", "Nominal", "Upper tol.", "Actual", "Deviation")
_DETAIL_HEADING = ("No.", "El.no.", "Characteristic", "", "Lower tol.", "", "Error")
_ALIGNMENT = 4.0  # Point allowance for left-aligned text in the supported table.
_LINE_TOLERANCE = 2.0
_INTEGER = re.compile(r"[0-9]+")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
_UNITS = re.compile(r"[A-Za-zµμ]+")
_PRIMARY_IDS = ("drawing", "part")
_FIELD_NAMES = {
    "Drawing No.": "drawing",
    "Drawing Number": "drawing",
    "Part Number": "part",
    "Issue No.": "revision",
    "Revision": "revision",
    "Serial No.": "serial",
    "Serial Number": "serial",
    "Units": "units",
}
_FIELD_LABELS = "|".join(re.escape(label) for label in _FIELD_NAMES)
_METADATA = re.compile(rf"(?<!\S)(?:(?P<label>{_FIELD_LABELS}):|Page ([0-9]+) of ([0-9]+)(?!\S))")


@dataclass(frozen=True)
class _Word:
    text: str
    left: float
    right: float
    top: float
    bottom: float


@dataclass(frozen=True)
class _VisualLine:
    number: int
    words: tuple[_Word, ...]
    top: float

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def bottom(self) -> float:
        return max(word.bottom for word in self.words)


def _visual_lines(page: Page) -> list[_VisualLine]:
    words = page.extract_words(x_tolerance=1, y_tolerance=_LINE_TOLERANCE)
    groups: list[list[_Word]] = []
    for word in sorted(words, key=lambda item: (item["top"], item["x0"])):
        if not word["upright"] or word["direction"] != "ltr":
            raise ValueError("unsupported text orientation")
        item = _Word(word["text"], word["x0"], word["x1"], word["top"], word["bottom"])
        if not groups or item.top - groups[-1][0].top > _LINE_TOLERANCE:
            groups.append([])
        groups[-1].append(item)
    return [
        _VisualLine(number, tuple(sorted(words, key=lambda word: word.left)), words[0].top)
        for number, words in enumerate(groups, start=1)
    ]


def _column_fields(line: _VisualLine, anchors: tuple[float, ...]) -> tuple[str, ...] | None:
    starts = [anchor - _ALIGNMENT for anchor in anchors]
    columns: list[list[_Word]] = [[] for _ in anchors]
    for word in line.words:
        column = bisect_right(starts, word.left) - 1
        if column < 0 or (column + 1 < len(starts) and word.right > starts[column + 1]):
            return None
        if columns[column]:
            gap = word.left - columns[column][-1].right
            if not -1 <= gap <= _ALIGNMENT:
                return None
        elif word.left > anchors[column] + _ALIGNMENT:
            return None
        columns[column].append(word)
    return tuple(" ".join(word.text for word in column) for column in columns)


def _heading_anchors(heading: _VisualLine, detail: _VisualLine) -> tuple[float, ...] | None:
    anchors = []
    index = 0
    for label in _HEADING:
        anchors.append(heading.words[index].left)
        index += len(label.split())
    anchors = tuple(anchors)
    if _column_fields(heading, anchors) == _HEADING and _column_fields(detail, anchors) == _DETAIL_HEADING:
        return anchors
    return None


def _read_metadata(
    lines: list[_VisualLine], page: int, total_pages: int, issues: list[str]
) -> dict[str, str]:
    metadata = {}
    found_page_label = False
    for line in lines:
        matches = list(_METADATA.finditer(line.text))
        if not matches or matches[0].start() != 0:
            issues.append(f"PDF page {page}, line {line.number}: unrecognized report header {line.text!r}.")
            continue
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line.text)
            value = line.text[match.end():end].strip()
            label = match.group("label")
            if label is None:
                expected_label = (str(page), str(total_pages))
                if found_page_label or match.groups()[1:] != expected_label or value:
                    issues.append(f"PDF page {page}, line {line.number}: expected Page {page} of {total_pages}.")
                found_page_label = True
                continue
            key = _FIELD_NAMES[label]
            if ":" in value or (key == "units" and not _UNITS.fullmatch(value)):
                issues.append(f"PDF page {page}, line {line.number}: invalid {label} value {value!r}.")
            elif value:
                if key in metadata and metadata[key] != value:
                    issues.append(f"PDF page {page}, line {line.number}: conflicting {label} values.")
                metadata[key] = value
    if not found_page_label:
        issues.append(f"PDF page {page}: missing Page {page} of {total_pages} label.")
    if "units" not in metadata:
        issues.append(f"PDF page {page}: missing explicit report units.")
    if not any(key in metadata for key in _PRIMARY_IDS):
        issues.append(f"PDF_PAGE_IDENTITY_MISSING: PDF page {page} has no labelled drawing or part identifier.")
    return metadata


def _valid_values(cells: tuple[str, ...] | None) -> bool:
    if cells is None:
        return False
    dim, line, element, nominal, upper, actual, deviation = cells
    return bool(
        (not dim or _INTEGER.fullmatch(dim)) and _INTEGER.fullmatch(line) and element
        and _DECIMAL.fullmatch(nominal) and _DECIMAL.fullmatch(upper)
        and (not actual or _DECIMAL.fullmatch(actual)) and (not deviation or _DECIMAL.fullmatch(deviation))
    )


def _valid_detail(cells: tuple[str, ...] | None) -> bool:
    if cells is None:
        return False
    dim, element, characteristic, nominal, lower, actual, error = cells
    return bool(
        not dim and _INTEGER.fullmatch(element) and re.search(r"[A-Za-z]", characteristic)
        and not nominal and _DECIMAL.fullmatch(lower) and not actual
        and (not error or _DECIMAL.fullmatch(error))
    )


def _read_records(
    lines: list[_VisualLine], anchors: tuple[float, ...], page: int,
    detail_gap: float, issues: list[str],
) -> list[Measurement]:
    records = []
    index = 0
    while index < len(lines):
        line = lines[index]
        cells = _column_fields(line, anchors)
        index += 1
        if not _valid_values(cells):
            issues.append(f"PDF page {page}, line {line.number}: unrecognized measurement row {line.text!r}.")
            continue
        detail = lines[index] if index < len(lines) else None
        detail_cells = _column_fields(detail, anchors) if detail else None
        if detail is None or abs(detail.top - line.top - detail_gap) > _LINE_TOLERANCE or not _valid_detail(detail_cells):
            issues.append(
                f"PDF page {page}, line {line.number}: missing or invalid measurement detail after {line.text!r}."
            )
            continue
        dim, line_no, _, nominal, upper, actual, _ = cells
        _, element, characteristic, _, lower, _, error = detail_cells
        records.append(Measurement(
            dim_no=dim, line_no=line_no, element_no=element, characteristic=characteristic,
            nominal=nominal, upper=upper, lower=lower, actual=actual, error=error,
            page=page, visual_lines=(line.number, detail.number), raw_text=f"{line.text}\n{detail.text}",
        ))
        index += 1
    if not records:
        issues.append(f"PDF page {page}: no complete measurement records found.")
    return records


def _read_page(page: Page, count: int, issues: list[str]) -> tuple[dict[str, str], list[Measurement]]:
    number = page.page_number
    try:
        lines = _visual_lines(page)
    except Exception:
        # A failed extraction is evidence of an unreadable page, even if other pages decode.
        issues.append(f"PDF page {number}: could not read supported horizontal measurement text.")
        return {}, []
    if [line.text for line in lines[:2]] != ["GEOPAK", "Measurement Report"]:
        issues.append(f"PDF page {number}: missing supported GEOPAK report markers.")
        return {}, []

    header_index = next((index for index, line in enumerate(lines) if line.text == " ".join(_HEADING)), None)
    if header_index is None or header_index + 1 >= len(lines):
        issues.append(f"PDF page {number}: missing supported GEOPAK measurement headings.")
        return {}, []
    header, detail_header = lines[header_index:header_index + 2]
    metadata = _read_metadata(lines[2:header_index], number, count, issues)
    anchors = _heading_anchors(header, detail_header)
    if anchors is None:
        issues.append(f"PDF page {number}, lines {header.number}–{detail_header.number}: invalid measurement columns.")
        return metadata, []
    # The supported table continues to the end of the page, including any
    # visually present rows beyond the last one in the extracted text.
    left = anchors[0] - _ALIGNMENT
    if any(image["x1"] > left and image["x0"] < page.bbox[2]
           and image["bottom"] > detail_header.bottom and image["top"] < page.bbox[3]
           for image in page.images):
        issues.append(f"PDF_TABLE_IMAGE_UNVERIFIED: PDF page {number} has image content in the measurement table.")
    gap = detail_header.top - header.top
    return metadata, _read_records(lines[header_index + 2:], anchors, number, gap, issues)


def _validate_page_identities(identities: dict[int, set[tuple[str, str]]], issues: list[str]) -> None:
    if not identities:
        return
    first_page = next(iter(identities))
    linked = identities[first_page].copy()
    remaining = {page: values for page, values in identities.items() if page != first_page}
    while remaining:
        matches = [page for page, values in remaining.items() if values & linked]
        if not matches:
            pages = ", ".join(f"PDF page {page}" for page in remaining)
            issues.append(
                f"PDF_PAGE_IDENTITY_DISCONNECTED: {pages} cannot be linked to PDF page {first_page} "
                "through a shared drawing or part identifier."
            )
            return
        for page in matches:
            linked.update(remaining.pop(page))


def parse_cmm(path: Path) -> ParsedReport:
    """Extract exact tokens and collect issues that prohibit document-wide transfer."""
    try:
        data = path.read_bytes()
    except OSError:
        return ParsedReport(path.name, "", issues=("Could not read the PDF file.",))

    digest = sha256(data).hexdigest()
    if not data.startswith(b"%PDF-") or not data.rstrip(b"\x00\t\n\f\r ").endswith(b"%%EOF"):
        return ParsedReport(path.name, digest, issues=("The PDF file is invalid or incomplete.",))

    metadata: dict[str, str] = {}
    page_identities: dict[int, set[tuple[str, str]]] = {}
    records: list[Measurement] = []
    issues: list[str] = []
    try:
        with BytesIO(data) as stream, pdfplumber.open(stream) as pdf:
            if pdf.doc.encryption is not None:
                return ParsedReport(path.name, digest, issues=("The PDF is encrypted.",))
            if not pdf.pages:
                issues.append("The PDF has no readable pages.")
            for page in pdf.pages:
                page_metadata, page_records = _read_page(page, len(pdf.pages), issues)
                records.extend(page_records)
                primary = {(key, page_metadata[key]) for key in _PRIMARY_IDS if key in page_metadata}
                if primary:
                    page_identities[page.page_number] = primary
                for key, value in page_metadata.items():
                    if key in metadata and metadata[key] != value:
                        issues.append(f"PDF page {page.page_number}: conflicting {key} {value!r}; earlier page has {metadata[key]!r}.")
                    else:
                        metadata[key] = value
    except PdfminerException as exc:
        if exc.args and isinstance(exc.args[0], PDFEncryptionError):
            issues.append("The PDF is encrypted.")
        else:
            issues.append("Could not read the PDF document.")
    except Exception:
        # Malformed PDF internals can also fail while the library enumerates pages.
        issues.append("Could not read the PDF document.")

    _validate_page_identities(page_identities, issues)
    units = metadata.pop("units", "")
    warnings = tuple(f"PDF {key} is missing." for key in ("revision", "serial") if key not in metadata)
    return ParsedReport(path.name, digest, metadata, units, tuple(records), tuple(issues), warnings)
