# Rules for new reports

The normal application runs the same deterministic transfer service for every job. Select the populated FAIR and its CMM reports, then click Transfer results. Public matching code contains no customer report names, source hashes, job values or destination row numbers. The worksheet and field anchors come from validated Form 3 headings.

| Evidence | Automatic behavior on a new report |
| --- | --- |
| Matching Dim No./Char No., compatible supported type and selected source meaning | Copy the printed reading with its precision; record available nominal/tolerance checks and pending validation. |
| Explicit full instance names | Match the named suffix, independently of report/program line numbering. |
| One feature stem with complete `_1.._N` identifiers, complete A..Nth FAIR group, consistent type/nominal/tolerance and printed order | Map each numbered feature to its corresponding suffix. Case and inherited merged labels are supported. A saved per-job rule is unnecessary. Counts, source identifiers, types, nominal/tolerance and shared-cell ownership must agree. |
| A single supported parent reading and compatible suffix rows | Apply the existing shared-parent rule, recording that this is one shared source rather than separate measurements. |
| Unnumbered typed continuation bounded by numbered contexts | Apply the generic complete-sequence or explicit inability-range prefix rule. Unstated gaps stay blank and highlighted; never enlarge a printed inability range. |
| An identified PCD Diameter or explicitly defined pitch-circle Radius | Respect the selected measurement meaning: direct diameter or the dedicated radius transform. A coordinate/half-nominal coincidence never establishes a radius. |
| Evaluated GD&T results | Apply existing type/source-column checks. Instance numbering does not turn coordinates or supporting offsets into evaluated control results. |
| Existing Results, Tooling and accountability | Apply the established Results replacement policy only when an eligible machine source is verified; preserve unverified entries and existing Tooling/accountability. Save a separate draft and source trace. |

Explicit measurement-meaning decisions remain separate from generic matching. Unprinted units, conflicting identities/articles, coordinate-as-radius mappings, disputed evaluated-control columns and image-feature relationships need verified evidence. A specifically approved TEST ONLY supporting Profile offset may be copied with evaluation pending; that approval does not establish a production Profile rule. Private decisions remain fingerprint-bound and cannot silently transfer to another report.

Incomplete, reversed, duplicate, mixed-stem or incompatible instance sequences stay in CMM Review with their sources and reasons. Source counts alone do not establish physical instance identity. The application does not interrupt the inspector with questions or require a JSON picker; it transfers eligible values and explains unresolved cases.

Portability tests use invented values, multiple parent numbers, both layouts, shifted headings and merged type/requirement/tooling. They run the automatic entry point without a saved rule store, reopen actual saved cells, and verify original hashes. Counterexamples cover gaps, duplicate/reversed identifiers, type/nominal/tolerance/quantity conflicts, explicit priority and unchanged GD&T/PCD rules. See `tests/test_numbered_feature_instances.py`.
