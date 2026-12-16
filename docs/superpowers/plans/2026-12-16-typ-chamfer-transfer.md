# Readable scalar qualifiers and complete chamfer text implementation plan

> **For agentic workers:** Use subagent-driven development with test-first changes and independent whole-branch review.

**Goal:** Copy previously unsupported readable scalar/TYP requirements and complete chamfer text through the existing importer.

**Architecture:** Extend the scalar grammar/evidence in service.py and reported-text recognition in annotations.py. Align compound separator extraction in parser.py with the permitted spacing variants, retaining its label, page-layout and contiguous-text guards. Keep instance resolution, exact-input decisions, document gates and the restricted writer unchanged. Use shared synthetic generated PDF/XLSX fixtures for normal-entry saved-file tests.

**Tech stack:** Existing Python 3.12 and locked dependencies; no new dependencies.

**Spec:** docs/spec.md AC50–AC55, retaining AC01–AC49.

## Global constraints

- Commit only authored and synthetic content. No private source, results, mapping records or job-specific examples enter GitHub or Linear.
- Preserve raw printed precision and original requirement/qualifier evidence. No arbitrary note removal or new instance inference.
- Chamfer text is a reported compound value with pending validation; blank Tooling stays blank.
- Preserve existing entries including zero and formulas, input packages and prior draft PRs.
- Work in a separate branch based on the latest remote PR8. Do not create or link Linear tickets for this project.

## Tasks

- [x] Record AC50–AC55 and this plan before production edits. Validate the clean baseline in the isolated worktree.
- [x] Root adds generated synthetic machine/text groups with invented values and normal-importer saved-workbook tests. Observe the missing transfers before implementing.
- [x] Scalar implementer adds failing focused tests, scoped lowercase diameter spelling and one terminal TYP qualifier for Diameter/Radius. Retain all other scalar gates and review evidence. Update the superseded radius TYP rejection test without weakening other qualifier cases.
- [x] Text implementer adds failing focused tests and strict complete Chamfer token recognition. Retain all ownership, global, provenance and writer constraints.
- [x] Root verifies both saved-file fixture journeys, changed source, malformed/ambiguous inputs and preservation; run the full suite. Independent reviewer checks the final branch and material fixes receive regressions.
- [x] Rerun private normal CLI, prior-rule baseline and no-record controls. Independently verify all prior and newly saved values/destinations and unchanged inputs. Keep complete source/target coverage private.
- [ ] Publish a draft stacked on PR8; verify published/tested tree equivalence and inspect Windows/macOS CI. Return the private output and counts.

## Review focus

- TYP recognition cannot discard arbitrary trailing notes, consume multiple qualifiers or affect identifiers/Distance grammar.
- Lowercase diameter support is confined to Diameter requirements; no spherical/radius/type conversions are inferred.
- Complete chamfer text requires both positive fixed-decimal components and a degree sign; it does not license scalar targets or one-to-many writes.
- Missing tolerance and annotation method provenance stay pending after successful copies.
- Every write retains original source identity, raw value, requirement and mapping trace through the unchanged writer boundary.

## Decisions

The user explicitly requested implementing the diagnosed software-only cases and preserving prior transfers. The scope/design are already established by that request and the preceding private audit. Routine implementation choices are delegated; no additional approval gate is needed. The user explicitly excludes this project from Linear tracking. The native app currently exposes attachment for an existing worktree, so create a linked sibling checkout with Git and attach it to the chat. The main checkout and its locked Python environment remain available for independent controls.
