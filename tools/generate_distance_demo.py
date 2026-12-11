"""Generate invented Form 3 and GEOPAK inputs for single-distance transfer."""

import argparse
from copy import copy
from decimal import Decimal
from pathlib import Path
import re

try:
    from .generate_fixtures import FORM3_HEADINGS, make_pdf, make_workbook
except ImportError:  # Running ``python tools/generate_distance_demo.py``.
    from generate_fixtures import FORM3_HEADINGS, make_pdf, make_workbook


def make_distance_workbook(path, layout="candidate", *, shifted=False, mutate=None):
    """Append a unique distance and a repeated distance to the public trial."""
    def add_targets(workbook, form):
        heading = next(cell for row in form for cell in row if cell.value == FORM3_HEADINGS[0])
        first_col, first_row = heading.column, heading.row
        columns = tuple(first_col + offset for offset in (0, 1, 2, 3, 4, 7))
        rows = (
            (45, "C1", "Distance", "6.400 +0.050/-0.000", None, None),
            (46, "C2", "Distance", "9 ±0.020", None, None),
        )
        for row, values in enumerate(rows, start=first_row + 6):
            for col, value in zip(columns, values, strict=True):
                form.cell(row, col, value)
            for col in columns[4:]:
                form.cell(row, col)._style = copy(form.cell(first_row + 1, col)._style)
                form.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + 2)
            form.row_dimensions[row].height = 20
        form.print_area = f"A1:{form.cell(first_row + 7, first_col + 10).coordinate}"
        if mutate is not None:
            mutate(workbook, form)

    return make_workbook(path, layout=layout, shifted=shifted, mutate=add_targets)


def make_distance_pdf(path, *, actual="6.4148", record_overrides=None, **options):
    """Print selectable source text, with an exact matching Deviation by default."""
    if not re.fullmatch(r"[+-]?\d+\.\d{4}", actual):
        raise ValueError("Actual must be a decimal token with four decimal places")
    records = {
        3: {
            "dim": "45", "line": "260", "element_name": "SYN_DISTANCE_4",
            "nominal": "6.400", "upper": "+0.050", "actual": actual,
            "deviation": f"{Decimal(actual) - Decimal('6.400'):+f}",
            "element": "4", "characteristic": "Distance Y", "lower": "-0.000", "error": "",
        },
        4: {
            "dim": "46", "line": "280", "element_name": "SYN_DISTANCE_5",
            "nominal": "9.000", "upper": "+0.020", "actual": "9.0030",
            "deviation": "+0.0030", "element": "5", "characteristic": "Distance",
            "lower": "-0.020", "error": "",
        },
        5: {
            "dim": "46", "line": "290", "element_name": "SYN_DISTANCE_6",
            "nominal": "9.000", "upper": "+0.020", "actual": "9.0040",
            "deviation": "+0.0040", "element": "6", "characteristic": "Distance",
            "lower": "-0.020", "error": "",
        },
    }
    for index, fields in (record_overrides or {}).items():
        records.setdefault(index, {}).update(fields)
    return make_pdf(path, record_overrides=records, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--actual", default="6.4148", help="Distance Actual with four decimal places")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    make_distance_workbook(args.output_dir / "distance-candidate.xlsx")
    make_distance_workbook(args.output_dir / "distance-v512.xlsx", layout="v512")
    make_distance_pdf(args.output_dir / "distance.pdf", actual=args.actual)


if __name__ == "__main__":
    main()
