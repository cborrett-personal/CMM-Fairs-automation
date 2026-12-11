"""Generate synthetic mixed machine-table and balloon-text transfer inputs."""
import argparse
from decimal import Decimal
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from tools.generate_fixtures import FORMULA, make_workbook
from tools.generate_template_demo import _header, _text


def make_balloon_workbook(path, layout="candidate", *, mutate=None):
    result, tooling = ("G", "J") if layout == "candidate" else ("F", "I")
    char, kind, requirement = ("C", "E", "F") if layout == "candidate" else ("B", "D", "E")

    def edit(book, sheet):
        sheet["B3"], sheet["B5"] = "SYN-DWG-482", "SYN-SN-614"
        rows = (
            (91, "Distance", "6.400", None, None),
            (92, "Angle", "25°", None, None),
            (93, "Surface Roughness", "0.8 Ra", None, None),
            ("94A", "Distance", "1.000", None, None),
            ("94B", "Distance", "1.000", None, None),
            (95, "Distance", "0.000", 0, None),
            (96, "Distance", "1.000", FORMULA, None),
            (97, "Distance", "2.000", None, "Shadowgraph"),
            (98, "Note", "Retain the synthetic note", None, None),
            (99, "Distance", "3.000 ±0.050", None, None),
            (201, "Distance", "9.000", None, None),
            (202, "Thread", "M4", None, None),
            (203, "Radii", "R0.4", None, None),
            (204, "Diameter", "Ø4.000", None, None),
        )
        for row, values in enumerate(rows, 22):
            for col, value in zip((char, kind, requirement, result, tooling), values, strict=True):
                sheet[f"{col}{row}"] = value
            for col in (result, tooling):
                first = sheet[f"{col}{row}"].column
                sheet.merge_cells(start_row=row, start_column=first, end_row=row, end_column=first + 2)
        if mutate:
            mutate(book, sheet)
    return make_workbook(path, layout=layout, mutate=edit)


def _record(canvas, top, dim, line, element, kind, nominal, actual, upper, lower):
    _text(canvas, top, ((68, dim), (93, line), (116, f"SYN_FEATURE_{element}")))
    for right, value in ((340, nominal), (391, upper), (448, actual),
                         (498, f"{Decimal(actual) - Decimal(nominal):+f}")):
        canvas.drawRightString(right, 842 - top, value)
    _text(canvas, top + 9.3, ((93, element), (116, kind)))
    canvas.drawRightString(392, 842 - top - 9.3, lower)


def make_balloon_report(path, *, actual="6.4148", payload_overrides=None,
                        extra_groups=(), header_serial="SYN-SN-614", units="mm"):
    overrides = payload_overrides or {}
    canvas = Canvas(str(path), pagesize=(595, 842), invariant=True)
    canvas.setTitle("Synthetic balloon-text transfer report")
    canvas.setAuthor("Synthetic fixture generator")
    for page in (1, 2):
        top = _header(canvas, page, serial=header_serial, units=units)
        records = (
            ("12", "240", "31", "Diameter", "10.000", "10.0042", "+0.010", "-0.000"),
            ("13", "250", "32", "Diameter", "5.000", "5.0040", "+0.010", "-0.010"),
            ("13", "260", "33", "Diameter", "5.000", "5.0060", "+0.010", "-0.010"),
            ("14", "270", "34", "Distance", "25.000", "25.0500", "+0.100", "-0.100"),
            ("15", "280", "35", "Distance", "0.000", "0.0000", "+0.100", "-0.100"),
            ("16", "290", "36", "Distance", "1.000", "1.0100", "+0.100", "-0.100"),
        ) if page == 1 else (("99", "310", "37", "Distance", "3.000", "3.0100", "+0.050", "-0.050"),)
        for index, record in enumerate(records):
            _record(canvas, top + index * 42, *record)
        groups = (("91", (actual,)), ("92", ("25°",)), ("93", ("0.6430Ra",)),
                  ("94", ("1.0100", "1.0200"))) if page == 1 else (
            ("95", ("0.00",)), ("96", ("1.0100",)), ("97", ("2.0030",)),
            ("99", ("3.0100",)), ("202", ("PASS",)), ("203", ("0.3850",)),
            ("204", ("4.0010",)), ("999", ("3.3300",)), *extra_groups,
        )
        cursor = 515 if page == 1 else 215
        for key, default in groups:
            _text(canvas, cursor, ((43, f"#BUB_{key}"),))
            payloads = overrides.get(key, default)
            for payload in payloads:
                cursor += 14
                _text(canvas, cursor, ((43, payload),))
            cursor += 24
        _text(canvas, 805, ((43, "GEOPAK CMM repeat mode in MCOSMOS-3 v4.3.2"), (480, f"- Page {page} of 2 -")))
        canvas.showPage()
    canvas.save()
    return Path(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--actual", default="6.4148")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for layout in ("candidate", "v512"):
        make_balloon_workbook(args.output_dir / f"balloon-{layout}.xlsx", layout)
    make_balloon_report(args.output_dir / "balloon-report.pdf", actual=args.actual)


if __name__ == "__main__":
    main()
