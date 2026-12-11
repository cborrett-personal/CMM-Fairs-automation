# Delivery plan

PR1 established the baseline below. Subsequent user instructions authorized the stacked slices and the complete coverage audit. Keep each PR open and in draft for independent review; publish only synthetic job data and newly authored project material.

| PR | Deliverable and independent verification |
| --- | --- |
| 1 | Diameter-only complete synthetic journey, native window + CLI, heading-discovered layouts, restricted writer, review ledger, all first-write safety guards and acceptance tests. |
| 2 | Use the supplied blank A&M template and multi-page GEOPAK layout. Demonstrate a verified diameter in the saved Form 3 Results cell, with tooling and source trace. Exercise header references, repeated features, blocked inputs and workbook preservation. See [AC12–AC15](spec.md#next-slice-transfer-into-the-supplied-am-workbook). |
| 3 | Verified single-distance Actual transfer, retaining diameter behaviour and saved-cell/source-change proof. |
| 4 | Plain nominal diameter/distance transfer with explicit tolerance-review status and no conformity verdict. |
| 5 | Scalar Radius, bounded numeric serialization handling and explicit record ownership; complete private source/target accounting. |
| 6 | Parent-family review, exact-input TEST ONLY reporting conventions, optional desktop decision record and persistent experimental labels. Normal-importer synthetic regressions and full private saved-workbook audit. |
| Later | A&M semantic decisions, OS-native packaging, manual Excel/desktop checks and independently adjudicated completed-job pilot. These are not approved by successful automated tests. |

## PR1 implementation sequence

1. Record this plan and the numbered criteria in spec.md before production code.
2. Author scratch-generated variants for candidate G/J and v5.12-like F/I layouts plus a real text-based synthetic GEOPAK PDF. Include existing text, zero and blank-display formula, merge/style/print objects, and a synthetic image. Do not sanitize/reuse real documents.
3. Write acceptance tests through `transfer(form3_path, pdf_path, output_path)`, watch them fail, and implement minimal modules: model, parser, workbook discovery/writer, matcher/service and desktop/CLI.
4. Prove one text Actual 10.0042 transfer, both duplicate Dim 13 values held for review, three existing Results retained, strict identity and malformed-report blocking, OOT transfer, source traceability and unchanged inputs/package members.
5. Run all automated tests plus command-line smoke checks. Independently review the complete diff; fix material findings with regression tests.
6. Open a draft PR mapped to acceptance criteria, with exact synthetic trial commands and remaining manual checks. Stop; do not merge or implement later PRs.

## Interfaces and write boundary

`parse_cmm(path) -> ParsedReport`; `read_form3(path) -> Form3`; `plan_transfer(form3, report) -> TransferPlan`; `write_draft(input_path, plan, output_path) -> Path`; `transfer(form3_path, pdf_path, output_path) -> TransferOutcome`.

Use original numeric tokens plus Decimal. A plan contains explicit write operations and review rows. Only the writer mutates the copied package; matching and parsing never write. IDs/field references and errors carry source evidence. All ambiguous or unverified writes are withheld, including document-wide gates. Global failure still permits a review-only draft where a readable XLSX can be safely copied.

## Verification and release limits

Automate both layouts through the same public service; mutation variants cover source identity/type/units/nominal/tolerance/value, duplicates and malformed content. Compare unmodified ZIP member payloads and XML subtrees outside permitted edits. Verify no overwrite of inputs/output paths. Record test counts and exact commands in the PR.

Desktop file pickers/open action, visual layout, Excel repair warnings/recalculation/printing, and Windows/macOS parity require explicit manual evidence. Do not claim those checks from headless tests. PR1 is a source-run draft, not a packaged or approved production release.
