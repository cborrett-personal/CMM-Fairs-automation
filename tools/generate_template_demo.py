"""Generate disposable synthetic inputs from the supplied blank A&M template."""

import argparse
from copy import copy
from decimal import Decimal
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZipFile

from reportlab.pdfgen.canvas import Canvas


TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "am-fair-form3.xlsx"
_FORM3_PART = "xl/worksheets/sheet5.xml"
_SHEET_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_BLANK_CELL = re.compile(rb'<c r="([A-Z]+[0-9]+)"([^<>]*?)/>')
_DRAWING = "SYN-DWG-482"
_SERIAL = "SYN-SN-614"
_ISSUE = "A"
_PART_NAME = "Synthetic spindle collar"
_HEIGHT = 842
_HEADINGS = (
    (68, "Dim"), (93, "Line"), (116, "Element name"), (310, "Nominal"),
    (361, "Upper tol."), (421, "Actual"), (469, "Deviation"), (519, "Tol. graphic"),
)
_DETAIL_HEADINGS = (
    (69, "No."), (90, "El.no."), (116, "Characteristic"), (361, "Lower tol."), (477, "Error"),
)


def _fill_blank_cells(sheet, values):
    remaining = dict(values)

    def replace(match):
        address = match[1].decode("ascii")
        if address not in remaining:
            return match[0]
        value = remaining.pop(address)
        if value.startswith("="):
            payload = f"><f>{escape(value[1:])}</f></c>"
        else:
            payload = f' t="inlineStr"><is><t>{escape(value)}</t></is></c>'
        return match[0][:-2] + payload.encode("utf-8")

    patched = _BLANK_CELL.sub(replace, sheet)
    if remaining:
        raise ValueError(f"Expected blank template cells: {', '.join(remaining)}")
    return patched


def _form3_values(sheet):
    requirements = {
        17: "¡10.000 +0.010/-0.000",
        30: "¡8.000 ±0.010",
        43: "¡12.000 ±0.010",
        44: "¡6.000 ±0.010",
    }
    values = {"N14": "Units", "O14": "mm"}
    for cell in ET.fromstring(sheet).findall("./s:sheetData/s:row/s:c", _SHEET_NS):
        match = re.fullmatch(r"C(\d+)", cell.get("r", ""))
        if not match or cell.find("s:v", _SHEET_NS) is None:
            continue
        row = int(match[1])
        if row <= 16:
            continue
        values[f"D{row}"] = f"S{row - 16}"
        values[f"E{row}"] = "Diameter" if row in requirements else "Distance"
        values[f"F{row}"] = requirements.get(row, f"{row + 20}.000 ±0.100")
    return values


def seed_workbook(path):
    """Fill input fields in a copy, preserving the original package and layout."""
    path = Path(path)
    with ZipFile(TEMPLATE) as original:
        patches = {
            "xl/worksheets/sheet1.xml": {
                "H20": _DRAWING, "K20": _ISSUE, "I22": _PART_NAME, "J10": "SYN-FAIR-027",
            },
            "xl/worksheets/sheet3.xml": {
                "I10": _SERIAL, "I13": "='Page 1'!$K$20",
            },
            _FORM3_PART: _form3_values(original.read(_FORM3_PART)),
        }
        with ZipFile(path, "x") as seeded:
            seeded.comment = original.comment
            for entry in original.infolist():
                contents = original.read(entry)
                if entry.filename in patches:
                    contents = _fill_blank_cells(contents, patches[entry.filename])
                seeded.writestr(copy(entry), contents)
    return path


def _text(canvas, top, cells):
    for left, value in cells:
        canvas.drawString(left, _HEIGHT - top, value)


def _header(canvas, page, *, serial, units):
    if page == 1:
        canvas.setFont("Helvetica-Bold", 20)
        canvas.drawCentredString(298, _HEIGHT - 52, "Measurement Report")
        canvas.setFont("Helvetica", 10)
        for top, value in ((73, "Sable Gauge Studio"), (87, "8 Test Yard"), (100, "Sample Bay")):
            canvas.drawCentredString(298, _HEIGHT - top, value)
    canvas.setFont("Helvetica", 9)
    start = 115 if page == 1 else 39
    for index, (left, value, right, detail) in enumerate((
        ("Date / time", "2032-05-17 / 11:24", "Customer", "Synthetic Works"),
        ("Drawing No.", _DRAWING, "Serial No.", serial),
        ("Issue No.", _ISSUE, "Inspector", "Demo Operator"),
        ("Title", _PART_NAME, "Notes", ""),
    )):
        _text(
            canvas, start + index * 17,
            zip((31, 122, 127, 300, 391, 396), (left, ":", value, right, ":", detail), strict=True),
        )
    if units:
        _text(canvas, start + 67, ((31, f"Units: {units}"),))
    top = start + 90
    headings = _HEADINGS if page == 1 else ((68, "Dim."), *_HEADINGS[1:])
    _text(canvas, top, headings)
    _text(canvas, top + 10, _DETAIL_HEADINGS)
    return top + 34


def _measurement(canvas, top, dim, line, element, nominal, actual, lower):
    upper = "+0.010"
    deviation = Decimal(actual) - Decimal(nominal)
    canvas.drawCentredString(75, _HEIGHT - top, dim)
    canvas.drawCentredString(101, _HEIGHT - top, line)
    _text(canvas, top, ((116, f"SPINDLE_BORE_{element}"),))
    for right, value in ((340, nominal), (391, upper), (448, actual), (498, f"{deviation:+f}")):
        canvas.drawRightString(right, _HEIGHT - top, value)

    detail = _HEIGHT - top - 9.3
    canvas.drawCentredString(101, detail, element)
    canvas.drawString(116, detail, "Diameter")
    canvas.drawRightString(392, detail, lower)
    if deviation > Decimal(upper):
        canvas.drawRightString(500, detail, f"{deviation - Decimal(upper):+f}")
    elif deviation < Decimal(lower):
        canvas.drawRightString(500, detail, f"{deviation - Decimal(lower):+f}")


def make_report(path, *, actual="10.0042", serial=_SERIAL, units="mm"):
    """Draw two pages of synthetic measurements with selectable PDF text."""
    if not re.fullmatch(r"[+-]?[0-9]+\.[0-9]{4}", actual):
        raise ValueError("The first Actual must be a decimal token with four decimal places")
    pages = (
        (
            ("1", "240", "31", "10.000", actual, "-0.000"),
            ("5", "370", "43", "8.000", "8.0020", "-0.010"),
        ),
        (
            ("10", "490", "52", "12.000", "12.0101", "-0.010"),
            ("11", "510", "64", "6.000", "6.0013", "-0.010"),
            ("11", "640", "78", "6.000", "6.0037", "-0.010"),
        ),
    )
    path = Path(path)
    with path.open("xb") as report:
        canvas = Canvas(report, pagesize=(595, _HEIGHT), invariant=1)
        canvas.setTitle("Synthetic GEOPAK measurement report")
        canvas.setAuthor("Synthetic template demo generator")
        for page, records in enumerate(pages, start=1):
            top = _header(canvas, page, serial=serial, units=units)
            for record in records:
                _measurement(canvas, top, *record)
                top += 30
            if page == 1:
                for index, line in enumerate(("#BUB_72", "7.0192", "#BUB_13", "PASS")):
                    _text(canvas, top + index * 16, ((43, line),))
            _text(canvas, 805, (
                (43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"),
                (480, f"- Page {page} of {len(pages)} -"),
            ))
            canvas.showPage()
        canvas.save()
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--actual", default="10.0042", help="First printed Actual, with four decimal places")
    options = parser.parse_args()
    options.output_dir.mkdir(parents=True, exist_ok=True)
    seed_workbook(options.output_dir / "seeded-job.xlsx")
    make_report(options.output_dir / "report.pdf", actual=options.actual)


if __name__ == "__main__":
    main()
