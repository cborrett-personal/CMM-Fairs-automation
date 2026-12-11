"""Author reproducible synthetic inputs for the public transfer acceptance tests."""

from datetime import datetime
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
FORMULA = '=IF(1=1,"","x")'
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
CORE_NS = "http://purl.org/dc/terms/"
TIMESTAMP = (2026, 1, 1, 0, 0, 0)
FORM3_HEADINGS = (
    "5. Char No.",
    "6. Reference Location",
    "7. Characteristic Designator",
    "8. Requirement",
    "9. Results",
    "10. Designed / Qualified Tooling",
    "11. Nonconformance Number",
)


def _synthetic_image():
    image = Image.new("RGB", (72, 36), "#d8eff1")
    draw = ImageDraw.Draw(image)
    draw.rectangle((4, 4, 67, 31), outline="#204960")
    draw.ellipse((26, 8, 46, 28), outline="#204960", width=2)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return SpreadsheetImage(buffer)


def _normalize_package(source, path, form_member, formula_cell):
    with ZipFile(source) as original, ZipFile(path, "w") as output:
        for name in original.namelist():
            contents = original.read(name)
            if name == "docProps/core.xml":
                root = ET.fromstring(contents)
                root.find(f"{{{CORE_NS}}}modified").text = "2026-01-01T00:00:00Z"
                contents = ET.tostring(root, encoding="utf-8")
            elif name == form_member:
                root = ET.fromstring(contents)
                cell = root.find(f".//{{{SHEET_NS}}}c[@r='{formula_cell}']")
                if cell is not None and cell.find(f"{{{SHEET_NS}}}f") is not None:
                    cell.set("t", "str")
                    contents = ET.tostring(root, encoding="utf-8")
            output.writestr(ZipInfo(name, TIMESTAMP), contents, compress_type=ZIP_DEFLATED)


def make_workbook(path, layout="candidate", *, shifted=False, mutate=None):
    """Create one Form 3 workbook, with an optional test-only edit before saving."""
    sheet_name, start_col = {
        "candidate": ("AS9102 Form 3", 3),
        "v512": ("Sheet1", 2),
    }[layout]
    header_row = 16
    if shifted:
        sheet_name = "Inspection lot draft"
        start_col += 2
        header_row += 4
    char_col, ref_col, type_col, req_col, res_col, tool_col, nc_col = (
        start_col + offset for offset in (0, 1, 2, 3, 4, 7, 10)
    )
    workbook = Workbook()
    workbook.properties.creator = "Synthetic fixture generator"
    workbook.properties.created = datetime(*TIMESTAMP)
    metadata = workbook.active
    metadata.title = "Metadata"
    metadata["A1"] = "Synthetic records"
    metadata["A2"] = "AM-SYN-001"
    metadata["D2"] = 17
    metadata["D3"] = "=D2*2"
    form = workbook.create_sheet(sheet_name)
    form["A1"] = "Synthetic Form 3"
    form["A3"] = "Drawing Number"
    form["B3"] = "=Metadata!A2"
    form["A4"], form["B4"] = "Drawing Revision", "A"
    form["A5"], form["B5"] = "Serial Number", "SYN-001"
    form["A6"], form["B6"] = "Units", "mm"
    form.add_image(_synthetic_image(), "H2")
    form.sheet_properties.pageSetUpPr.fitToPage = True
    form.page_setup.orientation = "landscape"
    form.page_setup.fitToWidth = 1
    form.page_setup.fitToHeight = 1
    form.print_options.horizontalCentered = True
    form.print_area = f"A1:{get_column_letter(nc_col)}{header_row + 5}"
    form.freeze_panes = f"{get_column_letter(ref_col)}{header_row + 1}"
    form.column_dimensions[get_column_letter(req_col)].width = 28

    columns = (char_col, ref_col, type_col, req_col, res_col, tool_col, nc_col)
    for column, heading in zip(columns, FORM3_HEADINGS, strict=True):
        cell = form.cell(header_row, column, heading)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="204960")
        cell.alignment = Alignment(wrap_text=True)
    rows = (
        (12, "A1", "Diameter", "Ø10.000 +0.010/-0.000", None, None),
        (13, "A2", "Diameter", "Ø5.000 ±0.010", None, None),
        (14, "B1", "Distance", "25 ±0.100", "25.0500", "Vernier"),
        (15, "B2", "Distance", "0 ±0.100", 0, "CMM"),
        (16, "B3", "Distance", "1 ±0.100", FORMULA, "CMM"),
    )
    for row, values in enumerate(rows, start=header_row + 1):
        for column, value in zip(columns[:6], values, strict=True):
            form.cell(row, column, value)
        for column in (res_col, tool_col):
            form.merge_cells(start_row=row, start_column=column, end_row=row, end_column=column + 2)
        result = form.cell(row, res_col)
        result.fill = PatternFill("solid", fgColor="D8EFF1")
        result.number_format = "#,##0.0000"
        form.row_dimensions[row].height = 20

    if mutate is not None:
        mutate(workbook, form)
    formula_cell = form.cell(header_row + 5, res_col).coordinate
    form_member = f"xl/worksheets/sheet{workbook.index(form) + 1}.xml"
    buffer = BytesIO()
    workbook.save(buffer)
    _normalize_package(buffer, path, form_member, formula_cell)
    return path


_PDF_RECORDS = (
    ("12", "100", "CIRCLE_1", "10.000", "+0.010", "10.0042", "0.0042", "1", "Diameter", "-0.000", ""),
    ("13", "110", "CIRCLE_2", "5.000", "+0.010", "5.0040", "0.0040", "2", "Diameter", "-0.010", ""),
    ("13", "120", "CIRCLE_3", "5.000", "+0.010", "5.0060", "0.0060", "3", "Diameter", "-0.010", ""),
    ("14", "130", "DISTANCE_1", "25.000", "+0.100", "25.0600", "0.0600", "4", "Distance", "-0.100", ""),
    ("15", "140", "DISTANCE_2", "0.000", "+0.100", "0.0500", "0.0500", "5", "Distance", "-0.100", ""),
    ("16", "150", "DISTANCE_3", "1.000", "+0.100", "1.0000", "0.0000", "6", "Distance", "-0.100", ""),
)
_PDF_FIELDS = (
    "dim", "line", "element_name", "nominal", "upper", "actual", "deviation",
    "element", "characteristic", "lower", "error",
)
_PDF_XS = (30, 65, 100, 280, 350, 420, 490)


def make_pdf(
    path, *, record_overrides=None, header_overrides=None, extra_line=None,
    page_break_at=None, next_header_overrides=None,
):
    """Draw the supported two-line layout as embedded machine-printed text."""
    header = {
        "drawing": "Drawing No.: AM-SYN-001",
        "revision": "Issue No.: A",
        "serial": "Serial No.: SYN-001",
        "units": "mm",
        "heading1": ("Dim", "Line", "Element name", "Nominal", "Upper tol.", "Actual", "Deviation"),
        "heading2": ("No.", "El.no.", "Characteristic", "", "Lower tol.", "", "Error"),
    }
    header.update(header_overrides or {})
    record_overrides = record_overrides or {}
    canvas = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
    canvas.setTitle("Synthetic GEOPAK measurement report")
    canvas.setAuthor("Synthetic fixture generator")
    def line(y, xs, values):
        for x, value in zip(xs, values, strict=True):
            if value:
                canvas.drawString(x, A4[1] - y, value)

    pages = ((0, len(_PDF_RECORDS), header),)
    if page_break_at is not None:
        pages = (
            (0, page_break_at, header),
            (page_break_at, len(_PDF_RECORDS), header | (next_header_overrides or {})),
        )
    for page, (start, end, page_header) in enumerate(pages, start=1):
        canvas.setFont("Helvetica", 9)
        line(35, (30,), ("GEOPAK",))
        line(55, (30,), ("Measurement Report",))
        identities = "  ".join(
            page_header[key] for key in ("drawing", "revision", "serial") if page_header[key]
        )
        line(75, (30,), (identities,))
        page_label = page_header.get("page", f"Page {page} of {len(pages)}")
        line(95, (30,), (f"Units: {page_header['units']}  {page_label}",))
        line(114, _PDF_XS, page_header["heading1"])
        line(126, _PDF_XS, page_header["heading2"])
        for index in range(start, end):
            record = dict(zip(_PDF_FIELDS, _PDF_RECORDS[index], strict=True))
            record.update(record_overrides.get(index, {}))
            y = 154 + 30 * (index - start)
            line(y, _PDF_XS, tuple(record[field] for field in _PDF_FIELDS[:7]))
            line(y + 12, (65, 100, 350, 490), tuple(record[field] for field in _PDF_FIELDS[7:]))
        if extra_line is not None and page == len(pages):
            line(340, (30,), (extra_line,))
        canvas.showPage()
    canvas.save()
    return path


def main():
    FIXTURES.mkdir(parents=True, exist_ok=True)
    make_workbook(FIXTURES / "form3-candidate.xlsx")
    make_workbook(FIXTURES / "form3-v512.xlsx", layout="v512")
    make_pdf(FIXTURES / "geopak.pdf")


if __name__ == "__main__":
    main()
