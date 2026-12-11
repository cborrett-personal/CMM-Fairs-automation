"""Deterministic diameter policy and the shared desktop/CLI transfer entry point."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
import re

RULE = "diameter-actual-mm-v1"
_NUMBER = r"\d+(?:\.\d+)?"
_DECIMAL = re.compile(r"[+-]?\d+(?:\.\d+)?\Z")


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
        return (nom, -tol, tol) if nom > 0 else None
    if unilateral:
        nom = Decimal(unilateral["nom"])
        return (nom, -Decimal(unilateral["lower"]), Decimal(unilateral["upper"])) if nom > 0 else None
    return None


def _decimal(token):
    if not isinstance(token, str) or not _DECIMAL.fullmatch(token):
        return None
    try:
        value = Decimal(token)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _destination(form, target):
    return "'" + form.sheet_name.replace("'", "''") + "'!" + target.results_cell


def _review(form, report, *, target=None, rec=None, status, reason="", value="", evidence=""):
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
        "Source column": "Actual" if rec else "",
        "Source value": rec.actual if rec else "",
        "Element No.": rec.element_no if rec else "",
        "Validation": evidence + (f"; raw record: {rec.raw_text}" if rec else ""),
        "Rule": RULE,
        "Report SHA256": report.sha256,
        "Existing value": target.existing_result if target and target.results_present else "",
    }


def plan_transfer(form, report):
    """Collect every decision before allowing the writer to touch a copied cell."""
    from .workbook import DraftPlan

    issues = list(form.issues) + list(report.issues)
    warnings = list(form.warnings) + list(report.warnings)
    for key in ("drawing", "part", "revision", "serial"):
        left, right = form.identities.get(key, ""), report.identities.get(key, "")
        if left and right and left != right:
            issues.append(f"IDENTITY_CONFLICT: {key}: workbook {left!r}; PDF {right!r}")
    common = [key for key in ("drawing", "part") if form.identities.get(key) and report.identities.get(key)]
    if not common:
        issues.append("IDENTITY_MISSING: no verified common drawing or part identifier in the Form 3 header and report")
    for key in ("revision", "serial"):
        if not form.identities.get(key) or not report.identities.get(key):
            warnings.append(f"IDENTITY_MISSING_WARNING: {key}; inspector must confirm")
    if not form.units or not report.units:
        issues.append("UNITS_UNVERIFIED: explicit workbook and report units are required")
    elif form.units != "mm" or report.units != "mm":
        issues.append(f"UNIT_CONFLICT_OR_UNSUPPORTED: workbook {form.units!r}; PDF {report.units!r}; only mm is supported")
    # Keep explanations stable when independent checks produce the same message.
    issues = list(dict.fromkeys(issues))
    warnings = list(dict.fromkeys(warnings))
    by_dim = defaultdict(list)
    for index, rec in enumerate(report.records):
        by_dim[rec.dim_no].append((index, rec))
    elements = Counter((r.element_no, r.characteristic.casefold()) for r in report.records if r.element_no)
    rows, writes, used = [], {}, set()
    transferred = unresolved = existing = oot = 0
    for target in form.targets:
        matches = by_dim.get(target.char_no, [])
        used.update(i for i, _ in matches)
        candidates = [rec for _, rec in matches] or [None]
        if target.results_present:
            existing += 1
            for rec in candidates:
                rows.append(_review(form, report, target=target, rec=rec, status="KEPT_EXISTING",
                                    reason="EXISTING_RESULT: unchanged, including zero and formulas"))
            continue
        if issues:
            unresolved += 1
            for rec in candidates:
                rows.append(_review(form, report, target=target, rec=rec, status="BLOCKED",
                                    reason="; ".join(issues)))
            continue
        reason = ""
        rec = candidates[0]
        if target.issue:
            reason = target.issue
        elif len(matches) > 1:
            reason = "AMBIGUOUS_DIM_NUMBER: multiple readings without unique instance identity"
        elif not matches:
            reason = "NO_CMM_RECORD: no source record with this Char No."
        elif elements[(rec.element_no, rec.characteristic.casefold())] > 1:
            reason = "REPEATED_ELEMENT: independent instance identity is unverified"
        elif target.type_label.strip().casefold() != "diameter" or rec.characteristic.strip().casefold() != "diameter":
            reason = "TYPE_CONFLICT_OR_UNSUPPORTED: only an explicit Diameter/Diameter pair can transfer"
        elif target.tooling_present and target.existing_tooling.strip().casefold() != "cmm":
            reason = "TOOLING_CONFLICT: existing Tooling is not CMM"
        bounds = diameter_requirement(target.requirement)
        if not reason and bounds is None:
            reason = "UNSUPPORTED_REQUIREMENT: complete diameter nominal/tolerance could not be verified"
        evidence = ""
        if not reason:
            nominal, lower, upper = bounds
            source_nominal, source_lower, source_upper = map(_decimal, (rec.nominal, rec.lower, rec.upper))
            if source_nominal != nominal:
                reason = "NOMINAL_CONFLICT: source and Form 3 nominal differ or are missing"
            elif source_lower != lower or source_upper != upper:
                reason = "TOLERANCE_CONFLICT: source and Form 3 bounds differ or are missing"
            elif _decimal(rec.actual) is None:
                reason = "ACTUAL_MISSING_OR_INVALID: Error is never substituted"
            else:
                actual = _decimal(rec.actual)
                out = actual < nominal + lower or actual > nominal + upper
                status = "OUT_OF_TOLERANCE" if out else "WITHIN_LIMITS"
                evidence = (f"identity matched ({','.join(common)}); Diameter; units mm; "
                            f"nominal {rec.nominal}; lower {rec.lower}; upper {rec.upper}; {status}")
                writes[target.results_cell] = rec.actual
                if not target.tooling_present:
                    writes[target.tooling_cell] = "CMM"
                transferred += 1
                oot += int(out)
                rows.append(_review(form, report, target=target, rec=rec, status="TRANSFERRED",
                                    reason=status, value=rec.actual, evidence=evidence))
        if reason:
            unresolved += 1
            for candidate in candidates:
                rows.append(_review(form, report, target=target, rec=candidate, status="NEEDS_REVIEW", reason=reason))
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
            message = f"{detail} {reason}."
            unmatched.append(message)
            rows.append(_review(form, report, rec=rec, status="NEEDS_REVIEW", reason=message))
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
    metadata = {
        "report": report.source, "report_sha256": report.sha256, "workbook_sha256": form.sha256,
        "rule": RULE, "identity": "BLOCKED" if issues else "MATCHED (see warnings)",
        "status": "BLOCKED" if issues else "DRAFT", "summary": summary,
        "transferred": str(transferred), "held": str(unresolved), "existing": str(existing), "oot": str(oot),
        "unmatched_sources": str(unmatched_count),
    }
    return DraftPlan(form.sheet_path, form.sheet_name, writes, tuple(rows), metadata, tuple(unmatched + issues + warnings))


def transfer(form3_path, pdf_path, output_path):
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
    plan = plan_transfer(form, report)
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
    )
