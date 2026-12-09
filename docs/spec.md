# CMM to FAIR transfer: MVP specification

Status: agreed direction; PR1 implements the diameter-only synthetic slice. A&M Quality owns review and sign-off. Neither example layout is a confirmed current A&M master.

## Outcome and boundaries

On Windows or macOS an inspector selects a partially populated Form 3 XLSX and one supported, text-based Mitutoyo GEOPAK measurement PDF, clicks **Transfer results**, and opens a new draft XLSX. Processing is local, deterministic, and requires neither a drawing nor a prompt. PR1 supports one English, two-line GEOPAK table layout, explicit millimetres, and scalar Diameter Actual values only. CSV, OCR/handwriting, multiple reports, non-diameter automatic transfer, inferred instance/order matching, and approval are excluded.

Only synthetic fixtures and newly authored project material may be committed. Private reports, workbooks, archives and copied legacy source/docs must stay outside the repository.

## Layout correction

The candidate layout uses `AS9102 Form 3`, `C16` Char No., `G16` Results and `J16` Tooling, with first result/tooling anchors `G17`/`J17`. A different template associated with bubble-extractor v5.12 uses `Sheet1`, `B16` Char No., `F16` Results and `I16` Tooling, with first ranges `F17:H17` and `I17:K17`. These are examples, not trusted fixed addresses. Discover one unique worksheet/header row and columns from validated numbered Form 3 headings, then resolve merged anchors and reject conflicting destinations. Never use worksheet position, name or these coordinates as a substitute for validation.

## Numbered acceptance criteria

1. **AC01 — Normal journey.** One shared transfer service powers the two-file desktop workflow and CLI. It saves a new draft with a visible CMM Review sheet and an Open draft action. No network service is used.
2. **AC02 — Layout discovery.** Run the same journey against synthetic variants of both layouts, including a renamed/reordered sheet and shifted headers. No unique destination means zero measurement writes and an explanation. Scan the complete table, including blank gaps, and inventory every apparent characteristic row. Numeric Char No. values must be integers with General or `0` display format. An unverified numeric display blocks writes because it may hide a duplicate key.
3. **AC03 — Identity.** Compare explicitly labelled Drawing No., Part Number, revision/Issue No. and serial by field. Read labels on the discovered Form 3 worksheet. Accept literal values and simple internal cell references, including explicit references to other worksheets. Competing adjacent values and present but unsupported identities block writes. Every PDF measurement page must carry a labelled drawing or part identifier that links to the rest of the report, either directly or through pages that share the same labelled identifiers. Any explicit comparable conflict, including across PDF pages, blocks all measurement writes. The workbook and report must share a verified drawing or part identifier. Missing revision or serial warns and permits otherwise verified transfer. This proposed policy requires Quality confirmation before a real pilot.
4. **AC04 — Complete parsing.** Validate GEOPAK markers, headers, columns, page sequence, two-line records and numeric tokens. A malformed record, unknown measurement-table content, image content intersecting the measurement table, inconsistent page identity, unreadable page or incomplete report blocks all writes. An entirely unparseable/encrypted PDF yields a clear error or review-only draft. Source program Line and El.no. are not balloon keys.
5. **AC05 — Verified diameter.** Exactly one CMM Dim 12 matches Char 12 on document identity, Diameter type, explicit mm units, nominal 10.000 and tolerance +0.010/-0.000. Copy Actual `10.0042` as text, with no rounding/sign stripping, and write CMM in blank Tooling. Missing Actual never falls back to Error.
6. **AC06 — Ambiguity.** Two Dim 13 readings without instance identifiers leave Results and Tooling blank. CMM Review shows both raw values and source lines. Duplicate target keys, shared/overlapping result destinations, repeated element-plus-characteristic identities, absent Dim No., type/specification/unit conflicts and unsupported requirements never authorize a write. Neither order nor equal counts resolve identity. Different characteristics can legitimately refer to the same geometric element; they are not duplicate evidence for one measurement.
7. **AC07 — Preserve existing entries.** Preserve any existing Result, including numeric zero, whitespace and a formula displaying blank. Preserve existing Tooling. Blank Result with conflicting non-CMM Tooling is review-only. Write blank Tooling only when its associated Result is written; ambiguous shared tooling merges are review-only.
8. **AC08 — Out of tolerance.** A verified diameter Actual `10.0101` transfers unchanged and is flagged OUT_OF_TOLERANCE. Limits are inclusive; `10.0100` is WITHIN_LIMITS. A mismatched source specification instead prevents transfer. No conformity/sign-off/nonconformance field is populated.
9. **AC09 — Traceability.** Every transfer records PDF filename and SHA-256, one-based PDF page, CMM Line, extracted visual line range, source column Actual, raw value, target sheet/cell, validation evidence and rule version. Exceptions include available source references; missing sources are stated explicitly. Distinguish source values from values actually written.
10. **AC10 — Preserve files and package.** Both input hashes remain unchanged. Output is a new non-colliding XLSX. Preserve original cell styles, formulas, merges, other entries, drawings, print settings and prior review sheets. Narrow OOXML edits are allowed only for approved result/tool cells, the appended review worksheet, workbook relationships/content types and recalculation/view metadata. Reopen/validate before publishing; never overwrite existing files. Encrypted, digitally signed, macro-enabled and unsupported packages are rejected.
11. **AC11 — Determinism and privacy.** The same inputs/rules produce the same semantic plan on both platforms. Keep raw tokens plus Decimal arithmetic, version the rules, lock dependencies, and use only synthetic public fixtures. Machine-printed text is the supported input; no claim is made to detect handwritten amendments.

## PR1 example and evidence contract

Use five target characteristics: Char 12/13 blank; Char 14 with text result 25.0500 and Vernier tooling; Char 15 with numeric result 0; Char 16 with a formula `=IF(1=1,"","x")` and cached blank display. The latter three remain unchanged. The PDF supplies one Dim 12, two Dim 13 records and records for existing characteristics. One target transfers, one is ambiguous, three retain existing entries.

Successful example: Char 12 Diameter `Ø10.000 +0.010/-0.000`, CMM Line 100, Actual 10.0042 -> Results text 10.0042 and blank Tooling -> CMM. Review links to the original page/line/column and resolved workbook anchor.

Ambiguous example: Dim 13 Lines 110 and 120, Actuals 5.0040 and 5.0060, no instances -> no Results/Tooling writes; both candidates appear in CMM Review with AMBIGUOUS_DIM_NUMBER.

## Quality decisions and later pilot

Confirm the current master and identity/missing-ID policy; approve type/source-column/sign and repeated-instance conventions; approve review/OOT presentation and pilot thresholds. Unapproved conventions stay review-only.

Later pilot: 12 completed jobs, >=3 inspectors, >=500 independently adjudicated eligible instances, with real files retained privately. Freeze expected destinations/source columns/values independently before running the tool. Measure incorrect automatic transfers (proposed gate: zero observed), correct eligible transfers / eligible blank targets (>=70%), and median inspector time saved including review/corrections (>=30%). Also report all CMM-covered target coverage and withheld reasons to prevent denominator gaming. Counterbalance comparable manual/tool jobs. Pilot execution is not PR1.
