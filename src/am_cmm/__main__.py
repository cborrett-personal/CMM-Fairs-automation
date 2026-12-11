"""Source-run desktop application, or a headless command-line transfer."""

import argparse
from pathlib import Path
import sys
from zipfile import BadZipFile


def main(argv=None):
    parser = argparse.ArgumentParser(description="Transfer verified CMM scalar measurements to a new draft Form 3")
    commands = parser.add_subparsers(dest="command")
    command = commands.add_parser("transfer", help="Transfer two local files without opening a desktop window")
    command.add_argument("--form3", required=True, type=Path, help="Partially populated Form 3 XLSX")
    command.add_argument("--report", required=True, type=Path, help="Supported text-based GEOPAK PDF")
    command.add_argument("--output", required=True, type=Path, help="New draft XLSX path (must not exist)")
    command.add_argument("--quality-decision", type=Path, help="Optional exact-input JSON record: documented Quality decision or explicitly labelled TEST ONLY assumptions")
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            from .desktop import run

            run()
            return 0
        from .desktop import transfer_with_record
        outcome = transfer_with_record(args.form3, args.report, args.output, decision_path=args.quality_decision)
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
