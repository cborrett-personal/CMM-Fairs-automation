"""Source-run desktop application, or a headless command-line transfer."""

import argparse
from pathlib import Path
import sys
from zipfile import BadZipFile


def main(argv=None):
    parser = argparse.ArgumentParser(description="Transfer CMM report evidence to a new draft Form 3")
    commands = parser.add_subparsers(dest="command")
    command = commands.add_parser("transfer", help="Transfer a local report package without opening a desktop window")
    command.add_argument("--form3", required=True, type=Path, help="Partially populated Form 3 XLSX")
    command.add_argument("--report", required=True, action="append", type=Path, help="CMM report PDF (repeat for each report)")
    command.add_argument("--output", required=True, type=Path, help="New draft XLSX path (must not exist)")
    command.add_argument("--options", type=Path, help="Package options JSON. Explicit package flags override its fields.")
    command.add_argument("--article", help="One labelled serial or an article name configured in the options file")
    command.add_argument("--confirm-pairing", action="store_true", default=None,
                         help="Confirm the workbook and reports belong together when identity is absent")
    command.add_argument("--units-mm", action="store_true", default=None, help="Assume mm where units are absent")
    command.add_argument("--reporting-slots", action="store_true", default=None,
                         help="Confirm repeated readings use reporting slots")
    command.add_argument("--scalar-magnitude", action="store_true", default=None,
                         help="Use the positive-size convention for signed scalar lengths")
    command.add_argument("--test-only", action="store_true", default=None, help="Label the new draft TEST ONLY")
    command.add_argument("--decision-reference", help="Optional reference for the decisions above")
    command.add_argument("--legacy-strict", action="store_true", help="Use the strict single-report importer")
    command.add_argument("--quality-decision", type=Path,
                         help="Exact-input Quality or TEST ONLY JSON record for the strict single-report importer")
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            from .desktop import run

            run()
            return 0
        from .desktop import _format_outcome, _options_with_overrides, transfer_automatic, transfer_with_options, transfer_with_record

        overrides = {
            "selected_article": args.article,
            "pairing_confirmed": args.confirm_pairing,
            "dimensional_units": "mm" if args.units_mm else None,
            "reporting_slots": args.reporting_slots,
            "scalar_magnitude": args.scalar_magnitude,
            "test_only": args.test_only,
            "reference": args.decision_reference,
        }
        if not (args.legacy_strict or args.quality_decision):
            if args.options is None and all(value is None for value in overrides.values()):
                outcome = transfer_automatic(args.form3, tuple(args.report), output_path=args.output)
            else:
                options = _options_with_overrides(args.options, fallback_reference="Command-line options", **overrides)
                outcome = transfer_with_options(args.form3, tuple(args.report), args.output, options=options)
            print(_format_outcome(outcome))
            return 2 if outcome.blocked else 0

        if len(args.report) != 1 or args.options is not None or any(value is not None for value in overrides.values()):
            command.error("The strict legacy importer accepts exactly one --report and cannot use package options.")
        outcome = transfer_with_record(args.form3, args.report[0], args.output, decision_path=args.quality_decision)
        if getattr(outcome, 'test_only', False):
            print("TEST ONLY — Quality confirmation pending. Not for production or sign-off.")
        if getattr(outcome, 'coverage', {}):
            print(f"Transfer coverage: {outcome.coverage['status']}")
        print(f"Draft saved: {outcome.output_path}")
        for message in outcome.messages:
            print(message)
        print("DRAFT: A&M review and sign-off required. See CMM Review.")
        return 2 if outcome.blocked else 0
    except (OSError, ValueError, BadZipFile, ImportError) as error:
        print(f"Transfer could not complete: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
