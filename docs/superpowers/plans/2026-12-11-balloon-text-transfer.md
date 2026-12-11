# Balloon text and complete coverage implementation plan

> Execute continuously using subagent-driven development, with a final independent whole-branch review.

**Goal:** Add the first uniquely labelled text-result transfers and expose all remaining source/target coverage through the ordinary local importer.

**Architecture:** Keep parser evidence unchanged. A source-inventory/annotation policy module groups exact labels and validates supported printed tokens. The service resolves machine/text ownership before writes and reports complete source/target populations. The existing restricted writer preserves all content, adds source-kind/annotation trace columns and coverage to Review. Desktop/CLI display the same service messages.

**Tech stack:** Existing Python 3.12, pdfplumber, Decimal and narrow OOXML writer; synthetic reportlab/openpyxl fixtures only in tests/tools.

**Spec:** docs/spec.md AC36–AC42, with all earlier global identity, layout and preservation requirements.

## Global constraints

- Commit only synthetic data and authored source/docs. Private sources, outputs, assumptions and expected answers stay outside GitHub.
- No report-order, repeated-instance, PASS broadcast or proprietary font inference. Keep production identity/units gates and exact TEST ONLY scope.
- Printed text is preserved; annotation Tooling is never automatically CMM. All copied text requires validation review.
- Source coverage counts distinct machine records and non-label text payloads exactly once. Existing values are preserved but not falsely marked verified.

## Tasks

- [ ] Record AC36–AC42 and this implementation plan before production edits. Use isolated feature branch based on PR6.
- [ ] Root authors shared synthetic repeat-mode fixture generator and saved-cell normal-entry failing tests for scalar, degree and Ra payloads; include ambiguity and preservation controls.
- [ ] Implementer adds annotation ownership/policy, source inventory and service integration, failing coverage tests first. Extend outcome/metadata and targeted source evidence. Do not change parser extraction or infer metadata from completed answers.
- [ ] Root extends Review columns/coverage display, desktop/CLI checks and README trial workflow; run synthetic fixture journeys and full suite.
- [ ] Independently review full branch for ambiguous ownership, duplicate labels, source/target count inflation, stale/global decisions, false completeness and incorrect method claims. Fix material findings with regressions.
- [ ] Replay and reopen private output; verify new text and previous machine transfers independently. Freeze private evidence and report source/target coverage separately from accuracy.
- [ ] Commit/publish separate draft PR stacked on PR6, verify remote tree equals tested tree, inspect CI and retain earlier drafts.

## Review focus

- Repeated labels across pages and equal-valued payloads must not accidentally authorize one result.
- A machine record and text sharing a balloon must both be held, even when values agree.
- Existing zero/formulas and non-CMM Tooling are preserved without false verification.
- Unsupported/Note-like targets with actual source evidence cannot disappear from denominators.
- Coverage metrics must partition distinct source identities; raw evidence rows are not additional results.

## Decisions

The user approved proceeding with this staged scope. A managed worktree request did not return a workspace; use the clean checkout on a new feature branch. Supporting annotation values is explicit authorization from the user's all-report-data goal. The limited rule preserves reported text and pending validation rather than inventing unprinted nominal, tolerance or method evidence.
