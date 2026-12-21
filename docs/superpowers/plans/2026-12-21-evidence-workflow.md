# Evidence-driven CMM report packages implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement task-by-task. User has explicitly authorized continuous implementation; no additional plan approval is needed.

**Goal:** Transfer supported sourced measurements through the normal local interface while accounting for all targets and articles.
**Architecture:** Retain the proven OOXML package writer and legacy strict API. Add reporting-group target discovery, complete parser coverage and a package planner with explicit source selections, article/pairing decisions and recomputable writer proof. Desktop/CLI use the package service; image tables use a separate evidence adapter and explicit feature mapping.
**Tech Stack:** Existing Python 3.12/pdfplumber/OOXML; local OCR adapter where available, no external data services.
**Spec:** docs/spec.md AC63–AC78.

## Global Constraints

- Real files, images, measurements, manifests and outputs remain outside GitHub.
- No Linear tickets or unrelated organization integrations.
- No historical workbook answers enter source selection.
- Preserve originals and accountability fields; write new Results/Tooling only with sourced evidence.
- Different articles cannot silently combine; uncertain output/mapping/OCR stays reviewable.
- Keep legacy strict API/regressions; expanded workflow is explicit and powers the application.

## Review Focus

- Article collisions and absent identity require explicit selected scope, tested in task D.
- Suffix inheritance and shared tooling never create hidden duplicate destinations, tested in B/D.
- Lists, partial compounds and reused elements count sources/targets honestly, tested in D.
- Manual bounded gaps/quantities cannot become guessed assignments, tested in D.
- Image MEAS/NOMINAL/sign confusion and reconstructed feature links stay uncertain, tested in C/F.

## Tasks

### A. GEOPAK evidence completeness
Files: src/am_cmm/parser.py; tests/test_geopak_evidence.py; invented fixture generators.
Interface: existing parse_cmm(Path)->ParsedReport and existing Measurement/ReportAnnotation. Preserve record axes and source locations; add optional model evidence only if required, coordinate first.
- [ ] Write failing tests for Formula without element, polar Rzx/Ryz, BUB variants, blank-Dim records, page continuity and no global reused-element rejection.
- [ ] Fix parser minimally; run parser regressions. Privately inventory each text report; never read historical answers to select values.
- [ ] Commit authored/synthetic paths; task review.

### B. Reporting-group workbook discovery
Files: src/am_cmm/workbook.py; tests/test_reporting_group_targets.py.
Interface: read_form3(path, *, reporting_groups=False)->Form3; _discover/_targets accept the same optional mode. Append Form3.reporting_groups=False. Default remains legacy strict. In expanded mode safely resolve suffix-only continuations and inherited merged fields, inventory shared Tooling without automatically authorizing its write. Preserve formula/duplicate/display guards. Do not change writer yet.
- [ ] Failing tests in both layouts: suffix-only B/C, context breaks, leading zeros, merged types/requirements/tooling, shared Results remain blocked, formula-key duplicate.
- [ ] Implement and verify complete target inventories privately without using Results as source evidence.
- [ ] Commit and task review.

### C. Image evidence investigation (private first)
Files: private audit scripts initially; later src/am_cmm/image_report.py and synthetic tests in separate draft.
Interface: document proposed feature/component/MEAS records with crop, bbox, confidence and exact report hash. No historical values as extraction inputs.
- [ ] Inventory all image blocks with local OCR availability; retain source crops.
- [ ] Independently check numeric columns/signs and characterize uncertainty. Reconstructed mappings remain proposals.
- [ ] Implement adapter after stable source model, synthetic MEAS/NOMINAL/sign counterexamples; task review.

### D. Package decisions, selection, planner and writer proof
Files: new packet_models.py, packet.py, packet_writer.py; service.py dispatch; workbook.py appended proof contract; synthetic package tests.
Interface: TransferOptions controls explicit pairing, selected article, units decision, reporting slots, scalar magnitude and scoped source/feature/output mappings. service.transfer(..., options=..., reports sequence) dispatches package workflow; legacy signature remains compatible. PacketOutcome exposes output_path, blocked, coverage, target outcomes and messages. Immutable per-reading selections contain report hash, source index, column/role and explicit transform. Writer recomputes candidate values and authorized cells from evidence/options before calling shared package-writing machinery; metadata is not authorization.
- [ ] Failing normal-entry tests covering AC64/67–74, source variation/reorder, historical-error counterexamples using invented values and corrupt proof.
- [ ] Implement scalar compatibility/form fallback, undecoded validation, ordered lists, explicit slots/maps, partial targets, manual Thread inference and safe shared Tooling.
- [ ] Reopen all saved values/styles, verify source and target counts independently; task review.

### E. Ordinary interface and text-case delivery
Files: desktop.py, __main__.py, README.md; synthetic desktop/CLI tests; private disposable input/expectation/audit scripts outside repo.
- [ ] Multi-file selection/repeated --report, article selection and explicit pairing/units/report-slot controls call same package service. No silent serial merging.
- [ ] Build private expectation inventories from source evidence first; clear only Results/Tooling. Run all text cases and each article, reopen every output then compare historical answers.
- [ ] Account for every target/source and record discrepancies/remaining decisions. Full suite and independent whole-branch review. Publish draft stacked on PR10; no merge.

### F. Image-profile delivery and final reconciliation
- [ ] Add reliable local image extraction to normal package entry; source-feature maps require independent approval.
- [ ] Run image case through normal interface, returning held proposals where mapping/OCR remains unverified; inventory all component rows and source-absent targets.
- [ ] Reconcile the complete private row audit, provide all output links, coverage, genuine questions and manual checks. Draft separate image increment, final review/test gate, leave all merges to user.
