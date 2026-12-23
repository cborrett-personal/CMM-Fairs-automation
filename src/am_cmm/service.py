"""Deterministic scalar measurement policy and shared transfer entry point."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
import json
import re

from .instances import resolve_instance_mappings
from .verdicts import resolve_group_passes

from .annotations import inventory_annotations, supports_printed_value

if TYPE_CHECKING:
    from .packet_models import TargetDecision, TransferOptions

RULE = "reported-group-pass-mm-v10"
_ANNOTATION_COLLISION = (
    "ANNOTATION_SOURCE_COLLISION: ANNOTATED_CHARACTERISTIC_REVIEW: "
    "both a machine reading and balloon text refer to this characteristic"
)
_AMBIGUOUS_DIM = "AMBIGUOUS_DIM_NUMBER: multiple readings without unique instance identity"
_OWNERSHIP_CONFLICT = "SOURCE_OWNERSHIP_CONFLICT: one source record is associated with competing Form 3 destinations"
_EXISTING = "EXISTING_RESULT: unchanged, including zero and formulas"
_NOTE_ONLY = "NOTE_WITHOUT_ASSOCIATED_SOURCE: excluded from measurement coverage"
_NUMBER = r"\d+(?:\.\d+)?"
_DISTANCE_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_DISTANCE_DECIMAL = re.compile(rf"[+-]?{_DISTANCE_NUMBER}\Z")


@dataclass(frozen=True)
class TransferOutcome:
    output_path: Path
    transferred: int
    blocked: bool
    messages: tuple[str, ...]
    review_count: int = 0  # Unresolved Form 3 targets.
    kept_existing: int = 0
    out_of_tolerance: int = 0
    unmatched_source_count: int = 0
    verified_held_count: int = 0
    tolerance_review_count: int = 0
    test_only: bool = False
    validation_review_count: int = 0
    instance_mapping_review_count: int = 0
    coverage: dict[str, int | str] = field(default_factory=dict)
    instance_mapping_errors: int = 0


@dataclass(frozen=True)
class PacketOutcome:
    output_path: Path
    blocked: bool
    messages: tuple[str, ...]
    test_only: bool
    coverage: dict[str, int | str]
    review_count: int
    transferred: int
    kept_existing: int
    out_of_tolerance: int
    unmatched_source_count: int
    validation_review_count: int
    target_outcomes: "tuple[TargetDecision, ...]"


def diameter_requirement(text):
    """Recognize the complete supported scalar grammar, not embedded numbers."""
    text = text.strip().replace("−", "-")
    prefix = rf"[Ø⌀ø]?\s*(?P<nom>{_NUMBER})\s*"
    bilateral = re.fullmatch(prefix + rf"±\s*(?P<tol>{_NUMBER})", text)
    unilateral = re.fullmatch(
        prefix + rf"\+\s*(?P<upper>{_NUMBER})\s*/\s*-\s*(?P<lower>{_NUMBER})", text
    )
    if bilateral:
        nom, tol = Decimal(bilateral["nom"]), Decimal(bilateral["tol"])
        return (nom, tol.copy_negate(), tol) if nom > 0 else None
    if unilateral:
        nom = Decimal(unilateral["nom"])
        return (nom, Decimal(unilateral["lower"]).copy_negate(), Decimal(unilateral["upper"])) if nom > 0 else None
    return None


def distance_requirement(text):
    """Only a complete positive scalar distance; no diameter/instance symbols."""
    text = text.strip().replace("−", "-")
    prefix = rf"(?P<nom>{_DISTANCE_NUMBER})\s*"
    bilateral = re.fullmatch(prefix + rf"±\s*(?P<tol>{_DISTANCE_NUMBER})", text)
    unilateral = re.fullmatch(
        prefix + rf"\+\s*(?P<upper>{_DISTANCE_NUMBER})\s*/\s*-\s*(?P<lower>{_DISTANCE_NUMBER})", text
    )
    if bilateral:
        nom, tol = Decimal(bilateral["nom"]), Decimal(bilateral["tol"])
        return (nom, tol.copy_negate(), tol) if nom > 0 else None
    if unilateral:
        nom = Decimal(unilateral["nom"])
        return (nom, Decimal(unilateral["lower"]).copy_negate(), Decimal(unilateral["upper"])) if nom > 0 else None
    return None


def plain_nominal(text, kind):
    """Only an entire nominal: malformed/annotated tolerances never fall back."""
    if kind not in {"diameter", "distance", "radius"}:
        return None
    symbol = {"diameter": r"[Ø⌀ø]?\s*", "radius": r"R\s*"}.get(kind, "")
    match = re.fullmatch(symbol + rf"(?P<nom>{_DISTANCE_NUMBER})", text.strip())
    if match:
        value = Decimal(match["nom"])
        return value if value > 0 else None
    return None


def radius_requirement(text):
    """A literal radius prefix plus the complete supported distance grammar."""
    text = text.strip()
    return distance_requirement(text[1:]) if text.startswith("R") else None


def _normalized_characteristic(label):
    return " ".join(label.strip().casefold().split())


def _measurement_kind(target_type, source_type):
    target, source = map(_normalized_characteristic, (target_type, source_type))
    if target == source == "diameter":
        return "diameter"
    if target in {"radius", "radii"} and source == "radius":
        return "radius"
    pattern = r"distance(?: ([xyz]))?"
    target_axis, source_axis = re.fullmatch(pattern, target), re.fullmatch(pattern, source)
    if target_axis and source_axis and (target_axis[1] is None or target_axis[1] == source_axis[1]):
        return "distance"
    return ""


def _distance_sign_verified(rec, actual, nominal):
    deviation = _decimal(rec.deviation)
    if actual < 0 or rec.actual.startswith("-") or nominal <= 0 or deviation is None:
        return False
    # All tokens use fixed decimal notation; allow enough precision for their
    # exact subtraction rather than rounding through the ambient Decimal context.
    with localcontext() as context:
        context.prec = max(28, len(rec.actual) + len(rec.nominal) + len(rec.deviation) + 2)
        return actual - nominal == deviation


def _decimal(token):
    """Accept only the finite fixed decimal tokens recognized by the parser."""
    if not isinstance(token, str) or not _DISTANCE_DECIMAL.fullmatch(token):
        return None
    try:
        value = Decimal(token)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _destination(form, address):
    return "'" + form.sheet_name.replace("'", "''") + "'!" + address


def _review(form, report, *, target=None, rec=None, rec_index=None, status, reason="", value="", evidence="",
            source_value=None, source_column=None, candidate_targets=""):
    source_identity = f"; source Dim {rec.dim_no or 'missing'}; element name {rec.element_name!r}" if rec else ""
    return {
        "Status": status,
        "Char No.": target.char_no if target else (rec.dim_no if rec else ""),
        "Destination": _destination(form, target.results_cell) if target else "",
        "Value written": value,
        "Reason": reason,
        "Report": report.source,
        "PDF page": rec.page if rec else "",
        "CMM line": rec.line_no if rec else "",
        "Visual lines": f"{rec.visual_lines[0]}–{rec.visual_lines[1]}" if rec else "",
        "Source column": source_column if source_column is not None else (getattr(rec, "actual_column", "Actual") if rec else ""),
        "Source value": source_value if source_value is not None else (rec.actual if rec else ""),
        "Element No.": rec.element_no if rec else "",
        "Source record": rec_index + 1 if rec_index is not None else "",
        "CMM Dim No.": rec.dim_no if rec else "",
        "Element name": rec.element_name if rec else "",
        "Validation": evidence + source_identity + (f"; {target.requirement_evidence}" if target and getattr(target, "requirement_evidence", "") else "") + (f"; raw record: {rec.raw_text}" if rec else ""),
        "Rule": RULE,
        "Report SHA256": report.sha256,
        "Existing value": target.existing_result if target and target.results_present else "",
        "Source Actual": rec.actual if rec else "",
        "Source Deviation": rec.deviation if rec else "",
        "Source Error": rec.error if rec else "",
        "Axis": rec.axis if rec else "",
        "Detail axis": rec.detail_axis if rec else "",
        "Detail nominal": rec.detail_nominal if rec else "",
        "Detail Actual": rec.detail_actual if rec else "",
        "FAIR requirement": target.requirement if target else "",
        "Candidate targets": candidate_targets,
        "Source kind": "Machine record" if rec else "",
        "Tooling destination": _destination(form, target.tooling_cell) if target else "",
    }


def _annotation_review(form, report, annotation, index, **fields):
    row = _review(form, report, source_column="Balloon text", source_value=annotation.text, **fields)
    row.update({
        "Char No.": row["Char No."] or annotation.balloon_label,
        "PDF page": annotation.page,
        "Visual lines": f"{annotation.visual_lines[0]}–{annotation.visual_lines[-1]}",
        "Source kind": "Balloon text",
        "Source annotation": index,
        "Balloon label": annotation.balloon_label,
    })
    return row


@dataclass(frozen=True)
class _Candidate:
    value: str = ""
    reason: str = ""
    evidence: str = ""
    source_column: str = "Actual"
    source_value: str = ""
    out: bool = False
    tolerance_pending: bool = False
    validation_pending: bool = False
    validation_status: str = ""


def _printed_difference_matches(rec, actual, nominal):
    deviation = _decimal(rec.deviation)
    if deviation is None:
        return False
    with localcontext() as context:
        context.prec = max(28, len(rec.actual) + len(rec.nominal) + len(rec.deviation) + 2)
        return actual - nominal == deviation


def _geometry_candidate(target, rec, kind, historical):
    if historical:
        column, token = "Deviation", rec.deviation
    else:
        column, token = next(((column, token) for column, token in
                              (("Actual", rec.actual), ("Deviation", rec.deviation), ("Error", rec.error))
                              if token != ""), ("Actual", ""))
    value = _decimal(token)
    if value is None or value < 0:
        return _Candidate(reason="FORM_RESULT_MISSING_OR_INVALID: selected printed metric must be finite and nonnegative; no fallback after an invalid present value",
                          source_column=column, source_value=token)
    convention = "HISTORICAL_PRINTED_DEVIATION" if historical else "PRINTED_FORM_RESULT_FALLBACK"
    legacy_evidence = ""
    if historical:
        # Legacy 'Error' denoted the deviation metric in some layouts. Keep
        # true printed Error distinct when both metric columns are present.
        nominal, detail_nominal = _decimal(rec.nominal), _decimal(rec.detail_nominal)
        if kind == "concentricity" or (nominal == 0 and detail_nominal is not None and detail_nominal != 0):
            legacy_column = "Actual"
        elif nominal is not None and detail_nominal is not None:
            legacy_column = "Error" if rec.error else "Deviation"
        else:
            legacy_column = None
        if legacy_column is None:
            legacy_evidence = "; LEGACY_RULE_COMPARISON_UNVERIFIED: component nominal convention not established"
        elif legacy_column != column:
            legacy_evidence = f"; LEGACY_RULE_CONFLICT: legacy selects {legacy_column}; this historical TEST ONLY record selects printed {column}"
    return _Candidate(
        value=token, source_column=column, source_value=token, validation_pending=True,
        validation_status="REQUIREMENT_VALIDATION_PENDING",
        evidence=(f"TEST_ONLY: {convention}: Dim/Char, {kind.title()}, selected printed {column}; "
                  f"FAIR requirement {target.requirement!r}; REQUIREMENT_VALIDATION_PENDING; "
                  "no FAIR conformity assessment; Quality convention confirmation pending" + legacy_evidence),
    )


def _scalar_candidate(target, rec, kind, decision):
    parser = {"distance": distance_requirement, "radius": radius_requirement}.get(kind, diameter_requirement)
    requirement = target.requirement
    qualifier = (re.fullmatch(r"(.*?)\s+ALONG\s+THE\s+GROOVE", requirement.strip(), re.DOTALL)
                 if kind == "distance" else None)
    typ = (re.fullmatch(r"(.+?)\s+TYP", requirement.strip(), re.DOTALL)
           if kind in {"diameter", "radius"} else None)
    scalar_requirement = qualifier[1] if qualifier else (typ[1] if typ else requirement)
    bounds = parser(scalar_requirement)
    nominal_without_tolerance = plain_nominal(scalar_requirement, kind) if bounds is None and not qualifier else None
    reference = False
    if (bounds is None and nominal_without_tolerance is None and decision
            and decision.purpose == "test-only" and decision.reference_nominals):
        match = re.fullmatch(r"\(([^()]*)\)", requirement.strip())
        if match:
            nominal_without_tolerance = plain_nominal(match[1], kind)
            reference = nominal_without_tolerance is not None
    nominal_only = nominal_without_tolerance is not None
    if bounds is None and not nominal_only:
        return _Candidate(reason=f"UNSUPPORTED_REQUIREMENT: complete positive {kind} nominal/tolerance could not be verified",
                          source_value=rec.actual)
    nominal, lower, upper = bounds if bounds is not None else (nominal_without_tolerance, None, None)
    source_nominal, source_lower, source_upper, source_actual = (
        _decimal(token) for token in (rec.nominal, rec.lower, rec.upper, rec.actual)
    )
    magnitude = (kind == "distance" and decision is not None and decision.purpose == "test-only"
                 and decision.distance_reporting == "magnitude" and source_nominal is not None
                 and source_actual is not None and source_nominal < 0 and source_actual < 0)
    expected_nominal = source_nominal.copy_abs() if magnitude else source_nominal
    expected_lower = (source_upper.copy_negate() if source_upper is not None else None) if magnitude else source_lower
    expected_upper = (source_lower.copy_negate() if source_lower is not None else None) if magnitude else source_upper
    reason = ""
    if expected_nominal != nominal:
        reason = "NOMINAL_CONFLICT: source and Form 3 nominal differ or are missing"
    elif not nominal_only and (expected_lower != lower or expected_upper != upper):
        reason = "TOLERANCE_CONFLICT: source and Form 3 bounds differ or are missing"
    elif source_actual is None:
        reason = "ACTUAL_MISSING_OR_INVALID: Error is never substituted"
    elif magnitude and not _printed_difference_matches(rec, source_actual, source_nominal):
        reason = "DISTANCE_SIGN_UNVERIFIED: original signed Actual - Nominal must equal printed Deviation before magnitude conversion"
    elif not magnitude and (kind in {"distance", "radius"} or nominal_only) and not _distance_sign_verified(rec, source_actual, source_nominal):
        reason = f"{kind.upper()}_SIGN_UNVERIFIED: require nonnegative Actual and exact printed Actual - Nominal = Deviation; no sign conversion"
    scope_pending = False
    if qualifier and not reason:
        name = " ".join(re.sub(r"[_-]+", " ", rec.element_name).casefold().split())
        if (re.search(r"\bacross (?:the )?groove\b", name)
                or re.search(r"\b(?:not|no|non|without) (?:along (?:the )?|the )?groove\b", name)):
            reason = "FEATURE_SCOPE_CONFLICT: source identifies conflicting or negated groove scope while FAIR requires ALONG THE GROOVE"
        else:
            scope_pending = re.search(r"\balong (?:the )?groove\b", name) is None
    if reason:
        return _Candidate(reason=reason, source_value=rec.actual)
    if nominal_only or scope_pending:
        out = False
    elif kind in {"distance", "radius"}:
        deviation = _decimal(rec.deviation)
        if magnitude:
            deviation = deviation.copy_negate()
        out = deviation < lower or deviation > upper
    else:
        with localcontext() as context:
            context.prec = max(28, len(rec.actual) + len(rec.nominal) + 2)
            difference = source_actual - nominal
        out = difference < lower or difference > upper
    if nominal_only:
        status = "TOLERANCE_NOT_VERIFIED"
        evidence = (f"LOCAL_NOMINAL_MATCH_VERIFIED: Dim/Char, {kind.title()}, scalar Actual; "
                    f"nominal {rec.nominal}; FAIR requirement {requirement!r}; TOLERANCE_NOT_VERIFIED; "
                    f"no FAIR conformity assessment; source limits lower {rec.lower}, upper {rec.upper} are evidence only")
    else:
        status = "FEATURE_SCOPE_VALIDATION_PENDING" if scope_pending else ("OUT_OF_TOLERANCE" if out else "WITHIN_LIMITS")
        evidence = (f"LOCAL_{kind.upper()}_VERIFIED: Dim/Char, {kind.title()}, scalar Actual; "
                    f"nominal {rec.nominal}; lower {rec.lower}; upper {rec.upper}; {status}")
        if kind in {"diameter", "radius"}:
            evidence += f"; FAIR requirement {requirement!r}"
    if magnitude:
        evidence += (f"; TEST_ONLY: DISTANCE_MAGNITUDE_CONVERSION: original signed Actual {rec.actual}, "
                     f"Nominal {rec.nominal}, Deviation {rec.deviation}; signed Actual - Nominal verified; "
                     f"written magnitude {rec.actual[1:]}; effective Deviation {_decimal(rec.deviation).copy_negate()}; "
                     f"FAIR lower = -source upper ({expected_lower}); FAIR upper = -source lower ({expected_upper}); "
                     "Quality convention confirmation pending")
    elif kind in {"distance", "radius"} or nominal_only:
        evidence += f"; SIGN_VERIFIED: nonnegative Actual; printed Deviation {rec.deviation} equals Actual - Nominal"
    if qualifier:
        evidence += f"; FAIR requirement {requirement!r}; " + (
            "FEATURE_SCOPE_VALIDATION_PENDING; no FAIR conformity assessment" if scope_pending else "FEATURE_SCOPE_VERIFIED: source identifies ALONG THE GROOVE"
        )
    if reference:
        evidence += "; TEST_ONLY: REFERENCE_NOMINAL; reference dimension retained; Quality convention confirmation pending"
    if typ:
        evidence += "; terminal TYP qualifier retained; no instance or feature scope inferred"
    return _Candidate(value=rec.actual[1:] if magnitude else rec.actual, source_value=rec.actual,
                      evidence=evidence, out=out, tolerance_pending=nominal_only,
                      validation_pending=nominal_only or magnitude or scope_pending or reference,
                      validation_status=status)


def plan_transfer(form, report, *, quality_decision=None):
    """Collect every decision before allowing the writer to touch a copied cell."""
    from .parser import balloon_number
    from .workbook import DraftPlan, inspection_fields

    from .quality import document_checks
    issues, warnings, common = document_checks(form, report, quality_decision)
    annotations = getattr(report, "annotations", ())
    # The legacy inventory and writer require literal #BUB_<digits> labels.
    # Hold alternate spellings before planning any writes so they cannot hide
    # duplicate evidence for a canonical label.
    if any(
        (number := balloon_number(annotation.balloon_label)) is not None
        and annotation.balloon_label != f"#BUB_{number}"
        for annotation in annotations
    ):
        issues.append("LEGACY_BALLOON_LABEL_UNSUPPORTED: alternate balloon labels require the evidence package workflow.")
    mappings = resolve_instance_mappings(form, report, getattr(quality_decision, "instance_mappings", ()))
    policy_test_only = quality_decision is not None and quality_decision.purpose == "test-only"
    test_only = policy_test_only or getattr(form, "test_only", False)
    if getattr(form, "test_only", False):
        warnings.append("INHERITED_TEST_ONLY: input contains an earlier TEST ONLY replay; retained values remain pending Quality confirmation. Earlier assumptions do not authorize any new reporting rule.")
    quality_pending_only = bool(issues) and all(message.startswith(("SERIAL_QUALITY_REQUIRED:", "UNITS_UNVERIFIED:")) for message in issues)
    by_dim, by_explicit_name = defaultdict(list), defaultdict(list)
    for index, rec in enumerate(report.records):
        if rec.dim_no:
            by_dim[rec.dim_no].append((index, rec))
            by_explicit_name[(rec.dim_no, rec.element_name.casefold())].append((index, rec))
    # Resolve ownership for the whole form before evaluating any write. A source
    # with Dim 7/name 7A may otherwise be reused by both targets 7 and 7A.
    associations, claims, suffix_candidates = [], defaultdict(set), defaultdict(list)
    for target_index, target in enumerate(form.targets):
        suffix = re.fullmatch(r"([0-9]+)[A-Za-z]", target.char_no)
        if suffix:
            suffix_candidates[suffix[1]].append(target.char_no)
        matches = (by_explicit_name.get((suffix[1], target.char_no.casefold()), [])
                   if suffix else by_dim.get(target.char_no, []))
        if target.char_no in mappings.machine:
            source_index = mappings.machine[target.char_no]
            matches = [(source_index, report.records[source_index])]
        associations.append(matches)
        for source_index, _ in matches:
            claims[source_index].add(target_index)
    ownership_collisions = {index for owners in claims.values() if len(owners) > 1 for index in owners}
    # A parent Dim identifies a possible family, never an individual suffix.
    # Keep these records out of destination ownership and count them separately
    # from true orphan readings, even when every family member is still blank.
    group_sources = {index: tuple(dict.fromkeys(suffix_candidates[rec.dim_no]))
                     for index, rec in enumerate(report.records)
                     if index not in claims and rec.dim_no in suffix_candidates}
    group_refs = defaultdict(list)
    for index in group_sources:
        group_refs[report.records[index].dim_no].append(index + 1)
    elements = Counter((r.dim_no, r.element_no, _normalized_characteristic(r.characteristic))
                       for r in report.records if r.element_no)
    annotation_inventory = inventory_annotations(annotations)
    group_passes = resolve_group_passes(form, report, blocked_parents=mappings.errors)
    target_key_counts = Counter(target.char_no for target in form.targets)
    rows, writes, highlights = [], {}, set()
    copied_records, retained_records = set(), set()
    copied_annotations, retained_annotations, associated_annotations, grouped_annotations = set(), set(), set(), set()
    note_rows = existing_notes = 0
    document_evidence = ("; document authorization BLOCKED: identity/units or parsing checks failed" if issues
                         else "; document identity and units checked under TEST_ONLY_ASSUMPTIONS" if policy_test_only
                         else "; document identity and units verified")
    transferred = unresolved = existing = oot = verified_held = tolerance_review = validation_review = 0
    for target_index, target in enumerate(form.targets):
        matches = associations[target_index]
        suffix = re.fullmatch(r"([0-9]+)[A-Za-z]", target.char_no)
        base = suffix[1] if suffix else target.char_no
        mapping_error = mappings.errors.get(base)
        group = group_passes.groups.get(target.char_no)
        if group is not None:
            payload_index = group.annotation_index
            annotation = annotation_inventory.payloads[payload_index]
            associated_annotations.add(payload_index)
            evidence = ("REPORTED_GROUP_PASS: one printed PASS covers the complete balloon group; "
                        "shared source verdict, not independent per-feature readings; "
                        "ENGINEER_REVIEW_REQUIRED; no automatic sign-off; "
                        "N/A placeholders do not establish tooling, nonconformance or comment validation"
                        + document_evidence)
            if target.results_present:
                existing += 1
                retained_annotations.add(payload_index)
                status, reason, value = "KEPT_EXISTING", _EXISTING, ""
            elif issues:
                unresolved += 1
                status, reason, value = "BLOCKED", "; ".join(issues), ""
            else:
                status, reason, value = "TRANSFERRED_REVIEW_REQUIRED", "REPORTED_GROUP_PASS; ENGINEER_REVIEW_REQUIRED", "PASS"
                writes[target.results_cell] = value
                highlights.add(target.results_cell)
                copied_annotations.add(payload_index)
                transferred += 1
                validation_review += 1
                for field in inspection_fields(target):
                    if field.issue or not field.cell:
                        evidence += f"; INSPECTION_DESTINATION_NOT_VERIFIED: {field.role}: {field.issue or 'no verified cell'}"
                    elif not field.present:
                        writes[field.cell] = "N/A"
                        highlights.add(field.cell)
                        evidence += f"; engineer-review N/A placeholder: {field.role} {field.cell}"
                    elif field.value == "N/A":
                        highlights.add(field.cell)
                        evidence += f"; existing N/A retained for engineer review: {field.role} {field.cell}"
                    else:
                        evidence += f"; existing {field.role} retained at {field.cell}"
            row = _annotation_review(form, report, annotation, payload_index, target=target,
                status=status, reason=reason, evidence=evidence, value=value,
                candidate_targets=", ".join(group.targets))
            row.update({"Group verdict": "PASS", "Group targets": ", ".join(group.targets)})
            rows.append(row)
            continue
        mapped_text = mappings.annotations.get(target.char_no)
        text_matches = ((mapped_text,) if mapped_text is not None
                        else annotation_inventory.by_characteristic.get(base, ()))
        if text_matches:
            associated_annotations.update(text_matches)
            payload_index = text_matches[0] if len(text_matches) == 1 else None
            token = annotation_inventory.payloads[payload_index].text if payload_index is not None else ""
            balloon = f"#BUB_{base}"
            reasons = []
            if base in group_passes.errors:
                reasons.append(f"GROUP_PASS_REVIEW: {group_passes.errors[base]}")
            if mapping_error:
                reasons.append(f"INSTANCE_MAPPING_ERROR: {mapping_error}")
            if by_dim.get(base):
                reasons.append(_ANNOTATION_COLLISION)
            candidate_targets = ""
            if suffix and mapped_text is None:
                grouped_annotations.update(text_matches)
                candidate_targets = ", ".join(dict.fromkeys(suffix_candidates[base]))
                reasons.append(f"ANNOTATION_INSTANCE_MAPPING_UNVERIFIED: balloon {balloon} "
                               f"identifies a possible Form 3 family ({candidate_targets})")
            elif target_key_counts[target.char_no] != 1:
                reasons.append("ANNOTATION_TARGET_AMBIGUOUS: multiple Form 3 rows have this exact Char No.")
            if annotation_inventory.labels[balloon] != 1 or payload_index is None:
                reasons.append("ANNOTATION_SOURCE_AMBIGUOUS: require one occurrence of the exact label and one payload")
            if target.results_present:
                existing += 1
                if not reasons:
                    retained_annotations.add(payload_index)
                status = "KEPT_EXISTING"
                reason = _EXISTING
                evidence, value = "", ""
            else:
                if target.issue:
                    reasons.append(f"ANNOTATION_TARGET_ISSUE: {target.issue}")
                if payload_index is not None and not supports_printed_value(target.type_label, token):
                    reasons.append("ANNOTATION_VALUE_UNSUPPORTED: printed text is incompatible with the explicit characteristic type")
                if reasons or issues:
                    unresolved += 1
                    status = "BLOCKED" if issues else "NEEDS_REVIEW"
                    reason = "ANNOTATION_REPORTED_VALUE: document authorization pending" if not reasons else ""
                    evidence, value = "", ""
                else:
                    status = "TRANSFERRED_REVIEW_REQUIRED"
                    reason = "ANNOTATION_REPORTED_VALUE; REQUIREMENT_VALIDATION_PENDING"
                    evidence = ("ANNOTATION_REPORTED_VALUE: exact balloon and Char No.; REQUIREMENT_VALIDATION_PENDING; "
                                "nominal, tolerances, annotation units and conformity pending independent review")
                    if mapped_text is not None:
                        evidence = evidence.replace('exact balloon and Char No.', 'exact balloon and resolved instance assignment')
                    evidence += ("; existing Tooling preserved" if target.tooling_present
                                 else "; TOOLING_NOT_VERIFIED: blank Tooling preserved")
                    evidence += "; document identity and dimensional-unit policy checked"
                    if test_only:
                        evidence += "; TEST_ONLY: Quality confirmation pending"
                    value = token
                    writes[target.results_cell] = value
                    copied_annotations.add(payload_index)
                    transferred += 1
                    validation_review += 1
            reason = "; ".join(([reason] if reason else []) + reasons + ([] if target.results_present else issues))
            for index in text_matches:
                rows.append(_annotation_review(
                    form, report, annotation_inventory.payloads[index], index, target=target,
                    status=status, reason=reason, evidence=evidence, value=value,
                    candidate_targets=candidate_targets,
                ))
            for rec_index, rec in matches:
                rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index,
                                    status=status, reason=reason, candidate_targets=candidate_targets))
            continue
        note_only = (_normalized_characteristic(target.type_label) == "note" and not target.issue and not mapping_error and not matches
                     and not (suffix and suffix[1] in group_refs))
        if note_only:
            note_rows += 1
            existing += int(target.results_present)
            existing_notes += int(target.results_present)
            reason = f"{_NOTE_ONLY}; {_EXISTING}" if target.results_present else _NOTE_ONLY
            rows.append(_review(form, report, target=target, status="NOTE", reason=reason))
            continue
        candidates = matches or [(None, None)]
        if target.results_present:
            existing += 1
            for rec_index, rec in candidates:
                reason = _EXISTING
                if mapping_error:
                    reason += f"; INSTANCE_MAPPING_ERROR: {mapping_error}"
                if rec_index is not None:
                    if mapping_error:
                        pass
                    elif len(claims[rec_index]) > 1:
                        reason += "; " + _OWNERSHIP_CONFLICT
                    elif len(matches) > 1:
                        reason += "; " + _AMBIGUOUS_DIM
                    else:
                        retained_records.add(rec_index)
                rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index, status="KEPT_EXISTING",
                                    reason=reason))
            continue
        reason = ""
        rec_index, rec = candidates[0]
        kind = _measurement_kind(target.type_label, rec.characteristic) if rec else ""
        historical = False
        if not kind and rec and policy_test_only:
            target_kind = _normalized_characteristic(target.type_label)
            if target_kind == _normalized_characteristic(rec.characteristic):
                if target_kind in quality_decision.form_result_fallbacks:
                    kind = target_kind
                elif (target_kind, "Deviation") in quality_decision.historical_metric_columns:
                    kind, historical = target_kind, True
        geometry = kind in {"parallelism", "perpendicularity", "position", "concentricity"}
        if target.issue:
            reason = target.issue
        elif mapping_error:
            reason = f"INSTANCE_MAPPING_ERROR: {mapping_error}"
        elif target_index in ownership_collisions:
            reason = _OWNERSHIP_CONFLICT
        elif len(matches) > 1:
            reason = _AMBIGUOUS_DIM
        elif not matches:
            if suffix and suffix[1] in group_refs:
                refs = ", ".join(str(index) for index in group_refs[suffix[1]])
                reason = (f"INSTANCE_MAPPING_UNVERIFIED: parent Dim {suffix[1]} has possible family readings "
                          f"(source records {refs}); no individually verified source for {target.char_no}")
            else:
                reason = "NO_CMM_RECORD: no source record with this Char No."
        elif elements[(rec.dim_no, rec.element_no, _normalized_characteristic(rec.characteristic))] > 1:
            reason = "REPEATED_ELEMENT: independent instance identity is unverified"
        elif not kind:
            reason = "TYPE_CONFLICT_OR_UNSUPPORTED: require Diameter/Diameter, Radius or Radii/Radius, or a supported Distance pair with verified axis"
        elif not historical and not getattr(rec, "is_scalar", True):
            reason = "MULTI_COMPONENT_UNSUPPORTED: this measurement family requires a scalar Actual or metric"
        elif geometry and "=" in target.requirement:
            reason = "EQUALITY_RELATIONSHIP_UNVERIFIED: metric selection cannot establish the FAIR equality relationship"
        elif target.tooling_present and target.existing_tooling.strip().casefold() != "cmm":
            reason = "TOOLING_CONFLICT: existing Tooling is not CMM"
        candidate = None
        if not reason:
            candidate = (_geometry_candidate(target, rec, kind, historical) if geometry
                         else _scalar_candidate(target, rec, kind, quality_decision))
            reason = candidate.reason
            if not reason:
                status = candidate.validation_status
                evidence = candidate.evidence
                if policy_test_only:
                    evidence += "; TEST_ONLY: input-specific assumptions; Quality confirmation pending"
                elif test_only:
                    evidence += "; INHERITED_TEST_ONLY: earlier replay remains pending Quality; no reporting assumption supplied for this run"
                if issues:
                    unresolved += 1
                    verified_held += int(quality_pending_only)
                    rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index, status="BLOCKED",
                                        reason="; ".join(issues), evidence=evidence + "; NOT WRITTEN: document authorization pending",
                                        source_value=candidate.source_value, source_column=candidate.source_column))
                else:
                    writes[target.results_cell] = candidate.value
                    if not target.tooling_present:
                        writes[target.tooling_cell] = "CMM"
                    copied_records.add(rec_index)
                    transferred += 1
                    tolerance_review += int(candidate.tolerance_pending)
                    validation_review += int(candidate.validation_pending)
                    oot += int(candidate.out)
                    rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index,
                                        status="TRANSFERRED_REVIEW_REQUIRED" if candidate.validation_pending else "TRANSFERRED",
                                        reason=status, value=candidate.value, evidence=evidence + document_evidence,
                                        source_value=candidate.source_value, source_column=candidate.source_column))
        if reason:
            unresolved += 1
            for candidate_index, candidate_rec in candidates:
                rows.append(_review(form, report, target=target, rec=candidate_rec, rec_index=candidate_index,
                                    status="BLOCKED" if issues else "NEEDS_REVIEW", reason="; ".join([reason] + issues),
                                    source_value=candidate.source_value if candidate is not None else None,
                                    source_column=candidate.source_column if candidate is not None else None))
    unmatched = []
    for index, rec in enumerate(report.records):
        if index not in claims:
            if index in group_sources:
                targets = ", ".join(group_sources[index])
                collision = (_ANNOTATION_COLLISION + "; "
                             if rec.dim_no in annotation_inventory.by_characteristic else "")
                rows.append(_review(
                    form, report, rec=rec, rec_index=index, status="INSTANCE_MAPPING_UNVERIFIED",
                    reason=(f"{collision}INSTANCE_MAPPING_UNVERIFIED: parent Dim {rec.dim_no} is associated with possible "
                            f"Form 3 family {targets}; source record {index + 1}; no individual instance assignment"),
                    candidate_targets=targets,
                ))
                continue
            detail = (
                f"Unmatched CMM reading (Dim {rec.dim_no or 'missing'}, Actual {rec.actual or 'missing'}, "
                f"PDF page {rec.page}, CMM line {rec.line_no})"
            )
            reason = (
                "has no Form 3 destination (NO_FORM3_DESTINATION)"
                if rec.dim_no else "has no Dim number (MISSING_DIM_NUMBER)"
            )
            message = f"{detail} {reason}."
            unmatched.append(message)
            rows.append(_review(form, report, rec=rec, rec_index=index, status="NEEDS_REVIEW", reason=message))
    orphan_annotations = annotation_inventory.payloads.keys() - associated_annotations
    for index, annotation in enumerate(annotations, 1):
        if index in orphan_annotations:
            rows.append(_annotation_review(
                form, report, annotation, index, status="NEEDS_REVIEW",
                reason="ANNOTATION_ORPHAN: no Form 3 destination for this balloon text",
            ))
        rows.append(_annotation_review(form, report, annotation, index, status="ANNOTATION",
                                       reason=annotation.reason))
    for issue in issues:
        rows.append(_review(form, report, status="BLOCKED", reason=issue))
    for warning in warnings:
        rows.append(_review(form, report, status="WARNING", reason=warning))
    for parent, error in mappings.errors.items():
        row = _review(form, report, status="MAPPING_ERROR", reason=f"INSTANCE_MAPPING_ERROR: parent {parent}: {error}")
        row["Char No."] = parent
        rows.append(row)
    mapping_assignments = []
    for target, evidence in mappings.evidence.items():
        # The reported verdict owns its whole group. Do not also serialize a
        # compatible individual mapping as a second owner of that same source.
        if target in group_passes.groups:
            continue
        source_index = (mappings.machine[target] + 1 if evidence.source_kind == "machine"
                        else mappings.annotations[target])
        assignment = {"target": target, "source_index": source_index,
                      "parent": evidence.parent, "policy": evidence.policy,
                      "reference": evidence.reference, "source_kind": evidence.source_kind}
        mapping_assignments.append(assignment)
        for row in rows:
            key = "Source record" if evidence.source_kind == "machine" else "Source annotation"
            if row.get("Char No.") == target and row.get(key) == source_index and row.get("Destination"):
                row.update({"Instance mapping": evidence.policy, "Mapping parent": evidence.parent,
                            "Mapping reference": evidence.reference})
                row["Validation"] = row.get("Validation", "") + (
                    f"; INSTANCE_MAPPING_APPLIED: {evidence.policy}; parent {evidence.parent}; reference {evidence.reference}"
                )
    unmatched_count = len(unmatched)
    instance_mapping_count = len(group_sources) + len(grouped_annotations - copied_annotations - retained_annotations)
    # One reported group verdict may be copied to new targets while other
    # targets already contain values. Count its source identity only once.
    retained_annotations -= copied_annotations
    source_total = len(report.records) + len(annotation_inventory.payloads)
    source_copied = len(copied_records) + len(copied_annotations)
    source_retained = len(retained_records) + len(retained_annotations)
    source_orphans = unmatched_count + len(orphan_annotations)
    target_total = len(form.targets) - note_rows
    target_existing = existing - existing_notes
    target_blank = target_total - transferred - target_existing
    coverage = {
        "status": "COMPLETE" if source_copied == source_total and transferred == target_total and not issues and not mappings.errors else "INCOMPLETE",
        "machine_records": len(report.records),
        "annotation_payloads": len(annotation_inventory.payloads),
        "source_total": source_total,
        "source_copied": source_copied,
        "source_retained_unverified": source_retained,
        "source_held": source_total - source_copied - source_retained - source_orphans,
        "source_orphans": source_orphans,
        "target_total": target_total,
        "target_written": transferred,
        "target_existing": target_existing,
        "target_blank": target_blank,
        "note_rows": note_rows,
    }
    target_label = "target" if unresolved == 1 else "targets"
    reading_label = "reading" if unmatched_count == 1 else "readings"
    summary = (
        f"{transferred} transferred; {unresolved} unresolved Form 3 {target_label}; "
        f"{unmatched_count} unmatched CMM {reading_label}; "
        f"{existing} existing retained; {oot} out of tolerance"
    )
    if verified_held:
        summary += f"; {verified_held} locally verified measurement candidates held pending Quality"
    if tolerance_review:
        summary += f"; {tolerance_review} transferred with tolerance unverified"
    if validation_review:
        summary += f"; {validation_review} transferred requiring validation review"
    if instance_mapping_count:
        summary += f"; {instance_mapping_count} source readings associated with a family but instance mapping unverified"
    if test_only:
        summary = "TEST ONLY — Quality confirmation pending; " + summary
    if mappings.errors:
        summary += f"; {len(mappings.errors)} instance mapping rule errors"
    summary += (
        f" | Coverage {coverage['status']} — {source_total} source items "
        f"({coverage['machine_records']} machine records, {coverage['annotation_payloads']} balloon text payloads), "
        f"{source_copied} copied this run, {source_retained} retained unverified, "
        f"{coverage['source_held']} held, {source_orphans} orphans. "
        f"{target_total} measurement targets, {transferred} newly written, "
        f"{target_existing} existing populated, {target_blank} blank/unresolved. {note_rows} excluded note rows."
    )
    metadata = {
        "report": report.source, "report_sha256": report.sha256, "workbook_sha256": form.sha256,
        "rule": RULE, "identity": "BLOCKED" if issues else ("TEST_ONLY_ASSUMPTIONS" if policy_test_only else "MATCHED (see warnings)"),
        "status": "BLOCKED" if issues else ("TEST_ONLY" if test_only else "DRAFT"), "summary": summary,
        "transferred": str(transferred), "held": str(unresolved), "existing": str(existing), "oot": str(oot),
        "unmatched_sources": str(unmatched_count), "verified_held": str(verified_held),
        "tolerance_review": str(tolerance_review),
        "test_only": str(test_only).lower(), "validation_review": str(validation_review),
        "instance_mapping_review": str(instance_mapping_count),
        "instance_mapping_errors": str(len(mappings.errors)),
        "instance_mapping_assignments": json.dumps(mapping_assignments, sort_keys=True),
        "group_pass_assignments": json.dumps([
            {"parent": group.parent, "source_index": group.annotation_index,
             "targets": list(group.targets), "policy": "reported-group-pass"}
            for group in {value.parent: value for value in group_passes.groups.values()}.values()
        ], sort_keys=True),
        **{f"coverage_{key}": str(value) for key, value in coverage.items()},
    }
    notes = [f"{len(annotations)} raw report annotations are traceable in CMM Review."] if annotations else []
    return DraftPlan(form.sheet_path, form.sheet_name, writes, tuple(rows), metadata,
                     tuple(unmatched + issues + warnings + notes), highlights=tuple(sorted(highlights)))


def _is_raster_candidate(path):
    import pdfplumber

    try:
        with pdfplumber.open(path) as pdf:
            if pdf.doc.encryption is not None:
                return False
            has_images = False
            for page in pdf.pages:
                text = page.extract_text() or ""
                if re.search(r"\bGEOPAK\b|^\s*Measurement Report\s*$", text, re.IGNORECASE | re.MULTILINE):
                    return False
                has_images |= bool(page.images)
            return has_images
    except Exception:
        # Keep the original parser result when the document cannot be classified.
        return False


def load_package_report(path, options, *, evidence_dir=None):
    """Keep structured input authoritative and inventory native raster profiles."""
    from .image_report import parse_meas_pdf
    from .packet_writer import _assert_report_digest, _read_digest, verify_raster_transcription
    from .parser import parse_cmm

    path = Path(path)
    digest = _read_digest(path)
    entry = next((item for item in options.raster_evidence if item.report_sha256 == digest), None)
    transcription = verify_raster_transcription(entry) if entry is not None else None
    structured = parse_cmm(path)
    _assert_report_digest(path, digest, structured.sha256)
    if (structured.records or structured.annotations or structured.identities or structured.units
            or not _is_raster_candidate(path)):
        if entry is None:
            return structured
        issue = "RASTER_PROFILE_CONFLICT: the PDF cannot use a raster transcription with this report profile."
        return replace(structured, issues=(*structured.issues, issue))

    report = parse_meas_pdf(path, transcription=transcription, evidence_dir=evidence_dir)
    _assert_report_digest(path, digest, report.sha256)
    if entry is not None:
        verify_raster_transcription(entry)
        for record in report.records:
            if record.source_verified:
                reviewed = json.loads(record.raw_text)["source_transcription"]
                if reviewed["sha256"] != entry.transcription_sha256:
                    raise ValueError("Raster transcription changed during transfer; no draft was published")
    return report


def transfer_package(form3_path, report_paths, output_path, *, options: "TransferOptions | None" = None) -> PacketOutcome:
    """Plan and save a reporting-group draft from the selected report package."""
    from .packet import plan_packet
    from .packet_models import TransferOptions
    from .packet_writer import packet_coverage, write_packet
    from .workbook import read_form3

    form3_path, output_path = Path(form3_path), Path(output_path)
    if isinstance(report_paths, (str, Path)):
        report_paths = (report_paths,)
    paths = tuple(map(Path, report_paths))
    if not paths:
        raise ValueError("Select at least one input report")
    options = TransferOptions() if options is None else options
    if type(options) is not TransferOptions:
        raise ValueError("Package transfer requires TransferOptions")
    form = read_form3(form3_path, reporting_groups=True)
    test_only = form.test_only or options.draft_test_only
    with TemporaryDirectory(prefix="am-cmm-sources-") as directory:
        reports = tuple(load_package_report(path, options, evidence_dir=Path(directory)) for path in paths)
    report_digests = tuple(report.sha256 for report in reports)
    if any(entry.report_sha256 not in report_digests for entry in options.raster_evidence):
        raise ValueError("Raster evidence report fingerprint does not match the input package")
    packet = plan_packet(form, reports, options)
    saved = write_packet(form3_path, paths, packet, output_path, _report_digests=report_digests)
    counts = packet.coverage
    written = [decision for decision in packet.decisions if decision.rendered_value is not None and not packet.blocked]
    return PacketOutcome(
        output_path=saved,
        blocked=packet.blocked,
        messages=packet.issues + packet.warnings,
        test_only=test_only,
        coverage=packet_coverage(packet),
        review_count=counts.unresolved_targets + counts.source_absent_targets + counts.existing_targets,
        transferred=counts.transferred_targets + counts.partial_targets,
        kept_existing=counts.existing_targets,
        out_of_tolerance=sum("OUT_OF_TOLERANCE" in decision.validation_flags for decision in written),
        unmatched_source_count=counts.orphan_sources,
        validation_review_count=sum(
            any(flag != "WITHIN_LIMITS" for flag in decision.validation_flags) for decision in written
        ),
        target_outcomes=packet.decisions,
    )


def transfer(form3_path, pdf_path, output_path, *, quality_decision=None, options=None):
    """Normal entry point: both clients and all journey tests call this service."""
    from .parser import parse_cmm
    from .workbook import read_form3, write_draft

    if options is not None or isinstance(pdf_path, (list, tuple)):
        if quality_decision is not None:
            raise ValueError("Legacy quality_decision cannot be combined with package transfer options")
        return transfer_package(form3_path, pdf_path, output_path, options=options)

    form3_path, pdf_path, output_path = map(Path, (form3_path, pdf_path, output_path))
    for source in (form3_path, pdf_path):
        if output_path.resolve() == source.resolve() or (output_path.exists() and output_path.samefile(source)):
            raise ValueError("Output must be a new file, distinct from both inputs")
    if output_path.exists():
        raise FileExistsError(f"Output already exists: {output_path}")
    form = read_form3(form3_path)
    report = parse_cmm(pdf_path)
    plan = plan_transfer(form, report, quality_decision=quality_decision)
    # A changed input is not the document whose identity was validated.
    if sha256(pdf_path.read_bytes()).hexdigest() != report.sha256:
        raise ValueError("PDF changed during transfer; no draft was published")
    path = write_draft(form3_path, plan, output_path)
    return TransferOutcome(
        output_path=path,
        transferred=int(plan.metadata["transferred"]),
        blocked=plan.metadata["status"] == "BLOCKED",
        messages=(plan.metadata["summary"],) + plan.messages,
        review_count=int(plan.metadata["held"]),
        kept_existing=int(plan.metadata["existing"]),
        out_of_tolerance=int(plan.metadata["oot"]),
        unmatched_source_count=int(plan.metadata["unmatched_sources"]),
        verified_held_count=int(plan.metadata["verified_held"]),
        tolerance_review_count=int(plan.metadata["tolerance_review"]),
        test_only=plan.metadata["test_only"] == "true",
        validation_review_count=int(plan.metadata["validation_review"]),
        instance_mapping_review_count=int(plan.metadata["instance_mapping_review"]),
        instance_mapping_errors=int(plan.metadata["instance_mapping_errors"]),
        coverage={key.removeprefix("coverage_"): value if key == "coverage_status" else int(value)
                  for key, value in plan.metadata.items() if key.startswith("coverage_")},
    )
