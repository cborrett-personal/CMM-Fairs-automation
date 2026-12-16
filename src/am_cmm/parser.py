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

from .models import Measurement, ParsedReport, ReportAnnotation


_HEADING = ("Dim", "Line", "Element name", "Nominal", "Upper tol.", "Actual", "Deviation")
_DETAIL_HEADING = ("No.", "El.no.", "Characteristic", "", "Lower tol.", "", "Error")
# The repeat-mode printout centers numeric values within separate horizontal bands.
# The gaps reject displaced tokens and distinguish the standalone axis from Nominal.
_REPEAT_BANDS = ((64, 87), (88, 114), (115, 270), (276, 291), (297, 351),
                 (354, 403), (405, 459), (461, 513), (515, 568))
_REPEAT_HEADING = ("Dim", "Line", "Element name", "", "Nominal", "Upper tol.",
                   "Actual", "Deviation", "Tol. graphic")
_REPEAT_DETAIL_HEADING = ("No.", "El.no.", "Characteristic", "", "", "Lower tol.", "", "Error", "")
_REPEAT_HEADER_PAIRS = (("Date / time", "Customer"), ("Drawing No.", "Serial No."),
                        ("Issue No.", "Inspector"), ("Title", "Notes"))
_REPEAT_FOOTER = re.compile(
    r"GEOPAK CMM repeat mode in MCOSMOS-3 v[0-9]+\.[0-9]+\.[0-9]+ - Page ([0-9]+) of ([0-9]+) -"
)
_ALIGNMENT = 4.0  # Point allowance for left-aligned text in the supported table.
_LINE_TOLERANCE = 2.0
_INTEGER = re.compile(r"[0-9]+")
_DECIMAL_TOKEN = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_DECIMAL = re.compile(_DECIMAL_TOKEN)
_UNITS = re.compile(r"[A-Za-zµμ]+")
_BALLOON = re.compile(r"#BUB_[0-9]+")
_TYPED_NUMBER = rf"{_DECIMAL_TOKEN}(?:°|[A-Za-zµμ]{{1,3}})?"
_TYPED_NOTE = re.compile(rf"(?:{_TYPED_NUMBER})(?: *[Xx×] *{_TYPED_NUMBER})?|PASS|UNABLE(?: TO MEASURE)?")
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
        dim, line_no, element_name, nominal, upper, actual, deviation = cells
        _, element, characteristic, _, lower, _, error = detail_cells
        records.append(Measurement(
            dim_no=dim, line_no=line_no, element_no=element, characteristic=characteristic,
            nominal=nominal, upper=upper, lower=lower, actual=actual, error=error,
            page=page, visual_lines=(line.number, detail.number), raw_text=f"{line.text}\n{detail.text}",
            element_name=element_name, deviation=deviation,
        ))
        index += 1
    if not records:
        issues.append(f"PDF page {page}: no complete measurement records found.")
    return records


def _read_page(
    page: Page, lines: list[_VisualLine], count: int, issues: list[str],
) -> tuple[dict[str, str], list[Measurement]]:
    number = page.page_number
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
    # Images can cover the column headings or add rows beyond the extracted text.
    left = anchors[0] - _ALIGNMENT
    if any(image["x1"] > left and image["x0"] < page.bbox[2]
           and image["bottom"] > header.top and image["top"] < page.bbox[3]
           for image in page.images):
        issues.append(f"PDF_TABLE_IMAGE_UNVERIFIED: PDF page {number} has image content in the measurement table.")
    gap = detail_header.top - header.top
    return metadata, _read_records(lines[header_index + 2:], anchors, number, gap, issues)


def _repeat_columns(line: _VisualLine) -> tuple[str, ...] | None:
    columns: list[list[_Word]] = [[] for _ in _REPEAT_BANDS]
    for word in line.words:
        for column, (left, right) in zip(columns, _REPEAT_BANDS):
            if left <= word.left and word.right <= right:
                if column and not -1 <= word.left - column[-1].right <= _ALIGNMENT:
                    return None
                column.append(word)
                break
        else:
            return None
    return tuple(" ".join(word.text for word in column) for column in columns)


def _label_value(text: str, label: str) -> str | None:
    match = re.fullmatch(rf"{re.escape(label)}\s*:\s*(.*)", text)
    return match[1] if match else None


def _repeat_metadata(
    lines: list[_VisualLine], page: int, issues: list[str],
) -> tuple[dict[str, str], float]:
    # Page 1 can have a centered company/address masthead before the paired fields.
    prefix_size = 0
    if page == 1 and lines and lines[0].text == "Measurement Report":
        prefix_size = 1
        while prefix_size < len(lines) and 180 <= lines[prefix_size].words[0].left <= 340:
            prefix_size += 1
        if prefix_size > 4 or any(
            not 180 <= line.words[0].left < line.words[-1].right <= 420 or ":" in line.text
            for line in lines[:prefix_size]
        ):
            issues.append(f"PDF page {page}: unrecognized repeat-mode report masthead.")

    fields = lines[prefix_size:]
    first_top = fields[0].top if fields else 0
    if (page == 1 and prefix_size == 0) or not 4 <= len(fields) <= 5:
        issues.append(f"PDF page {page}: missing or unrecognized repeat-mode report fields.")
        return {}, first_top

    keys = ((None, None), ("drawing", "serial"), ("revision", None), (None, None))
    metadata = {}
    for line, labels, field_keys in zip(fields, _REPEAT_HEADER_PAIRS, keys):
        split = next((index for index, word in enumerate(line.words) if word.left >= 299), 0)
        if (
            not split or not 27 <= line.words[0].left <= 36 or line.words[split].left > 306
            or line.words[split - 1].right > line.words[split].left
        ):
            issues.append(f"PDF page {page}, line {line.number}: invalid repeat-mode header columns.")
            continue
        sides = (line.words[:split], line.words[split:])
        for words, label, key in zip(sides, labels, field_keys):
            value = _label_value(" ".join(word.text for word in words), label)
            if value is None or (key and ":" in value):
                issues.append(f"PDF page {page}, line {line.number}: invalid {label} report field.")
            elif key and value:
                metadata[key] = value
    if len(fields) == 5:
        units = _label_value(fields[4].text, "Units")
        if units and _UNITS.fullmatch(units) and 27 <= fields[4].words[0].left <= 36:
            metadata["units"] = units
        else:
            issues.append(f"PDF page {page}, line {fields[4].number}: invalid Units report field.")
    if "drawing" not in metadata:
        issues.append(f"PDF_PAGE_IDENTITY_MISSING: PDF page {page} has no labelled drawing identifier.")
    return metadata, first_top


def _repeat_values(cells: tuple[str, ...] | None) -> bool:
    if cells is None:
        return False
    dim, line, element, axis, nominal, upper, actual, deviation, graphic = cells
    return bool(
        (not dim or _INTEGER.fullmatch(dim)) and _INTEGER.fullmatch(line) and element
        and axis in ("", "X", "Y", "Z") and _DECIMAL.fullmatch(upper) and not graphic
        and all(not value or _DECIMAL.fullmatch(value) for value in (nominal, actual, deviation))
    )


def _repeat_detail(cells: tuple[str, ...] | None) -> bool:
    if cells is None:
        return False
    dim, element, characteristic, axis, nominal, lower, actual, error, graphic = cells
    return bool(
        not dim and _INTEGER.fullmatch(element) and re.search(r"[A-Za-z]", characteristic)
        and axis in ("", "X", "Y", "Z") and (not nominal or axis)
        and _DECIMAL.fullmatch(lower) and not graphic
        and all(not value or _DECIMAL.fullmatch(value) for value in (nominal, actual, error))
    )


def _read_repeat_records(
    lines: list[_VisualLine], page: int, detail_gap: float, issues: list[str],
) -> tuple[list[Measurement], list[ReportAnnotation]]:
    records = []
    annotations = []
    label = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if 40 <= line.words[0].left <= 45:
            text = line.text
            if line.words[-1].right <= 87 and _BALLOON.fullmatch(text):
                label = text
                annotations.append(ReportAnnotation(
                    page, (line.number,), text, label, "Typed balloon label without a verified machine dimension association.",
                ))
                continue
            note_right = 145 if text == "UNABLE TO MEASURE" else 87
            contiguous = all(
                -1 <= right.left - left.right <= _ALIGNMENT
                for left, right in zip(line.words, line.words[1:])
            )
            if label and _TYPED_NOTE.fullmatch(text) and line.words[-1].right <= note_right and contiguous:
                annotations.append(ReportAnnotation(
                    page, (line.number,), text, label, "Typed reading or note without a verified machine value column.",
                ))
                continue
        label = ""
        cells = _repeat_columns(line)
        if not _repeat_values(cells):
            issues.append(f"PDF page {page}, line {line.number}: unrecognized measurement row {line.text!r}.")
            continue
        detail = lines[index] if index < len(lines) else None
        detail_cells = _repeat_columns(detail) if detail else None
        if detail is None or abs(detail.top - line.top - detail_gap) > _LINE_TOLERANCE or not _repeat_detail(detail_cells):
            issues.append(f"PDF page {page}, line {line.number}: missing or invalid measurement detail after {line.text!r}.")
            continue
        dim, line_no, element_name, axis, nominal, upper, actual, deviation, _ = cells
        _, element, characteristic, detail_axis, detail_nominal, lower, detail_actual, error, _ = detail_cells
        if characteristic.casefold() == "diameter" and not nominal:
            issues.append(f"PDF page {page}, line {line.number}: missing diameter nominal.")
        records.append(Measurement(
            dim_no=dim, line_no=line_no, element_no=element, characteristic=characteristic,
            nominal=nominal, upper=upper, lower=lower, actual=actual, error=error, page=page,
            visual_lines=(line.number, detail.number), raw_text=f"{line.text}\n{detail.text}",
            element_name=element_name, deviation=deviation, axis=axis, detail_axis=detail_axis,
            detail_nominal=detail_nominal, detail_actual=detail_actual,
        ))
        index += 1
    if not records:
        issues.append(f"PDF page {page}: no complete measurement records found.")
    return records, annotations


def _repeat_images_valid(
    page: Page, lines: list[_VisualLine], records: list[Measurement], metadata_top: float, footer_top: float,
) -> bool:
    record_tops = [lines[record.visual_lines[0] - 1].top for record in records]
    for image in page.images:
        left, right, top, bottom = (image[key] for key in ("x0", "x1", "top", "bottom"))
        if any(left < word.right and right > word.left and top < word.bottom and bottom > word.top
               for line in lines for word in line.words):
            return False
        if page.page_number == 1 and 0 <= top < bottom <= metadata_top and (
            28 <= left < right <= 180 or 420 <= left < right <= 567
        ):
            continue
        # A decorative bitmap must fit a gutter beside a decoded record.
        if bottom <= footer_top and any(abs(top - record_top) <= 3 for record_top in record_tops) and (
            (28 <= left < right <= 60 and 0 < bottom - top <= 31)
            or (514 <= left < right <= 567 and 0 < bottom - top <= 13)
        ):
            continue
        return False
    return True


def _read_repeat_page(
    page: Page, lines: list[_VisualLine], count: int, issues: list[str],
) -> tuple[dict[str, str], list[Measurement], list[ReportAnnotation]]:
    number = page.page_number
    heading = _REPEAT_HEADING if number == 1 else ("Dim.", *_REPEAT_HEADING[1:])
    heading_text = " ".join(cell for cell in heading if cell)
    header_index = next((index for index, line in enumerate(lines) if line.text == heading_text), None)
    if header_index is None or header_index + 2 >= len(lines):
        issues.append(f"PDF page {number}: missing supported repeat-mode GEOPAK measurement headings.")
        return {}, [], []
    metadata, metadata_top = _repeat_metadata(lines[:header_index], number, issues)
    header, detail_header = lines[header_index:header_index + 2]
    gap = detail_header.top - header.top
    if (
        not 8 <= gap <= 12 or _repeat_columns(header) != heading
        or _repeat_columns(detail_header) != _REPEAT_DETAIL_HEADING
    ):
        issues.append(f"PDF page {number}, lines {header.number}–{detail_header.number}: invalid measurement columns.")
        return metadata, [], []
    footer = lines[-1]
    mark = _REPEAT_FOOTER.fullmatch(footer.text)
    if mark is None or mark.groups() != (str(number), str(count)) or not 25 <= page.height - footer.top <= 60:
        issues.append(f"PDF page {number}, line {footer.number}: expected GEOPAK footer for Page {number} of {count}.")
    end_index = -1 if mark else len(lines)
    records, annotations = _read_repeat_records(lines[header_index + 2:end_index], number, gap, issues)
    if not _repeat_images_valid(page, lines, records, metadata_top, footer.top):
        issues.append(f"PDF_TABLE_IMAGE_UNVERIFIED: PDF page {number} has image content outside the decorative regions.")
    return metadata, records, annotations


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
    annotations: list[ReportAnnotation] = []
    missing_unit_pages: list[int] = []
    repeat_mode = False
    try:
        with BytesIO(data) as stream, pdfplumber.open(stream) as pdf:
            if pdf.doc.encryption is not None:
                return ParsedReport(path.name, digest, issues=("The PDF is encrypted.",))
            if not pdf.pages:
                issues.append("The PDF has no readable pages.")
            for page in pdf.pages:
                try:
                    lines = _visual_lines(page)
                except Exception:
                    # Preserve evidence from readable pages even when extraction fails elsewhere.
                    issues.append(f"PDF page {page.page_number}: could not read supported horizontal measurement text.")
                    continue
                if page.page_number == 1:
                    repeat_mode = bool(lines and lines[0].text == "Measurement Report")
                if repeat_mode:
                    page_metadata, page_records, page_annotations = _read_repeat_page(page, lines, len(pdf.pages), issues)
                    annotations.extend(page_annotations)
                    if "units" not in page_metadata:
                        missing_unit_pages.append(page.page_number)
                else:
                    page_metadata, page_records = _read_page(page, lines, len(pdf.pages), issues)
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
    if missing_unit_pages:
        # A missing declaration requires confirmation, but cannot erase printed
        # unsupported units and turn a conflict into an approvable omission.
        if units == "mm":
            units = ""
        pages = ", ".join(str(page) for page in missing_unit_pages)
        warnings += (f"PDF units are missing on page(s) {pages}.",)
    return ParsedReport(path.name, digest, metadata, units, tuple(records), tuple(issues), warnings, tuple(annotations))
