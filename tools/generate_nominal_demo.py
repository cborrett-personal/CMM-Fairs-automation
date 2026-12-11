"""Generate invented nominal-only Form 3 inputs requiring tolerance review."""

import argparse
from decimal import Decimal, localcontext
from pathlib import Path
import re

try:
    from .generate_distance_demo import make_distance_pdf, make_distance_workbook
    from .generate_fixtures import FORM3_HEADINGS
except ImportError:  # Running ``python tools/generate_nominal_demo.py``.
    from generate_distance_demo import make_distance_pdf, make_distance_workbook
    from generate_fixtures import FORM3_HEADINGS


def make_nominal_workbook(path, layout="candidate", *, shifted=False, mutate=None):
    """Omit only the two unique targets' FAIR tolerances in the synthetic trial."""
    def omit_tolerances(workbook, form):
        heading = next(cell for row in form for cell in row if cell.value == FORM3_HEADINGS[0])
        requirement_col = heading.column + 3
        form.cell(heading.row + 1, requirement_col, "Ø10.000")
        form.cell(heading.row + 6, requirement_col, "6.400")
        if mutate is not None:
            mutate(workbook, form)

    return make_distance_workbook(path, layout=layout, shifted=shifted, mutate=omit_tolerances)


def make_nominal_pdf(path, *, actual="6.4148", diameter_actual="10.0042", record_overrides=None, **options):
    """Retain printed report limits; they do not supply a missing FAIR tolerance."""
    if not re.fullmatch(r"[+-]?\d+\.\d{4}", diameter_actual):
        raise ValueError("Diameter Actual must be a decimal token with four decimal places")
    with localcontext() as context:
        context.prec = max(28, len(diameter_actual) + 10)
        records = {0: {"actual": diameter_actual, "deviation": f"{Decimal(diameter_actual) - Decimal('10.000'):+f}"}}
    for index, fields in (record_overrides or {}).items():
        records.setdefault(index, {}).update(fields)
    return make_distance_pdf(path, actual=actual, record_overrides=records, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--actual", default="6.4148", help="Distance Actual with four decimal places")
    parser.add_argument("--diameter-actual", default="10.0042", help="Diameter Actual with four decimal places")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    make_nominal_workbook(args.output_dir / "nominal-candidate.xlsx")
    make_nominal_workbook(args.output_dir / "nominal-v512.xlsx", layout="v512")
    make_nominal_pdf(args.output_dir / "nominal.pdf", actual=args.actual, diameter_actual=args.diameter_actual)


if __name__ == "__main__":
    main()
