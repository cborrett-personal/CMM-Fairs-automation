# Replace existing Results from verified CMM sources

Base: PR14. Scope: AC89–AC93, preserving the current source-column and instance rules.

1. Reproduce the current preservation behaviour with failing normal-entry saved-cell tests for existing text, numbers, zero and ordinary formulas in both layouts.
2. Permit canonical CMM-backed replacements in the package planner and writer proof. Retain unmatched/unsafe/manual-only entries with review reasons; preserve Tooling and the strict legacy profile.
3. Remove superseded formula nodes and linked calculation-chain bookkeeping safely. Record previous values in Review and expose replacement counts in desktop/CLI/workbook summaries.
4. Update superseded normal-profile expectations, run the full suite and privately verify seeded mistakes through the installed guided workflow, preserving the input files and approved mappings.
5. Publish a separate authored/synthetic-only draft on PR14. Keep private workbooks and reports local and leave all merges for review.
