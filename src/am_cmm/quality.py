"""Input-bound Quality decisions or explicitly labelled TEST ONLY assumptions."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

from .instances import InstanceMapping, load_instance_mappings, validate_instance_mappings


@dataclass(frozen=True)
class QualityDecision:
    workbook_sha256: str
    report_sha256: str
    reference: str
    dimensional_units: str | None = None
    serial_pair: tuple[str, str] | None = None
    purpose: str = "quality"
    distance_reporting: str = "preserve"
    form_result_fallbacks: tuple[str, ...] = ()
    historical_metric_columns: tuple[tuple[str, str], ...] = ()
    reference_nominals: bool = False
    instance_mappings: tuple[InstanceMapping, ...] = ()

    def __post_init__(self):
        if any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)
               for v in (self.workbook_sha256, self.report_sha256)):
            raise ValueError("Quality decision requires both SHA-256 input fingerprints")
        if not isinstance(self.reference, str) or not self.reference.strip():
            raise ValueError("Quality decision requires a documented decision reference")
        if not isinstance(self.purpose, str) or self.purpose not in {"quality", "test-only"}:
            raise ValueError("Decision purpose must be quality or test-only")
        if not isinstance(self.distance_reporting, str) or self.distance_reporting not in {"preserve", "magnitude"}:
            raise ValueError("Unknown distance reporting convention")
        if type(self.reference_nominals) is not bool:
            raise ValueError("reference_nominals must be an explicit boolean")
        if (not isinstance(self.form_result_fallbacks, tuple)
                or any(not isinstance(v, str) for v in self.form_result_fallbacks)):
            raise ValueError("Form result rules must be a tuple of supported control names")
        forms = tuple(v.casefold().strip() for v in self.form_result_fallbacks)
        if len(set(forms)) != len(forms) or set(forms) - {"parallelism", "perpendicularity"}:
            raise ValueError("Only explicit Parallelism/Perpendicularity form fallback rules are supported")
        object.__setattr__(self, 'form_result_fallbacks', forms)
        if (not isinstance(self.historical_metric_columns, tuple)
                or any(not isinstance(pair, tuple) or len(pair) != 2
                       or any(not isinstance(v, str) for v in pair) for pair in self.historical_metric_columns)):
            raise ValueError("Historical metric rules must be pairs of control name and printed column")
        metrics = tuple((family.casefold().strip(), column) for family, column in self.historical_metric_columns)
        if (len({family for family, _ in metrics}) != len(metrics)
                or any(family not in {"position", "concentricity"} or column != "Deviation" for family, column in metrics)):
            raise ValueError("Historical Position/Concentricity tests support only explicit printed Deviation")
        object.__setattr__(self, 'historical_metric_columns', metrics)
        reporting = self.distance_reporting != "preserve" or forms or metrics or self.reference_nominals
        if reporting and self.purpose != "test-only":
            raise ValueError("Unapproved reporting conventions require purpose test-only; production Quality approval is pending")
        if self.dimensional_units not in (None, "mm"):
            raise ValueError("Only an explicit millimetre Quality decision is supported")
        if self.serial_pair is not None and (
            not isinstance(self.serial_pair, tuple) or len(self.serial_pair) != 2
            or any(not isinstance(v, str) or not v.strip() for v in self.serial_pair)
        ):
            raise ValueError("Quality serial_pair must contain the exact FAIR and report serials")
        validate_instance_mappings(self.instance_mappings)
        if (self.dimensional_units is None and self.serial_pair is None and not reporting
                and not self.instance_mappings and self.purpose != 'test-only'):
            raise ValueError("Quality decision must record at least one confirmed convention")

    def validate_fingerprints(self, workbook_sha256, report_sha256):
        if (self.workbook_sha256, self.report_sha256) != (workbook_sha256, report_sha256):
            raise ValueError("Quality decision fingerprint does not match these exact input files")

def _unique_json_fields(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"Duplicate JSON field {name!r} in Quality decision")
        fields[name] = value
    return fields


def load_quality_decision(path: Path) -> QualityDecision:
    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_json_fields)
    allowed = {"workbook_sha256", "report_sha256", "reference", "dimensional_units", "serial_pair",
               "purpose", "distance_reporting", "form_result_fallbacks", "historical_metric_columns", "reference_nominals",
               "instance_mappings"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("Unrecognized Quality decision fields")
    if data.get("serial_pair") is not None:
        if not isinstance(data["serial_pair"], list):
            raise ValueError("Quality serial_pair must be a JSON array")
        data["serial_pair"] = tuple(data["serial_pair"])
    if 'form_result_fallbacks' in data:
        if not isinstance(data['form_result_fallbacks'], list):
            raise ValueError('Form fallback rules must be a JSON array')
        data['form_result_fallbacks'] = tuple(data['form_result_fallbacks'])
    if 'historical_metric_columns' in data:
        value = data['historical_metric_columns']
        if isinstance(value, dict):
            data['historical_metric_columns'] = tuple(value.items())
        elif isinstance(value, list) and all(isinstance(pair, list) and len(pair) == 2 for pair in value):
            data['historical_metric_columns'] = tuple(tuple(pair) for pair in value)
        else:
            raise ValueError('Historical metric rules must be a JSON object')
    if 'instance_mappings' in data:
        data['instance_mappings'] = load_instance_mappings(data['instance_mappings'])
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
    test_only = decision is not None and decision.purpose == 'test-only'
    for key in ("drawing", "part", "revision", "serial"):
        left, right = form.identities.get(key, ""), report.identities.get(key, "")
        if left and right and left != right:
            if key == "serial" and left.casefold() == "n/a" and right.casefold() != "n/a":
                if decision and decision.serial_pair == (left, right):
                    applied.append("same-article serial pair assumed for TEST ONLY" if test_only else "exact non-applicable FAIR/report serial pair confirmed")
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
            applied.append("absent dimensional units assumed mm for TEST ONLY" if test_only else "absent dimensional units confirmed as mm for these input files")
        else:
            issues.append("UNITS_UNVERIFIED: absent dimensional units require a documented millimetre decision for both inputs")
    if decision:
        prefix = 'TEST_ONLY_ASSUMPTIONS: Quality confirmation PENDING; not for production or sign-off' if test_only else 'QUALITY_RECORD'
        policies = (f"; reporting: distance={decision.distance_reporting}, form={decision.form_result_fallbacks}, "
                    f"historical metrics={decision.historical_metric_columns}, reference nominals={decision.reference_nominals}") if test_only else ''
        warnings.append(f"{prefix}: {decision.reference}; workbook SHA-256 {form.sha256}; report SHA-256 {report.sha256}; applied: {', '.join(applied) or 'no exception applied'}{policies}")
    return list(dict.fromkeys(issues)), list(dict.fromkeys(warnings)), common
