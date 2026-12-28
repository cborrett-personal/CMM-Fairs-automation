# Supplied AS9102 / GD&T rules

These are project extraction decisions, not a compliance certification. The drawing/customer requirements and their editions remain authoritative. The inspector supplies a FAIR with its characteristic information already populated.

| Supplied rule | Decision / conflict |
| --- | --- |
| Numeric variable/GD&T results | Keep numeric source values. PASS/OK cannot replace a variable result. Approved attribute checks remain supported. |
| Field 7 special designators | Preserve it. Supplied project workbooks also place measurement-family text here; clearing it would damage the current input contract. A strict template adapter would need another source of type information. |
| Write bonus tolerance into field 8 | Conflict with accountability preservation. User confirmed keeping field 8 unchanged. Add pending-validation information to Review; do not calculate a bonus from missing information. |
| Concentricity is 2×radial offset | Copy an established printed evaluated result. Legacy concentricity is edition-dependent and involves derived median points; arbitrary fitted-axis offsets are insufficient to reconstruct it. |
| Position uses final diameter result | Select its established final column, not coordinate Actuals. Do not impose cylindrical diameter-zone arithmetic on every positional requirement. |
| ASME profile 2×max vs ISO signed extrema | Too broad. Zone disposition, datum alignment and the declared evaluation matter. Do not infer these from a report brand or double an evaluated result. Raw profile support points/offsets now remain in Review. |
| Individual multi-place values or permitted range | Preserve each reading in the existing newline-list format; no average or derived range. One source repeated over lettered rows remains the user's approved convention, explicitly distinguished from independent readings. |
| Composite: insert 12.1 / 12.2 | Conflict with supplied row structure and characteristic identities. User confirmed no inserted rows. Require mappings to existing segment rows or leave unresolved. |
| Thread attributes / numeric pitch diameter | Retain approved CONFORMS rendering and the agreed inferred Thread Gauge rule. Explicitly labelled machine pitch diameter is numeric evidence, not whole-thread acceptance. |
| Surface Ra/Rz / comparator attribute | Support parameter-labelled numeric values. Bare PASS does not establish a comparator or profilometer method. |
| Datum flags | No numerical result for a standalone theoretical datum identifier. A physical datum feature's size/form is handled under its actual measurement type. |
| Ballooned references become REF | Conflict: user confirmed keeping the approved sourced numeric reference values with REFERENCE/pending validation. |
| Generic CMM in Tooling | Keep the agreed A&M convention. Do not imply AS9102 requires every generic tool in field 10 for variable data. |

## Checked guidance

- [SAE AS9102C scope](https://saemobilus.sae.org/standards/as9102c-aerospace-series-first-article-inspection-requirements): complements customer and other applicable requirements.
- [SAE/IAQG 9102 FAQs](https://www.sae.org/iaqg/projects/faq_9102.pdf): designators come from engineering information; form flexibility does not authorize arbitrary rearrangement.
- [SME/NIST GD&T seminar, slides 8–9](https://www.sme.org/globalassets/sme.org/engage/communities/direct-digital-manufacturing-group/fundofgdandt_part2.pdf): legacy concentricity differs from everyday coaxiality; governing edition matters.
- [ZEISS profile examples](https://qualityforum.zeiss.com/migration/images/120_734e24256d86094d39ef27a07b9d2538.pdf): displaced/unilateral zones require their actual zone information, not a standard-name shortcut.

Production confirmation remains needed for evaluated output-column meanings, governing standard/edition, profile zones, bonus evidence, composite identities, undecoded IMS symbols and any independently measured multi-place requirement. Private conventions remain TEST ONLY.

Inspector-approved supporting-offset exception (AC131–AC134): a specifically evidenced TEST ONLY scalar zero-nominal Distance Actual may be copied as a positive magnitude into its bound Profile row, while retaining the signed source and PROFILE_SUPPORTING_OFFSET_ONLY / PROFILE_EVALUATION_PENDING / TOLERANCE_NOT_VERIFIED. This records a requested supporting measurement in a draft; it does not declare that it is the final evaluated profile result. General Profile evaluation, point aggregation and production reporting rules remain unchanged. No job-specific approval or measurement is included in this public document.
