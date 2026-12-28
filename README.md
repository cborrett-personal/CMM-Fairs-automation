# CMM to FAIR transfer

The local importer copies evidence from one or more CMM reports into a new draft of the job's Form 3 workbook. The CMM Review sheet records where each reading came from, which cells it reached and what still needs review. A&M retains review and sign-off. [Specification and numbered acceptance criteria](docs/spec.md)

Supply a Form 3 with the drawing characteristics filled in. The repository includes a blank layout reference and synthetic fixtures. [Blank A&M FAIR workbook](templates/am-fair-form3.xlsx)

The normal workflow works like **Save As**: edit a copy of the supplied workbook package, retaining its layout and drawing-derived information, then save under a new filename. A verified structured CMM result replaces any existing Results entry, including zero or an ordinary formula. CMM Review records the previous entry and the sourced replacement. Existing Tooling stays unchanged; blank Tooling receives CMM when established. Ambiguous, unsafe, source-absent and manual-only existing entries stay for review. Neither input file changes. The strict legacy trials below retain their historical Results-preservation behaviour.

## Install for the synthetic trial

Use Python 3.12 from python.org with Tk support for the desktop window. The headless CLI and tests do not require Tk. These instructions install into a local virtual environment; no Excel installation is needed for processing.

macOS:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Then, on either system:

```sh
python -m pip install --require-hashes -r requirements-dev.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q
python -m am_cmm
```

In the window select `tests/fixtures/form3-candidate.xlsx` and `tests/fixtures/geopak.pdf`, click **Transfer results**, then **Open draft**. The fixture's labelled identities and units provide the context for this run. The window chooses a new `-CMM-draft.xlsx` name beside the input and adds a counter if needed. A TEST ONLY selection or an inherited TEST ONLY draft receives a `-TEST_ONLY-CMM-draft.xlsx` name.

Select multiple PDFs together in **CMM reports**, then click **Transfer results**. No transfer-time questions or settings-file selection are required. The app applies the established baseline rules and a uniquely matching saved rule set, then saves the draft. Identical reports count once. Missing or conflicting information goes to CMM Review; unresolved global identity, units or article checks produce a review-only draft with zero measurement writes.

Previously checked rules are discovered from the private application rule store and applied automatically when the exact reports and Form 3 characteristic evidence match. A renamed workbook or changed Results/Tooling can reuse these rules; changed requirements, identifiers, units or report content cannot silently reuse them. Equivalent saved decisions can have different labels/references. Competing decisions are not merged or selected by file order: Review records SAVED_RULES_AMBIGUOUS, while independently established baseline matches can still transfer. TEST ONLY rules keep their pending-Quality status and output labels.

Newly installed rules also tolerate Excel renumbering equivalent internal styles. The resolved requirement-font definitions, rich-text runs and literal number formats remain part of the check. Changed font/charset, requirement text or unsupported formats still invalidate reuse. Earlier records keep their original strict checks until migrated from verified setup evidence. If a report matches but its Form 3 does not, `SAVED_RULE_FORM_MISMATCH` explains the rejected reuse in the summary and Review.

Newly installed rules also tolerate changes only to the case of characteristic letters: `13a, b` and `13A, B` identify the same targets. Printed labels stay unchanged. Checked report-order decisions for selected groups can be installed as exact bindings while other repeated groups remain unresolved; they do not enable a workbook-wide ordering convention.

Pairing, absent millimetres, scalar magnitude, reporting slots, control source columns and feature assignments are used only where established by the selected rule set or baseline policy. Counts alone do not identify physical features. A printed FAIR serial can select its corresponding article from a multi-report package; otherwise multiple possible articles remain unresolved. Printed identity/unit conflicts and malformed reports still block measurement writes. Review-only drafts save automatically. The summary and CMM Review show the applied rule reference, source evidence, remaining holds and validation obligations.

The local rule store is under `~/Library/Application Support/AM CMM to FAIR/rules` on macOS, `%LOCALAPPDATA%/AM CMM to FAIR/rules` on Windows, or the user's XDG data directory on Linux. `AM_CMM_DECISION_STORE` can select a private installation directory. A fresh installation contains no customer-specific mappings. Engineering setup can install already-checked rules with `am_cmm.guided.register_local_rule`; inspectors do not select or edit JSON files. Approvals remain scoped to their source evidence; the app does not learn new measurement conventions from a completed FAIR. Private rules and source transcriptions stay outside this repository. The callback-based engineering controller remains available for compatibility. Advanced CLI options below remain available for engineering and automated use.

## Try the same service without a window

```sh
python tools/generate_fixtures.py
python -m am_cmm transfer --form3 tests/fixtures/form3-candidate.xlsx --report tests/fixtures/geopak.pdf --output output/draft-candidate.xlsx
python -m am_cmm transfer --form3 tests/fixtures/form3-v512.xlsx --report tests/fixtures/geopak.pdf --report tests/fixtures/geopak.pdf --output output/draft-v512.xlsx
```

The second transfer repeats the PDF to demonstrate content deduplication. Open either draft and check the first Results cell (`G17` or `F17`) for `10.0042`. The next Results cell contains the two directly associated readings, `5.0040` and `5.0060`, on separate lines in printed order. The next three Results cells become text `25.0600`, `0.0500` and `1.0000`, replacing the old text, zero and blank-display formula. CMM Review traces each reading and replacement. Repeated measurements can fill suffixed rows when an explicit mapping or confirmed reporting-slot convention establishes the assignment.

When one bubble/Dim parent has exactly one reading and several compatible lettered FAIR rows, the normal importer repeats that reading across the group automatically. For example, one synthetic `#BUB_30` chamfer token `0.82 X 30°` fills both 30a and 30B in full. Manual readings without method evidence leave Tooling blank; structured machine readings use CMM in blank Tooling. CMM Review records `SHARED_PARENT_READING`, with each destination pointing to the same original source. Two or more readings retain the existing individual-assignment rules, even if their values are equal. Explicit individual suffixes/bindings, incompatible types, conflicting selected fields and printed PASS-quantity conflicts are not expanded by this rule. Target occurrences and unique source counts remain separate.

Unnumbered full-width/merged numeric entries can also continue the characteristic sequence between two explicit numbered CMM contexts. The entire gap must have the exact number of readings, consecutive unique bare FAIR targets and compatible supported types. This applies generically to distances, angles, radii and complete chamfer tokens, including page continuations; no job numbers are built in. Existing explicit associations take priority. Count/type conflicts, ambiguous targets and unbounded edges remain in Review. `NUMBERED_CONTINUATION` records both boundaries and each original page/visual line without inventing a printed Dim/Line or Actual column. Where structured machine entries establish both boundaries, blank Tooling receives CMM under the confirmed continuation convention, flagged `METHOD_FROM_CMM_CONTINUATION_CONTEXT`; unrelated manual entries retain their existing method rules.

Repeat `--report` for each PDF. With no engineering options, the CLI uses the same automatic controller and private rule store as the window. Supplying `--options` or an explicit package flag instead uses the explicit engineering path. Use `--article` to select a serial, `--confirm-pairing` for inspected combinations with missing identity and `--units-mm` for absent units. The convention flags are `--reporting-slots` and `--scalar-magnitude`. Use `--test-only` for experimental drafts and `--decision-reference` to record a decision reference. With `--options FILE`, explicit flags override their corresponding JSON values and omitted flags preserve them. Keep real inputs, profiles and generated drafts private.

Provide a new output path on a local filesystem that supports hard links, such as APFS or NTFS. Exit code 0 means the importer saved a draft and may include held measurements or pending validation. Exit code 2 indicates a blocked transfer or an input/output error. If the workbook can safely be copied, the blocked run saves a draft with zero measurement writes and the reasons in CMM Review.

Coverage distinguishes target rows, Result cells, selected readings and unique sources, with a separate count of replaced Results. Review includes partial targets, retained unverified entries, held and source-absent targets, orphan sources, other articles and validation still pending.

## Raster MEAS reports

Use the same transfer command or desktop options file for supported raster MEAS PDFs. The importer inventories the native blocks and shows held readings in CMM Review. It saves the crops in a folder named `<draft-stem>-sources` beside the draft. Keep the folder with the workbook so the relative crop locations remain usable. Local OCR, when available, provides candidates for review.

To use source-reviewed readings, add a `raster_evidence` array to the transfer options JSON. Each entry needs `report_sha256`, `transcription_path`, `transcription_sha256` and a review `reference`. Use a version 1 transcription of the native source crops and exact 64-digit lowercase SHA-256 fingerprints. The loader resolves a relative transcription path from the options file. The writer checks both files again before publishing. These drafts have a TEST ONLY review banner and a TEST ONLY filename marker. [Transcription format](src/am_cmm/image_report.py)

Add a separate approved `bindings` entry for each destination. Each source selector needs the report SHA-256, `kind` set to `machine`, the one-based `source_index` from CMM Review, `column` set to `MEAS`, the printed `source_component` and a compatible `role`. For example, use component `D` and role `diameter` for a Diameter row, or component `Z` and role `length` for Distance. Select `transform` of `magnitude` on a length binding only when the reporting convention calls for it. The review retains the signed source spelling, printed unit and separate validation results for each selection.

An `M` component needs a reviewed feature label that establishes its role. A PC-DMIS Distance or Width label such as `DIST3` supports an explicit Distance or Width binding. A supported control code such as `FCPERP` supports its corresponding control role. The writer verifies the delivered crop files before publishing the workbook and keeps existing evidence folders intact.

For a confirmed target that reports several native components in one Result cell, set `component_layout` to `true` on its approved binding. List the verified MEAS selectors in the required order with each component's own role. At least one component must match the target's primary characteristic. The importer writes the separate readings on consecutive lines only when every selector is valid and flags compound requirement validation as pending.

Keep unconfirmed associations in `proposed_bindings` and describe any requested arithmetic or unresolved geometry in `proposal_note`. A proposal keeps the target pending until there is an approved binding. For complementary reports with different printed serials, record an explicit `report_articles` alias and select that article. Review keeps each report's original serial.

Set `transform` to `unresolved` when a proposed calculation has no supported transform. The source and requested calculation stay visible in review and the Result stays held under that selector.

Profile Results require an established evaluated control value. Existing `profile_points` and `profile_offset` bindings retain their complete supporting evidence and mapping in CMM Review; they no longer write offsets or point lists into final Profile Results. The importer does not infer profile calculations from a report brand or double an evaluated result.

GD&T coordinate Actuals are held while independent valid measurements continue. Established Position/Concentricity source-column conventions can select a printed evaluated Deviation/Error, with legacy conflicts visible. Numeric pitch diameter is supported only when explicitly labelled; Ra/Rz tokens retain their parameter and precision. Bonus/material-condition and composite-frame issues remain visible in Review, with pre-filled fields 7/8 and existing rows preserved. [Supplied-rule reconciliation and remaining decisions](docs/rule-reconciliation.md)

## Strict legacy profile and synthetic trials

The following trials document the historical single-report rules. Use `--legacy-strict` to reproduce them. The `--quality-decision` option also selects this profile for compatibility with exact-input legacy records.

```sh
python -m am_cmm transfer --legacy-strict --form3 tests/fixtures/form3-candidate.xlsx --report tests/fixtures/geopak.pdf --output output/legacy-draft-candidate.xlsx
python -m am_cmm transfer --legacy-strict --form3 tests/fixtures/form3-v512.xlsx --report tests/fixtures/geopak.pdf --output output/legacy-draft-v512.xlsx
```

Expected results:

| Input | Transferred Results / Tooling | Ambiguous Results / Tooling |
| --- | --- | --- |
| Candidate: `AS9102 Form 3` | G17 text `10.0042` / J17 `CMM` | G18 / J18 blank |
| v5.12-like: `Sheet1` | F17 text `10.0042` / I17 `CMM` | F18 / I18 blank |

Each draft retains text `25.0500`, numeric zero and the blank-display formula in the next three Results cells. CMM Review lists both Char 13 readings (5.0040, 5.0060; CMM Lines 110 and 120), the preserved entries and the one transferred reading with report hash, PDF page 1, CMM Line 100, visual lines 7–8 and Actual source column. Neither input file changes.

The strict profile's CLI and workbook summaries count unresolved Form 3 targets separately from unmatched CMM readings. A target is unresolved when it is neither transferred nor preserved as an existing result. A source reading is unmatched when it has neither an individual Form 3 target nor a possible suffixed parent group. The two Char 13 candidates belong to one unresolved target and are not counted again as unmatched. A report-only Dim 999 is reported with its value and source location even if all workbook targets are already accounted for. Parent-group source readings have a separate count and `INSTANCE_MAPPING_UNVERIFIED` status, with candidate target keys but no assigned destination.

## Strict profile scope

- Discover the unique Form 3 worksheet and column/merged anchors using numbered headings. Sheet name and coordinates are not trusted. Neither synthetic layout represents a confirmed current A&M master.
- Match explicit Dim No. to Char No. Numeric Char No. values use General or `0` display format. PR1 withholds all measurement writes for a Char No. formula that could hide a duplicate key; it preserves and identifies that formula. This differs from a supported header identity reference or an existing Result formula. Validated Diameter pairs and supported Distance pairs transfer from Actual with printed precision retained, after millimetre, nominal and tolerance checks.
- Duplicate readings, conflicting types/specifications, missing Actual and unsupported conventions stay blank with reasons. Report order never resolves a match.
- Conflicting document identity or malformed/incomplete measurement content blocks all measurement writes. A verified out-of-tolerance value still transfers and is flagged.
- Require a common explicitly labelled drawing or part identifier. Discover labels and local value cells only above the validated Form 3 characteristic headings; body/footer labels cannot supply header identity. Header values can follow explicit simple cell references, including references to another worksheet. Each PDF measurement page must share a drawing or part identifier directly or through another page. Missing revision or serial warns. Ambiguous or unverified workbook identity values block transfer. Real-job identity policy needs Quality confirmation.
- Unit consistency is checked across all explicitly labelled unit values on the Form 3 worksheet, including its body and footer. Restricting identity discovery to the header does not hide a conflicting unit declaration elsewhere.
- Recognize the original synthetic layout and the English GEOPAK repeat-mode first/continuation layout. Preserve source page/program line and printed tokens. Known decorative outer gutters are separate from critical measurement columns; images over critical text block writes. Typed balloon-labelled readings and PASS notes are review annotations, never machine Actuals. A typed reading on the same balloon makes a candidate review-only. Handwriting/OCR remain unsupported.
- Preserve existing content and original ZIP parts through narrow OOXML edits. Existing output paths, signed/encrypted/macro-enabled and unsupported workbooks are rejected.

## Fixture provenance and manual checks

PR1 fixtures were generated from scratch by `tools/generate_fixtures.py`. Their image is a synthetic geometric mark; PDF/XLSX metadata uses synthetic authors and identifiers. Regenerate with `python tools/generate_fixtures.py`. The supplied-template demo below seeds invented job details into a disposable template copy. Private source archives, reports and workbooks are not included.

Automated checks exercise the public transfer service and real synthetic PDF/XLSX files, plus the CLI. The CI matrix runs Python 3.12 on Windows and macOS. A passing headless test does not verify desktop appearance or Excel behaviour.

Before a real pilot, manually verify on both operating systems: file pickers, Transfer/Open draft, long paths, desktop progress/errors, Excel opening without a repair warning, formula recalculation, visual/print fidelity and source-column conventions. PR1 provides no packaged installer and performs no completed-job pilot.

## Supplied-template proof: AC12–AC15

The public template is a layout reference with blank requirements and results. The inspector supplies the completed characteristic requirements in their own job workbook. The importer always copies that job workbook; it does not replace it with a new template.

Generate a disposable template copy with invented job details and a two-page synthetic report, then run the strict legacy importer:

```sh
python tools/generate_template_demo.py --output-dir output/template-demo
python -m am_cmm transfer --legacy-strict --form3 output/template-demo/seeded-job.xlsx --report output/template-demo/report.pdf --output output/template-demo/draft.xlsx
python tools/generate_template_demo.py --output-dir output/template-changed --actual 10.0064
python -m am_cmm transfer --legacy-strict --form3 output/template-demo/seeded-job.xlsx --report output/template-changed/report.pdf --output output/template-changed/draft.xlsx
```

Reopen the saved drafts: Results G17 changes from text `10.0042` to `10.0064`; G30 is `8.0020`, G43 is `12.0101` (flagged out of tolerance), and their Tooling cells J17/J30/J43 contain `CMM`. The two candidates for the ambiguous diameter leave G44/J44 blank. All three eligible diameters are processed by the same rule. The later group-PASS policy also copies the fixture’s one printed PASS to Char 13A–D (G46:G49), with N/A inspection placeholders and yellow review highlighting: seven new Results in total. Other uncovered rows remain unfilled with reasons. The tests verify input hashes and unchanged workbook parts, not just review-sheet entries.

### Quality decisions and blocked replay

A non-applicable FAIR serial paired with a numbered report serial needs an explicit same-article decision. Unprinted dimensional units need an explicit millimetre decision covering the workbook/report. The importer never infers either. Without them it saves a review-only workbook, retaining locally verified candidates and source references. This is a blocked replay, not successful real-job transfer.

An already documented decision can be supplied through `--quality-decision path/to/private-decision.json`. The JSON contains `workbook_sha256`, `report_sha256`, `reference`, and optional `dimensional_units: "mm"` and `serial_pair: ["N/A", "SYN-ARTICLE-7"]` (synthetic example). Both fingerprints must match the exact inputs, including any Results-cleared working copy. A decision cannot override printed unit conflicts, different primary identifiers, ordinary serial conflicts, malformed parsing or ambiguous measurements. The reference and applied exceptions are recorded in CMM Review. Keep all real decision records and replay observations outside this repository.

## Single-distance proof: AC16–AC19

```sh
python tools/generate_distance_demo.py --output-dir output/distance-demo
python -m am_cmm transfer --legacy-strict --form3 output/distance-demo/distance-candidate.xlsx --report output/distance-demo/distance.pdf --output output/distance-demo/draft.xlsx
```

The synthetic candidate journey keeps the original diameter in G17/J17 and adds Char 45's Actual `6.4148` as text in G22 with CMM in J22. The two Char 46 candidates leave G23/J23 blank. Existing text, zero and blank-display formula entries remain unchanged. See CMM Review for each source page, CMM line, Actual value and resolved destination. Generate a second directory with `--actual 6.4210` and rerun against the same source workbook to verify that the saved result follows the changed Actual.

The default Distance rule supports generic Distance or a single X/Y/Z axis. Axis-specific workbook types require that exact source axis. A strictly positive nominal must match without sign conversion, Actual must have no minus sign, and the printed Deviation must equal Actual minus nominal exactly. Missing/inconsistent/rounded Deviation, negative zero, negative nominal/Actual, compound requirements and repeated readings stay in review. This sign check applies to Distance, Radius and nominal-only Diameter. Fully toleranced Diameter retains its established eligibility rule. The default scalar rule never takes a value from Error. Explicit TEST ONLY exceptions are described below.

## Nominal-only measurements

An exact plain nominal can transfer after the normal identity, units, ownership, type and sign checks even when the FAIR row contains no tolerance. Such writes have status `TRANSFERRED_REVIEW_REQUIRED` and reason `TOLERANCE_NOT_VERIFIED` in CMM Review. They receive no FAIR conformity verdict. Explicit or malformed tolerance expressions never fall back to this rule. Written values requiring tolerance review are counted separately from unwritten targets.

Try synthetic inputs with `python tools/generate_nominal_demo.py --output-dir output/nominal-demo`, then:

```sh
python -m am_cmm transfer --legacy-strict --form3 output/nominal-demo/nominal-candidate.xlsx --report output/nominal-demo/nominal.pdf --output output/nominal-demo/draft.xlsx
```

The candidate draft saves G17=`10.0042` and G22=`6.4148` as text, with CMM in J17/J22 and two outstanding tolerance-review obligations. The two repeated characteristics remain blank; existing entries remain unchanged. The v5.12-like input uses F17/F22 and I17/I22. Generate another directory using `--actual 6.4210` to prove the saved value follows its source.

## Explicit scalar evidence

Scalar `Radius` reports can match a FAIR `Radius`/`Radii` designator with a complete positive `R` requirement, using the same nominal/sign and tolerance-review rules. Limits, spherical radii, multiplicities and notes are not silently reduced to a number.

Distinct printed Dim records may legitimately reuse a geometric element. Ambiguity checks operate within a Dim, and every record must still resolve to one destination. A suffixed target can associate using an exact complete element name plus matching numeric Dim base; source order, numeric suffixes and matching counts never establish A/B identity. CMM Review retains the original source index, Dim and element name.

For literal General-format numeric requirements only, a serialization artifact may be canonicalized by truncating to 15 significant decimal digits toward zero **only when the raw and canonical values have the identical finite normal binary64 representation**. Raw and canonical tokens and the rule remain in Review; input cells, identifiers, text requirements and printed CMM values are never rounded. Material precision differences and unverified formats remain unresolved. This bounded importer policy is informed by [Microsoft's Excel precision documentation](https://support.microsoft.com/en-us/excel/change-formula-recalculation-iteration-or-precision-in-excel); it does not enable workbook-wide precision-as-displayed.

## Grouped review and TEST ONLY replays: AC30–AC35

The strict legacy profile applies the verified scalar rules. A readable Distance requirement ending in `ALONG THE GROOVE` retains its complete text, including line breaks. A unique numbered measurement can copy with feature-scope validation pending; explicit matching groove wording verifies scope, and conflicting/negated wording withholds it. Unresolved equal-spacing relationships and undecoded IMS symbols remain in review.

For a historical experiment awaiting Quality confirmation, an exact-input JSON record may explicitly set `purpose: "test-only"`. Optional reporting fields are:

```json
{
  "distance_reporting": "magnitude",
  "form_result_fallbacks": ["parallelism", "perpendicularity"],
  "historical_metric_columns": {"position": "Deviation", "concentricity": "Deviation"},
  "reference_nominals": true
}
```

These are additions to the required input hashes and reference, not a complete record. Each field is opt-in. Magnitude verifies the original signed arithmetic and reverses asymmetric tolerance bounds; other scalar families retain their sign rules. Form fallback requires a scalar record and selects Actual, otherwise Deviation, otherwise Error. Historical Position/Concentricity selects the printed Deviation and retains original axis/component evidence, with a legacy-conflict warning where applicable. Complete parenthesized nominals retain REFERENCE status. None of these test-only rules approves the FAIR or supplies missing instance identity. Unknown geometric requirement validation remains pending, without a conformity verdict.

The strict legacy importer rejects stale hashes in a decision record. Production `quality` records cannot enable these unapproved reporting conventions. TEST ONLY labels persist when an experimental draft is reimported, without inheriting permission to apply its old reporting rules. Summaries distinguish total transfers, transfers requiring tolerance/other validation, unresolved targets, group-associated source readings and true unmatched readings. Review retains raw selected column/value, signed source data, requirement/font provenance and the source-to-destination trace.

Run the saved-cell regression journeys, including real generated PDF component evidence, with:

```sh
python -m pytest -q tests/test_reporting_conventions.py tests/test_decision_records.py tests/test_decision_workflow.py
```

Desktop selectors, Excel opening/recalculation/printing and operator review still need the manual Windows/macOS checks above. No completed-job pilot or production convention approval is claimed.

## Balloon-text trial: AC36–AC42

A single exact numeric balloon label with one supported payload can now copy its printed result into the unique Form 3 row. Supported text is a fixed decimal for explicit Distance/Diameter/Radius/Radii, a decimal with `°` for Angle, or a decimal with `Ra` for Surface/Surface Finish/Surface Roughness. The entire token is saved as text. It has status `TRANSFERRED_REVIEW_REQUIRED`, with independent requirement, unit and conformity assessment pending. This is a reported-value copy; the annotation supplies no machine nominal or tolerance.

Blank Tooling stays blank and is flagged `TOOLING_NOT_VERIFIED`; existing methods/formulas stay unchanged. Machine-record transfers retain their existing tooling rules. Repeated labels/payloads, unverified individual parent-to-letter assignments, competing machine/text evidence and negative signs remain in review. The later explicit group-PASS policy and complete chamfer rule are described below. Annotation-backed exceptions show the available text source and candidate rows instead of implying that the PDF has no reading.

From the repository root, generate synthetic inputs and run the same importer:

```sh
python -m tools.generate_balloon_text_demo --output-dir output/balloon-demo
python -m am_cmm transfer --legacy-strict --form3 output/balloon-demo/balloon-candidate.xlsx --report output/balloon-demo/balloon-report.pdf --output output/balloon-demo/draft-candidate.xlsx
python -m am_cmm transfer --legacy-strict --form3 output/balloon-demo/balloon-v512.xlsx --report output/balloon-demo/balloon-report.pdf --output output/balloon-demo/draft-v512.xlsx
```

These invented, explicitly unit-labelled inputs need no decision record.

| Check | Candidate Results / Tooling | v5.12-like Results / Tooling |
| --- | --- | --- |
| Existing machine rule | G17 `10.0042` / J17 `CMM` | F17 `10.0042` / I17 `CMM` |
| Decimal text | G22 `6.4148` / J22 blank | F22 `6.4148` / I22 blank |
| Angle text | G23 `25°` / J23 blank | F23 `25°` / I23 blank |
| Roughness text | G24 `0.6430Ra` / J24 blank | F24 `0.6430Ra` / I24 blank |
| Existing method preserved | G29 `2.0030` / J29 `Shadowgraph` | F29 `2.0030` / I29 `Shadowgraph` |
| Radius / diameter text | G34 `0.3850`, G35 `4.0010`; Tooling blank | F34 `0.3850`, F35 `4.0010`; Tooling blank |

Repeated instances and machine/text collisions stay blank. Numeric zero and the blank-display formula in rows 27/28 remain intact. CMM Review includes source kind, original annotation index, balloon label, page/visual lines, printed text and the discovered destination; it invents no CMM program line or Actual column.

The demo reports **8 copied source items out of 20**, with **18 measurement targets: 8 newly written, 5 existing populated and 5 blank**; one note row is identified separately. Coverage remains **INCOMPLETE**. Retained existing values are unverified, not new transfers. Coverage counts source identities once even when multiple evidence rows refer to them. Quality/validation obligations remain separate from coverage status.

Generate a second directory with `--actual 6.4210` and rerun against the original synthetic workbook; the saved G22/F22 follows the changed PDF token. Run `python -m pytest -q tests/test_balloon_text_transfer.py tests/test_annotation_policy.py tests/test_source_coverage.py` for saved-cell, ambiguity, blocker and count checks, then `python -m pytest -q` for the whole suite.

## Explicit instance-mapping trial: AC43–AC49

Repeated parent balloons can now reach lettered rows when an exact-input decision record documents their meaning. Without a rule they retain the existing review behavior. Pass the optional JSON record as `--quality-decision`. It is tied to both input hashes.

Two policies are available. `explicit` / `physical-locations` binds each machine target to its exact printed element number, complete element name and characteristic, or binds a text target to a PDF page and visual line. `report-order` / `result-slots` explicitly authorizes contiguous A…N slots in printed PDF page/visual-line order. Program line numbers, parser order and measured values never establish that order. Every rule needs a documented reference. A `quality` record asserts documented approval; an experimental `test-only` record labels the output TEST ONLY. No private instance convention is enabled by this synthetic demonstration.

```mermaid
flowchart LR
  S[Repeated source group] --> M[Exact-input instance rule]
  M --> V[Existing measurement checks]
  V --> W[Draft Results and review trace]
  M -->|Missing or invalid rule| R[Group stays for review]
  V -->|Unverified measurement| R
```

Generate the invented two-page report, both workbook layouts and their complete JSON records, then use the strict legacy importer:

```sh
python -m tools.generate_instance_mapping_demo --output-dir output/instance-demo
python -m am_cmm transfer --legacy-strict --form3 output/instance-demo/instance-candidate.xlsx --report output/instance-demo/report.pdf --quality-decision output/instance-demo/mapping-candidate.json --output output/instance-demo/TEST_ONLY-draft-candidate.xlsx
python -m am_cmm transfer --legacy-strict --form3 output/instance-demo/instance-v512.xlsx --report output/instance-demo/report.pdf --quality-decision output/instance-demo/mapping-v512.json --output output/instance-demo/TEST_ONLY-draft-v512.xlsx
```

Open the saved drafts in Excel and check:

| Characteristic | Candidate Results / Tooling | v5.12-like Results / Tooling | Evidence |
| --- | --- | --- | --- |
| 12 | G17 `10.0042` / J17 `CMM` | F17 `10.0042` / I17 `CMM` | Existing diameter rule |
| 281A | G18 `7.0021` / J18 `CMM` | F18 `7.0021` / I18 `CMM` | Explicit left feature; printed second |
| 281B | G22 `7.0062` / J22 `CMM` | F22 `7.0062` / I22 `CMM` | Explicit right feature; printed first |
| 282A | G23 `2.0060` / J23 blank | F23 `2.0060` / I23 blank | First documented text slot |
| 282B | G24 `2.0040` / J24 blank | F24 `2.0040` / I24 blank | Second documented text slot |
| 283 | G25 `1.0020` / J25 `CMM` | F25 `1.0020` / I25 `CMM` | Unrelated distance rule |

All six source items copy; text results retain pending requirement/unit/conformity validation and no inferred Tooling. Three existing entries, including zero and a formula, remain untouched. Coverage is still INCOMPLETE because those populated entries have not been independently verified. CMM Review adds Instance mapping, Mapping parent and Mapping reference alongside each source/destination trace.

The generated JSON shows the full schema. `instance_mappings` is a list of rules with `parent`, `source_kind`, `policy`, `suffix_semantics`, `targets`, `reference` and, for explicit rules, `bindings`. Machine bindings use `target`, `element_no`, `element_name`, `characteristic`; text bindings use `target`, `pdf_page`, `visual_line`. Entire source and target groups must be covered exactly once. Count mismatches, missing selectors, competing source kinds, duplicate destinations and contradictions with printed complete instance names hold the affected group; unrelated groups can still transfer. No broadcast is supported. Input-specific text positions require fresh confirmation for a changed report.

Run without `--quality-decision` to confirm only the two unrelated unsuffixed machine results transfer. Run `python -m pytest -q tests/test_instance_rules.py tests/test_instance_mapping_transfer.py` for saved-cell, changed-source, mapping corruption and blocker checks, then `python -m pytest -q` for the full suite. Excel display, printing, recalculation and desktop picker checks remain manual. A&M must still confirm whether its suffixes mean fixed physical locations or result slots before this capability is applied to that job.

## Readable qualifiers and chamfer text: AC50–AC55

Diameter requirements accept `ø` alongside `Ø` and `⌀`. Diameter and Radius/Radii machine requirements can end in one standalone uppercase `TYP`. The complete nominal/tolerance must still match; the qualifier and original requirement remain in CMM Review. `TYP` supplies no tolerance or instance identity, and unsupported notes still require review. Distance grammar is unchanged.

Explicitly matched Chamfer text can copy a complete positive length and angle token such as `1.47 X 60°`. `X`, `x` and `×` separators are recognised; both components must be positive fixed decimals and the angle must be below 180°. Results retain the entire printed token. Requirement/conformity validation remains pending, existing Tooling is preserved and blank Tooling stays blank. This does not split or broadcast compound measurements.

Generate invented inputs and run the strict legacy importer:

```sh
python -m tools.generate_typ_chamfer_demo --output-dir output/qualifier-demo
python -m am_cmm transfer --legacy-strict --form3 output/qualifier-demo/qualifier-candidate.xlsx --report output/qualifier-demo/report.pdf --quality-decision output/qualifier-demo/decision-candidate.json --output output/qualifier-demo/TEST_ONLY-draft-candidate.xlsx
python -m am_cmm transfer --legacy-strict --form3 output/qualifier-demo/qualifier-v512.xlsx --report output/qualifier-demo/report.pdf --quality-decision output/qualifier-demo/decision-v512.json --output output/qualifier-demo/TEST_ONLY-draft-v512.xlsx
```

| Check | Candidate Results / Tooling | v5.12-like Results / Tooling |
| --- | --- | --- |
| Lowercase diameter + TYP, 301A–D | G22:G25 `6.7142`, `6.7098`, `6.7226`, `6.7003`; J22:J25 `CMM` | F22:F25 same values; I22:I25 `CMM` |
| Existing IMS diameter alias + TYP, 302A–B | G26:G27 `19.2670`, `19.2280`; J26:J27 `CMM` | F26:F27 same values; I26:I27 `CMM` |
| Radius nominal + TYP, 303A–B | G28:G29 `2.7916`, `2.8053`; J28:J29 `CMM` | F28:F29 same values; I28:I29 `CMM` |
| Complete chamfer text, 304A–B | G30:G31 `1.47 X 60°`, `1.53 X 60°`; J30:J31 blank | F30:F31 same tokens; I30:I31 blank |

The saved drafts have 11 new Results: these ten plus the existing verified synthetic diameter at row 17. The unresolved repeated Dim 13 at row 18 stays blank; existing entries at rows 19–21, including numeric zero and a formula, stay intact. The two Radius rows retain `TOLERANCE_NOT_VERIFIED`. Coverage remains INCOMPLETE (11 of 13 source items copied, with existing populated targets unverified).

Generate a different directory with `--actual 6.7191 --chamfer '1.49 x 59.8°'` and rerun to see saved G22/F22 and G30/F30 follow the changed source. Use `python -m pytest -q tests/test_typ_chamfer_transfer.py tests/test_scalar_typ_policy.py tests/test_annotation_policy.py` for focused checks and `python -m pytest -q` for the full suite. Desktop/Excel rendering and printing still need manual verification. This project uses no Linear tickets.


### Reported PASS for a complete balloon group

A unique printed `#BUB_n` followed by one literal `PASS`, with no competing machine record, can fill the complete verified FAIR group. This reports the source verdict; it does not infer a new acceptance decision. Numeric and chamfer readings still require individual ownership. Existing accountability fields 5–8 are inputs and never change.

For each new PASS, blank inspection fields 10 Tooling, 11 Nonconformance Number and 12 Additional/Comments receive `N/A` where their headings and cells are uniquely validated. Existing methods, notes, zero and formulas remain unchanged. The new PASS and associated literal/new N/A cells are light yellow for engineer review. CMM Review retains the shared source, complete group, page/visual lines, destinations and `ENGINEER_REVIEW_REQUIRED`. N/A is a placeholder, not a verified method or sign-off.

Try both synthetic layouts through the strict legacy importer:

```sh
python -m tools.generate_group_pass_demo --output-dir /tmp/cmm-group-pass-demo
python -m am_cmm transfer --legacy-strict --form3 /tmp/cmm-group-pass-demo/group-pass-candidate.xlsx --report /tmp/cmm-group-pass-demo/report.pdf --output /tmp/cmm-group-pass-demo/candidate-draft.xlsx
python -m am_cmm transfer --legacy-strict --form3 /tmp/cmm-group-pass-demo/group-pass-v512.xlsx --report /tmp/cmm-group-pass-demo/report.pdf --output /tmp/cmm-group-pass-demo/v512-draft.xlsx
```

| Saved inspection fields | Candidate | v5.12-like |
| --- | --- | --- |
| Existing diameter journey | G17 `10.0042`, J17 `CMM` | F17 `10.0042`, I17 `CMM` |
| Group 401A–C and 402A–B | G22:G26 `PASS` | F22:F26 `PASS` |
| Blank Tooling placeholders | J22/J23/J25/J26 `N/A` | I22/I23/I25/I26 `N/A` |
| Existing method preserved | J24 `Thread gauge` | I24 `Thread gauge` |
| Blank nonconformance/comments | M22/M25 and N22/N25 `N/A` | L22/L25 and M22/M25 `N/A` |
| Unresolved shared chamfer and UNABLE groups | G27:G30 blank | F27:F30 blank |

Reopen the drafts to inspect the yellow merged ranges and the retained note, zero and formula. The summary distinguishes **6 new target Results** from **3 copied source items out of 8** (one machine Actual and two shared verdicts). Five targets remain blank, three existing Results remain preserved/unverified and one source has no target. Coverage remains INCOMPLETE. CMM Review gives the held sources and review obligations.

Focused verification: `python -m pytest -q tests/test_group_pass_policy.py tests/test_group_pass_writer.py tests/test_group_pass_transfer.py`. Full verification: `python -m pytest -q`. Excel display, printing and the engineer's interpretation of PASS scope/N/A still need manual verification. This project uses no Linear tickets.

Unnumbered numeric continuations may also end in an explicit `UNABLE TO CHECK BUB …` range. The importer maps the compatible preceding values in printed order. An unstated target before that range stays blank and is highlighted, with `CONTINUATION_READING_MISSING` and boundary/range evidence in CMM Review. The range is never expanded. Ra/Rz tokens remain variable readings; their parameter alone does not establish Tooling. Run `python -m pytest -q tests/test_partial_continuation.py tests/test_numbered_continuation.py` for synthetic saved-cell examples in both layouts.

PCD Results follow the matched CMM feature's meaning. An explicitly named pitch-circle Diameter copies Actual directly. An explicitly defined pitch-circle Radius, or a source-specific reviewed radius mapping, uses the dedicated `pcd_radius_to_diameter` transform. Position X/Y requires a reviewed mapping with `mapping_evidence`; half-nominal coincidence is insufficient. A unique named PCD Diameter takes precedence over a derived radius for the same bare characteristic. Competing PCD features, unrelated holes, uncertain signs and unreviewed coordinates stay in CMM Review. The Review sheet records the source Actual, exact decimal result, conversion factor and definition/mapping evidence. FAIR requirements and unrelated conversions are preserved.

Synthetic saved-cell examples: `python -m pytest -q tests/test_pcd_policy.py`. Approved mappings can be registered using the existing private rule setup API and reused automatically; this change does not approve or rewrite existing job decisions.

A single supporting Profile offset may be copied as a positive magnitude only in TEST ONLY mode through an explicit `profile_offset` / `magnitude` source binding with inspector `mapping_evidence`. The source must be a zero-nominal scalar Distance Actual. This exception retains signed evidence, highlights the copied Result and records `PROFILE_EVALUATION_PENDING`; it does not establish a final Profile evaluation or conformity. Unevidenced/production/multiple-source and supporting-point cases remain held. Synthetic saved-cell checks: `python -m pytest -q tests/test_reviewed_profile_offsets.py`.

Repeated features also work on new reports without a saved job mapping: a complete, compatible `FEATURE_1` through `FEATURE_N` sequence in printed order maps to the corresponding FAIR A..Nth suffix group. Mixed-case labels, inherited merged requirement/type cells, dynamic headings and shared CMM Tooling are supported. Missing/conflicting identifiers, counts, types, nominal/tolerance/quantity or unsafe destinations stay in Review. See [rules for new reports](docs/rule-portability.md) and run `python -m pytest -q tests/test_numbered_feature_instances.py` for synthetic saved-cell examples. Reviewed source-meaning decisions retain priority; instance numbering does not authorize a new PCD or Profile conversion.
