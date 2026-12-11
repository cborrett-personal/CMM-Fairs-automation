# Supplied-template and GEOPAK transfer slice

Base: `f95d3b349518df1cd8afe34cabfd15b80bf07ba2`. Implements AC12–AC15 on a separate branch; leaves PR1 open. No real job inputs, outputs, historical answers or job-specific acceptance checks may enter this public repository.

## Implementation

1. Extend the workbook adapter for the supplied template: exact integral numeric keys, verified linked header fields, known requirement glyphs and preserved workbook parts. Retain all existing ambiguity and overwrite guards.
2. Recognise the supported GEOPAK first/continuation-page layout with bounded value columns, repeated headers and footers. Capture typed notes separately. Decorative outer gutters must not authorize text hidden in measurement columns.
3. Keep local candidate validation separate from document-wide write authorization. Missing units and an unverified non-applicable-versus-numbered serial preserve proven candidates in Review and authorize zero writes. Optional documented Quality decisions are bound to both input fingerprints, auditable, and cannot override printed unit conflicts, different primary identifiers, malformed parsing or an ambiguous match.
4. Seed copies of the supplied template using invented details and requirements. Run the normal service on a synthetic multi-page report, reopen Results/Tooling, change an Actual in another PDF and prove the saved cell follows it. Exercise multiple eligible diameters and an ambiguous case.
5. Replay private inputs outside this checkout, clearing only Results/Tooling on a private working copy. Record counts, candidate evidence and saved-cell checks privately; compare historical results only after importing. Keep private confirmations and outputs local.

## Verification

- Start from the 135-test green baseline. Add failing regressions before implementation, then run all tests and independent review.
- Preserve supplied template, input hashes, unaffected ZIP member payloads, formulas, other forms, formatting, images and print settings.
- Use one shared `transfer` service for tests, CLI and desktop. Publish a new draft PR targeting the PR1 branch, with synthetic-only evidence and explicit private replay limitations.
- No missing-unit inference or implicit serial equivalence. Without a documented decision, a private review-only workbook is a blocked replay, not successful transfer evidence.
