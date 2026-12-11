# Single Distance Transfer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transfer every uniquely verified scalar Distance Actual into a copied Form 3 without changing diameter behaviour or guessing reporting signs.

**Architecture:** Keep the existing parser and workbook writer. Add distance-only requirement/type/sign validation to the shared matcher. Use its existing global identity/units authorization and Review records. Private TEST ONLY assumptions remain exact-input records outside GitHub.

**Tech Stack:** Python 3.12, Decimal, existing pdfplumber/OOXML pipeline, pytest, synthetic ReportLab/openpyxl fixtures.

**Spec:** `docs/spec.md`, AC16–AC19.

## Global Constraints

- Source Actual is copied as text with its printed precision; no absolute value/sign flip/Error fallback.
- Existing entries, both inputs and unrelated workbook package parts are preserved.
- One service powers desktop, CLI and tests. No new dependencies or approval/sign-off workflow.
- All job data and acceptance examples published here are synthetic; private records stay outside this checkout.
- This branch starts at PR #2 head `283f39788a0961bd07888bdec7747f8100bf252d` and targets its branch.

## Review Focus

- Generic versus explicit axes: only an identical source axis proves an axis-specific target.
- Negative zero and reversed/rounded Deviation: withhold rather than changing signs.
- Repeated elements/Dim readings and annotations: the distance rule must not bypass existing ambiguity guards.
- Existing zero, formula and non-CMM tooling: never turn preservation into a write.
- Global serial/units/malformed-report conflicts: local distance eligibility must not bypass authorization.

---

### Task 1: Specify and prove the rule RED → GREEN

**Files:** `docs/spec.md`, `src/am_cmm/service.py`, `tests/test_distance_transfer.py`, `tools/generate_distance_demo.py`.

**Interfaces:** Existing `transfer(form3_path, pdf_path, output_path, *, quality_decision=None)` and `Measurement.deviation`; add distance requirement/type/sign helpers within service, without changing writer/parser APIs.

- [x] Update specification before tests/code.
- [x] Add synthetic fixture generator and failing end-to-end journey first. Expect one retained diameter, one new distance, repeated distance blank, existing results unchanged. Run the new test and observe missing distance transfer.
- [x] Implement the minimal Distance path using positive matching nominal, complete tolerance, supported axis pair, scalar Actual and exact printed Deviation consistency. Version the rule; preserve diameter checks.
- [x] Test all Review Focus conditions through normal transfer, both fixture layouts, changed Actual/Deviation and a repeat-mode report. Assert actual saved cells, type, trace, hashes and unchanged ZIP payloads.
- [x] Run focused tests, then full suite. Commit source and synthetic material only.

### Task 2: Private replay and review delivery

**Files:** README/public plan updates only; private replay and evidence outside repository.

**Interfaces:** Unchanged CLI/transfer API and existing private exact-input TEST ONLY assumption record.

- [x] Reopen before/after importer outputs. Compare dynamically discovered result/tooling cells and counts; retain previous diameter evidence.
- [x] Run no-assumption control; confirm zero writes and unchanged original/test input hashes. Keep notice active and all private evidence local.
- [x] Independent branch review; resolve material findings with failing regressions and full-suite verification.
- [ ] Open a new draft PR targeting PR #2, synthetic reproduction command and AC mapping included. Leave existing PRs open; report private output and counts only in chat/local evidence.

## Execution evidence

- Baseline: 191 tests passed on PR #2 before implementation.
- RED: the new synthetic journey expected two transfers but observed one before the matcher changed; the new distance remained blank.
- Focused verification: 71 distance tests passed after implementation/review fixes, using the normal importer for saved-workbook journeys.
- Review fixes: exact distance offset negation and context-independent limit flags, parser-supported fixed decimals, desktop scope text, and a typed-annotation journey. Numeric findings reproduced RED before fixes and passed afterward.
- The private replay and no-assumption control were verified locally; job-specific evidence and outputs are intentionally absent here.
- Final verification: `python -m pytest -q --tb=short` — 262 passed; `git diff --check` passed.
