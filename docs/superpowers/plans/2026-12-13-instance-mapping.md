# Repeated-instance mapping implementation plan

> **For agentic workers:** Use subagent-driven development or executing-plans, with test-first behavior and an independent whole-branch review.

**Goal:** Add explicit feature mapping and opt-in printed-order result slots without changing unapproved private assignments.

**Architecture:** A dedicated instances module validates immutable rules and resolves whole source/target groups before the existing service validates measurements. QualityDecision loads rules from the already exact-input-bound record. The service substitutes verified associations, preserves all existing validation gates, and emits mapping trace/coverage errors. The writer cross-checks suffixed annotation writes against resolved assignments and raw source evidence. Existing desktop/CLI record selection is reused.

**Tech stack:** Existing Python 3.12, Decimal, pdfplumber and narrow OOXML writer; no new dependencies.

**Spec:** docs/spec.md AC43–AC49 and all prior identity, layout, preservation and source-convention rules.

## Global constraints

- Commit only authored material and synthetic fixtures. Private examples, profiles, outputs and comparison evidence remain outside GitHub.
- No default report-order, cross-parent, value-based or broadcast assignment. No mapping bypasses a measurement/global check.
- Maintain the current private TEST ONLY assumptions; do not extend them to unconfirmed instances.
- Use a separate draft branch based on PR7. Earlier PRs remain open.

## Tasks

- [x] Record these numbered criteria and interface decisions before production edits.
- [x] Implement rule schema, strict JSON loading and whole-group resolver with failing unit tests first. Resolver owns no workbook mutation and reads no completed answers.
- [x] Root authors synthetic machine/text group PDF/XLSX fixture journeys, observes failures, integrates resolved associations and mapping-error coverage into the normal service.
- [x] Extend review evidence and writer proof for mapped text; reuse existing CLI/desktop decision path. Document the synthetic trial and approval scope.
- [x] Run focused and full regressions; independently review the complete branch and fix material findings with regression tests.
- [x] Replay/reopen the private no-new-policy job and verify all current transfers and unresolved groups remain unchanged. Preserve both inputs and existing artifacts.
- [ ] Publish a separate draft PR stacked on PR7, verify remote/tested tree equivalence and inspect Windows/macOS CI.

## Resolver interface

`resolve_instance_mappings(form, report, rules) -> MappingResolution` returns `machine: dict[target, zero_based_record_index]`, `annotations: dict[target, original_one_based_annotation_index]`, `evidence: dict[target, MappingEvidence(parent, policy, reference, source_kind)]`, `errors: dict[parent, reason]`, and `parents: tuple[str, ...]`. It never chooses by measured value. Runtime scope failures are group errors; schema errors reject the record. Existing exact element-name associations cannot be contradicted. Full source/target populations are validated before any assignments are returned for a group.

## Review focus

- Invalid policies must not silently fall back to pre-existing direct writes in their affected group.
- Physical selectors cannot double-use a source or borrow a source under another balloon.
- Parser order, repeated values and program-line numbering must not substitute for printed order.
- Partial rules, stale extra rules and existing unsuffixed destinations cannot create a false COMPLETE result.
- Mapping provenance must survive saved-file reopening and writer corruption tests.

## Working decisions

Use the clean existing checkout on a new feature branch; prior native worktree creation attempts did not return a usable workspace. Mapping rules use the existing optional decision record rather than a new inspector input. Authorization is explicit in the purpose/reference and exact input fingerprints. Private mapping remains disabled pending A&M confirmation.
