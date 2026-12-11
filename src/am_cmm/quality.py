"""Explicit, fingerprint-bound records of decisions made by A&M Quality."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

@dataclass(frozen=True)
class QualityDecision:
    workbook_sha256: str
    report_sha256: str
    reference: str
    dimensional_units: str | None = None
    serial_pair: tuple[str, str] | None = None

    def __post_init__(self):
        if any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)
               for v in (self.workbook_sha256, self.report_sha256)):
            raise ValueError("Quality decision requires both SHA-256 input fingerprints")
        if not isinstance(self.reference, str) or not self.reference.strip():
            raise ValueError("Quality decision requires a documented decision reference")
        if self.dimensional_units not in (None, "mm"):
            raise ValueError("Only an explicit millimetre Quality decision is supported")
        if self.serial_pair is not None and (
            not isinstance(self.serial_pair, tuple) or len(self.serial_pair) != 2
            or any(not isinstance(v, str) or not v.strip() for v in self.serial_pair)
        ):
            raise ValueError("Quality serial_pair must contain the exact FAIR and report serials")
        if self.dimensional_units is None and self.serial_pair is None:
            raise ValueError("Quality decision must record at least one confirmed convention")

    def validate_fingerprints(self, workbook_sha256, report_sha256):
        if (self.workbook_sha256, self.report_sha256) != (workbook_sha256, report_sha256):
            raise ValueError("Quality decision fingerprint does not match these exact input files")

def load_quality_decision(path: Path) -> QualityDecision:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    allowed = {"workbook_sha256", "report_sha256", "reference", "dimensional_units", "serial_pair"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("Unrecognized Quality decision fields")
    if data.get("serial_pair") is not None:
        if not isinstance(data["serial_pair"], list):
            raise ValueError("Quality serial_pair must be a JSON array")
        data["serial_pair"] = tuple(data["serial_pair"])
    try:
        return QualityDecision(**data)
    except TypeError as error:
        raise ValueError("Missing or invalid Quality decision fields") from error


def document_checks(form, report, decision):
    if decision is not None:
        decision.validate_fingerprints(form.sha256, report.sha256)
    issues = list(form.issues) + list(report.issues)
    warnings = list(form.warnings) + list(report.warnings)
    applied = []
    for key in ("drawing", "part", "revision", "serial"):
        left, right = form.identities.get(key, ""), report.identities.get(key, "")
        if left and right and left != right:
            if key == "serial" and left.casefold() == "n/a" and right.casefold() != "n/a":
                if decision and decision.serial_pair == (left, right):
                    applied.append("exact non-applicable FAIR/report serial pair confirmed")
                else:
                    issues.append("SERIAL_QUALITY_REQUIRED: non-applicable FAIR serial and numbered CMM serial require a documented same-article decision")
            else:
                issues.append(f"IDENTITY_CONFLICT: {key}: workbook {left!r}; PDF {right!r}")
    common = [key for key in ("drawing", "part") if form.identities.get(key) and report.identities.get(key)]
    if not common:
        issues.append("IDENTITY_MISSING: no verified common drawing or part identifier in the Form 3 header and report")
    for key in ("revision", "serial"):
        if not form.identities.get(key) or not report.identities.get(key):
            warnings.append(f"IDENTITY_MISSING_WARNING: {key}; inspector must confirm")
    units = (form.units, report.units)
    if any(v and v != "mm" for v in units):
        issues.append(f"UNIT_CONFLICT_OR_UNSUPPORTED: workbook {form.units!r}; PDF {report.units!r}; only mm is supported")
    elif not all(units):
        if decision and decision.dimensional_units == "mm":
            applied.append("absent dimensional units confirmed as mm for these input files")
        else:
            issues.append("UNITS_UNVERIFIED: absent dimensional units require a documented millimetre decision for both inputs")
    if decision:
        warnings.append(f"QUALITY_RECORD: {decision.reference}; workbook SHA-256 {form.sha256}; report SHA-256 {report.sha256}; applied: {', '.join(applied) or 'no exception applied'}")
    return list(dict.fromkeys(issues)), list(dict.fromkeys(warnings)), common
