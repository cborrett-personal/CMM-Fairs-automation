# Reported group PASS and engineer review implementation plan

> **For agentic workers:** Use subagent-driven development, test-first component work and an independent final branch review.

**Goal:** Copy a reported balloon-group PASS to the corresponding rows, preserve accountability data and show N/A inspection placeholders for engineer review.

**Architecture:** A pure verdict resolver establishes complete shared-source scope. The service emits per-target PASS/placeholder decisions and unique-source coverage. The workbook adapter discovers optional inspection headings; its restricted writer validates group proof and appends fill-only style variants for explicitly highlighted inspection cells.

**Tech stack:** Existing Python 3.12, parser evidence and narrow OOXML writer; no new dependencies.

**Spec:** docs/spec.md AC56–AC62 and existing global/preservation rules.

## Global constraints

- Fields 5–8 stay untouched; only verified Results/inspection destinations are eligible.
- Preserve existing entries and originals. PASS is a reported group verdict; N/A and yellow fill require engineer review, not sign-off.
- No shared numeric/chamfer/other-result copying, inferred individual readings or automatic conformity evaluation.
- No Linear tickets or unrelated organization tracking. Publish synthetic/authored material only; all job data and records remain private.
- Separate branch based on synchronized PR9. Keep all earlier draft PRs open.

## Interfaces

- `workbook.InspectionCell(role, cell, value=None, present=False, issue='')`, frozen. Roles `nonconformance`/`comments` are appended to `Target.inspection_cells: tuple[InspectionCell,...]=()`. `inspection_fields(target)` returns core Tooling plus these optional fields. Discover them only from the validated heading row; unknown/ambiguous/overlapping fields carry an issue and cannot receive N/A/highlights.
- Append `DraftPlan.highlights: tuple[str,...]=()` without changing existing positional fields. Entries identify validated inspection anchors; writer expands only their verified same-row merged ranges. Highlight color is `FFFFF2CC`; clone existing styles and preserve every other style component.
- `verdicts.GroupPass(parent, annotation_index, targets)` frozen; `GroupPassResolution(groups, errors)`, groups keyed by target key. `group_target_keys(form, parent) -> tuple[str,...]` returns the complete verified single/bare or contiguous suffix scope, otherwise empty. `resolve_group_passes(form, report, blocked_parents=())` checks unique raw label/PASS, no machine collision, scope and explicit mapping errors. It never writes values or chooses by numeric answer.
- Plan metadata `group_pass_assignments` is JSON list of exact objects `{'parent':str,'source_index':positive_int,'targets':[keys], 'policy':'reported-group-pass'}`; groups are unique by parent/source and disjoint by targets. Per-target review adds `Group verdict='PASS'` and `Group targets` (comma-separated full keys). Raw annotation rows remain unchanged.
- Writer recognises group writes before normal mapped-text validation; existing one-to-one metadata rules stay unchanged. Any PASS/N/A/highlight write needs full group proof. Group target rows use `TRANSFERRED_REVIEW_REQUIRED`; existing Results use `KEPT_EXISTING` without placeholder/highlight additions.

## Tasks

- [x] Record AC56–62 and interfaces before implementation; verify baseline.
- [x] Policy implementer writes failing pure tests and the bounded group resolver.
- [x] Workbook implementer writes failing adapter/writer tests, adds optional inspection fields, group-proof validation and preserving highlight styles.
- [x] Root authors invented PDF/XLSX normal-entry fixtures/tests, observes RED, integrates group outcomes into service/review/coverage. Add missing optional-destination explanations.
- [ ] Run saved-file journeys, focused and full regressions; independent whole-branch review and regression-backed fixes.
- [x] Private normal-entry full/incremental/baseline/no-record replays; independently verify old values, new PASS/N/A/highlights, scope and preserved input/package data.
- [ ] Publish separate draft on PR9; verify published/tested tree equivalence and inspect CI. Return private workbook and source/target counts.

## Review focus

- Default group verdicts never bypass explicit invalid mappings, ambiguous target keys or competing machine/text data.
- Deleted/corrupt/partial group traces or fake N/A/highlight writes must fail at the writer boundary.
- Auxiliary headings, merged anchors and shared/overlapping destinations cannot cross into accountability or other fields.
- Existing formulas, zero, methods and prior Results keep their value/type; highlight changes only requested fills for new PASS/N/A review context.
- Source verdicts count once with mixed existing/new targets; coverage cannot become complete through duplicate evidence rows.

## Decisions

The user explicitly established group-PASS meaning, inspection-only N/A placeholders and engineer highlighting. Preserve the printed word PASS, use light yellow and limit placeholders to fields 10–12. A single supported qualitative verdict can cover an entire verified group; this is separate from measurement-instance assignment. The new private record will retain all prior exact-input assumptions/links and replace only obsolete PASS-parent count-error placeholders. Other incomplete groups remain unresolved.


## Review corrections and evidence

Independent review reproduced unsafe optional-heading placement, incomplete N/A/highlight plans, overlapping valid single-instance/group ownership and misleading blocked authorization wording. Regression tests observed the failures before the corrections. Optional fields now require numbered inspection order; writer proof requires every safe blank placeholder and the exact highlight set; group proof owns compatible overlapping mappings; blocked review evidence states that authorization failed. Final independent re-review found no remaining defects.

Both normal CLI synthetic layout journeys produce six new Results from three copied source items. Their ambiguous and unsupported groups remain held, and the orphan source remains visible. Private full/incremental/baseline/no-record replays and independent saved-file/preservation audit passed; all private evidence remains outside this repository. Full-suite and CI results are recorded in the PR at delivery.
