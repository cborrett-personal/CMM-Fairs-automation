"""Deterministic scalar measurement policy and shared transfer entry point."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path
import re

RULE = "scalar-actual-mm-v5"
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


def diameter_requirement(text):
    """Recognize the complete supported scalar grammar, not embedded numbers."""
    text = text.strip().replace("−", "-")
    prefix = rf"[Ø⌀]?\s*(?P<nom>{_NUMBER})\s*"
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
    symbol = {"diameter": r"[Ø⌀]?\s*", "radius": r"R\s*"}.get(kind, "")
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


def _destination(form, target):
    return "'" + form.sheet_name.replace("'", "''") + "'!" + target.results_cell


def _review(form, report, *, target=None, rec=None, rec_index=None, status, reason="", value="", evidence=""):
    source_identity = f"; source Dim {rec.dim_no or 'missing'}; element name {rec.element_name!r}" if rec else ""
    return {
        "Status": status,
        "Char No.": target.char_no if target else (rec.dim_no if rec else ""),
        "Destination": _destination(form, target) if target else "",
        "Value written": value,
        "Reason": reason,
        "Report": report.source,
        "PDF page": rec.page if rec else "",
        "CMM line": rec.line_no if rec else "",
        "Visual lines": f"{rec.visual_lines[0]}–{rec.visual_lines[1]}" if rec else "",
        "Source column": getattr(rec, "actual_column", "Actual") if rec else "",
        "Source value": rec.actual if rec else "",
        "Element No.": rec.element_no if rec else "",
        "Source record": rec_index + 1 if rec_index is not None else "",
        "CMM Dim No.": rec.dim_no if rec else "",
        "Element name": rec.element_name if rec else "",
        "Validation": evidence + source_identity + (f"; {target.requirement_evidence}" if target and getattr(target, "requirement_evidence", "") else "") + (f"; raw record: {rec.raw_text}" if rec else ""),
        "Rule": RULE,
        "Report SHA256": report.sha256,
        "Existing value": target.existing_result if target and target.results_present else "",
    }


def plan_transfer(form, report, *, quality_decision=None):
    """Collect every decision before allowing the writer to touch a copied cell."""
    from .workbook import DraftPlan

    from .quality import document_checks
    issues, warnings, common = document_checks(form, report, quality_decision)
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
        associations.append(matches)
        for source_index, _ in matches:
            claims[source_index].add(target_index)
    ownership_collisions = {index for owners in claims.values() if len(owners) > 1 for index in owners}
    elements = Counter((r.dim_no, r.element_no, _normalized_characteristic(r.characteristic))
                       for r in report.records if r.element_no)
    rows, writes, used = [], {}, set()
    annotated_keys = set()
    for annotation in getattr(report, "annotations", ()):
        label = re.fullmatch(r"#?BUB_([0-9]+[A-Za-z]?)", annotation.balloon_label)
        if label and annotation.text.strip() != annotation.balloon_label:
            annotated_keys.add(label[1].upper())
    transferred = unresolved = existing = oot = verified_held = tolerance_review = 0
    for target_index, target in enumerate(form.targets):
        matches = associations[target_index]
        used.update(i for i, _ in matches)
        candidates = matches or [(None, None)]
        if target.results_present:
            existing += 1
            for rec_index, rec in candidates:
                rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index, status="KEPT_EXISTING",
                                    reason="EXISTING_RESULT: unchanged, including zero and formulas"))
            continue
        reason = ""
        rec_index, rec = candidates[0]
        kind = _measurement_kind(target.type_label, rec.characteristic) if rec else ""
        suffix = re.fullmatch(r"([0-9]+)[A-Za-z]", target.char_no)
        if target.issue:
            reason = target.issue
        elif target_index in ownership_collisions:
            reason = "SOURCE_OWNERSHIP_CONFLICT: one source record is associated with competing Form 3 destinations"
        elif len(matches) > 1:
            reason = "AMBIGUOUS_DIM_NUMBER: multiple readings without unique instance identity"
        elif not matches:
            reason = "NO_CMM_RECORD: no source record with this Char No."
        elif target.char_no.upper() in annotated_keys or (suffix and suffix[1] in annotated_keys):
            reason = "ANNOTATED_CHARACTERISTIC_REVIEW: a balloon-labelled typed reading or note also refers to this characteristic"
        elif elements[(rec.dim_no, rec.element_no, _normalized_characteristic(rec.characteristic))] > 1:
            reason = "REPEATED_ELEMENT: independent instance identity is unverified"
        elif not kind:
            reason = "TYPE_CONFLICT_OR_UNSUPPORTED: require Diameter/Diameter, Radius or Radii/Radius, or a supported Distance pair with verified axis"
        elif not getattr(rec, "is_scalar", True):
            reason = "MULTI_COMPONENT_UNSUPPORTED: a diameter, distance or radius requires a scalar Actual"
        elif target.tooling_present and target.existing_tooling.strip().casefold() != "cmm":
            reason = "TOOLING_CONFLICT: existing Tooling is not CMM"
        requirement_parser = {"distance": distance_requirement, "radius": radius_requirement}.get(kind, diameter_requirement)
        bounds = requirement_parser(target.requirement)
        nominal_without_tolerance = plain_nominal(target.requirement, kind) if bounds is None else None
        nominal_only = nominal_without_tolerance is not None
        if not reason and bounds is None and not nominal_only:
            reason = f"UNSUPPORTED_REQUIREMENT: complete positive {kind} nominal/tolerance could not be verified"
        evidence = ""
        if not reason:
            nominal, lower, upper = bounds if bounds is not None else (nominal_without_tolerance, None, None)
            source_nominal, source_lower, source_upper = (
                _decimal(token) for token in (rec.nominal, rec.lower, rec.upper)
            )
            source_actual = _decimal(rec.actual)
            if source_nominal != nominal:
                reason = "NOMINAL_CONFLICT: source and Form 3 nominal differ or are missing"
            elif not nominal_only and (source_lower != lower or source_upper != upper):
                reason = "TOLERANCE_CONFLICT: source and Form 3 bounds differ or are missing"
            elif source_actual is None:
                reason = "ACTUAL_MISSING_OR_INVALID: Error is never substituted"
            elif (kind in {"distance", "radius"} or nominal_only) and not _distance_sign_verified(rec, source_actual, source_nominal):
                reason = f"{kind.upper()}_SIGN_UNVERIFIED: require nonnegative Actual and exact printed Actual - Nominal = Deviation; no sign conversion"
            else:
                actual = source_actual
                if nominal_only:
                    out = False
                elif kind in {"distance", "radius"}:
                    # The verified printed difference avoids rounding a limit
                    # when a small tolerance is added to a large nominal.
                    deviation = _decimal(rec.deviation)
                    out = deviation < lower or deviation > upper
                else:
                    # Diameter's existing fully specified path does not require
                    # Deviation. Derive the exact difference from fixed tokens.
                    with localcontext() as context:
                        context.prec = max(28, len(rec.actual) + len(rec.nominal) + 2)
                        difference = actual - nominal
                    out = difference < lower or difference > upper
                status = "TOLERANCE_NOT_VERIFIED" if nominal_only else ("OUT_OF_TOLERANCE" if out else "WITHIN_LIMITS")
                if nominal_only:
                    evidence = (f"LOCAL_NOMINAL_MATCH_VERIFIED: Dim/Char, {kind.title()}, scalar Actual; "
                                f"nominal {rec.nominal}; FAIR requirement {target.requirement!r}; TOLERANCE_NOT_VERIFIED; "
                                f"no FAIR conformity assessment; source limits lower {rec.lower}, upper {rec.upper} are evidence only")
                else:
                    evidence = (f"LOCAL_{kind.upper()}_VERIFIED: Dim/Char, {kind.title()}, scalar Actual; "
                                f"nominal {rec.nominal}; lower {rec.lower}; upper {rec.upper}; {status}")
                if kind in {"distance", "radius"} or nominal_only:
                    evidence += f"; SIGN_VERIFIED: nonnegative Actual; printed Deviation {rec.deviation} equals Actual - Nominal"
                if issues:
                    unresolved += 1
                    verified_held += int(quality_pending_only)
                    rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index, status="BLOCKED",
                                        reason="; ".join(issues), evidence=evidence + "; NOT WRITTEN: document authorization pending"))
                else:
                    writes[target.results_cell] = rec.actual
                    if not target.tooling_present:
                        writes[target.tooling_cell] = "CMM"
                    transferred += 1
                    tolerance_review += int(nominal_only)
                    oot += int(out)
                    rows.append(_review(form, report, target=target, rec=rec, rec_index=rec_index, status="TRANSFERRED_REVIEW_REQUIRED" if nominal_only else "TRANSFERRED",
                                        reason=status, value=rec.actual, evidence=evidence + "; document identity and units verified"))
        if reason:
            unresolved += 1
            for candidate_index, candidate in candidates:
                rows.append(_review(form, report, target=target, rec=candidate, rec_index=candidate_index,
                                    status="BLOCKED" if issues else "NEEDS_REVIEW", reason="; ".join([reason] + issues)))
    unmatched = []
    for index, rec in enumerate(report.records):
        if index not in used:
            detail = (
                f"Unmatched CMM reading (Dim {rec.dim_no or 'missing'}, Actual {rec.actual or 'missing'}, "
                f"PDF page {rec.page}, CMM line {rec.line_no})"
            )
            reason = (
                "has no Form 3 destination (NO_FORM3_DESTINATION)"
                if rec.dim_no else "has no Dim number (MISSING_DIM_NUMBER)"
            )
            if rec.dim_no in suffix_candidates:
                possible = ", ".join(dict.fromkeys(suffix_candidates[rec.dim_no]))
                reason = ("has no verified instance link (MISSING_INSTANCE_IDENTITY); "
                          f"UNVERIFIED possible Form 3 keys: {possible}")
            message = f"{detail} {reason}."
            unmatched.append(message)
            rows.append(_review(form, report, rec=rec, rec_index=index, status="NEEDS_REVIEW", reason=message))
    annotations = getattr(report, "annotations", ())
    for annotation in annotations:
        rows.append({
            "Status": "ANNOTATION", "Char No.": annotation.balloon_label,
            "Report": report.source, "PDF page": annotation.page,
            "Visual lines": f"{annotation.visual_lines[0]}–{annotation.visual_lines[-1]}",
            "Source value": annotation.text, "Reason": annotation.reason,
            "Source column": "Annotation (not a machine Actual)", "Rule": RULE,
            "Report SHA256": report.sha256,
        })
    for issue in issues:
        rows.append(_review(form, report, status="BLOCKED", reason=issue))
    for warning in warnings:
        rows.append(_review(form, report, status="WARNING", reason=warning))
    unmatched_count = len(unmatched)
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
    metadata = {
        "report": report.source, "report_sha256": report.sha256, "workbook_sha256": form.sha256,
        "rule": RULE, "identity": "BLOCKED" if issues else "MATCHED (see warnings)",
        "status": "BLOCKED" if issues else "DRAFT", "summary": summary,
        "transferred": str(transferred), "held": str(unresolved), "existing": str(existing), "oot": str(oot),
        "unmatched_sources": str(unmatched_count), "verified_held": str(verified_held),
        "tolerance_review": str(tolerance_review),
    }
    notes = [f"{len(annotations)} report annotations retained in CMM Review; none written as machine Actual values"] if annotations else []
    return DraftPlan(form.sheet_path, form.sheet_name, writes, tuple(rows), metadata, tuple(unmatched + issues + warnings + notes))


def transfer(form3_path, pdf_path, output_path, *, quality_decision=None):
    """Normal entry point: both clients and all journey tests call this service."""
    from .parser import parse_cmm
    from .workbook import read_form3, write_draft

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
    )
