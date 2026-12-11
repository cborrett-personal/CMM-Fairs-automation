"""Source-run desktop application, or a headless command-line transfer."""

import argparse
from pathlib import Path
import sys
from zipfile import BadZipFile


def main(argv=None):
    parser = argparse.ArgumentParser(description="Transfer verified CMM diameters and single distances to a new draft Form 3")
    commands = parser.add_subparsers(dest="command")
    command = commands.add_parser("transfer", help="Transfer two local files without opening a desktop window")
    command.add_argument("--form3", required=True, type=Path, help="Partially populated Form 3 XLSX")
    command.add_argument("--report", required=True, type=Path, help="Supported text-based GEOPAK PDF")
    command.add_argument("--output", required=True, type=Path, help="New draft XLSX path (must not exist)")
    command.add_argument("--quality-decision", type=Path, help="Optional fingerprint-bound JSON record of an already documented A&M Quality decision")
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            from .desktop import run

            run()
            return 0
        from .service import transfer

        from .quality import load_quality_decision
        decision = load_quality_decision(args.quality_decision) if args.quality_decision else None
        outcome = transfer(args.form3, args.report, args.output, quality_decision=decision)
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
