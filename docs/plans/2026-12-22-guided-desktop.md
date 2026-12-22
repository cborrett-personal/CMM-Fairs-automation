# Guided desktop transfer

Base: PR12. Scope: AC79–AC85, keeping the package planner/writer and headless compatibility.

1. Add failing saved-workbook tests for guided missing-fact confirmation and safe private-rule reuse. Demonstrate red before implementation.
2. Add a typed question controller and local application rule registry. Bind choices to current files; never override printed conflicts or infer physical assignments.
3. Replace the desktop options/checkbox form with two input selectors and guided questions. Keep dialogs on the UI thread and parsing/writing in its worker. Update user instructions and UI regression tests.
4. Run focused and full tests. Install only previously verified private rules locally, rerun the user's private example without selecting a settings file and independently reopen saved cells. No real job material enters GitHub.
5. Review the diff, publish a separate draft on PR12, update the local launcher and leave all merges to the user. Report native UI/Excel checks honestly.
