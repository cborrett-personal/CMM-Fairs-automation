"""Select report readings for a Form 3 draft without modifying any input."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
import json
import re

from .models import Measurement, ParsedReport, ReportAnnotation
from .packet_models import (
    PacketCoverage, PacketPlan, Selection, SourceEvidence, SourceRef, TargetDecision, TransferOptions,
)
from .parser import balloon_number
from .workbook import Form3, Target


_KEY = re.compile(r"([0-9]+)([A-Z]?)", re.ASCII)
_PARENT = re.compile(r"[0-9]+")
_HASH = re.compile(r"[0-9a-f]{64}")
_CELL = re.compile(r"[A-Z]{1,3}[1-9][0-9]*")
_BASELINE_UNITS_OMISSION = re.compile(r"PDF page [1-9][0-9]*: missing explicit report units\.")
_INVALID_UNITS_FIELD = re.compile(r"PDF page [1-9][0-9]*(?:, line [0-9]+)?: (?:invalid|conflicting) units\b", re.IGNORECASE)
_UNSIGNED_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_NUMBER = r"[+\-−]?" + _UNSIGNED_NUMBER
_DECIMAL = re.compile(_NUMBER)
_PASS = re.compile(r"PASS(?:\s*[X×]\s*([1-9][0-9]*))?", re.IGNORECASE)
_QUANTITY_SUFFIX = r"\s*(?:-\s*)?(?:OFF|PLCS?|PLACES)\b"
_CHAMFER_TEXT = re.compile(
    rf"\+?(?P<length>{_UNSIGNED_NUMBER})\s*(?:mm)?\s*[X×]\s*"
    rf"\+?(?P<angle>{_UNSIGNED_NUMBER})\s*(?P<unit>°)?", re.IGNORECASE,
)
_UNABLE = re.compile(
    r"UNABLE(?: TO MEASURE| TO CHECK(?:\s+(?:#?BUB[\s_]+)?([0-9]+)"
    r"(?:\s*[-–—]\s*(?:#?BUB[\s_]+)?([0-9]+))?)?)?", re.IGNORECASE,
)
_LENGTHS = {"diameter", "distance", "radius", "depth", "width", "pcd"}
_CONTROLS = {"parallelism", "perpendicularity", "flatness", "roundness", "runout", "total runout"}
_MAPPED_CONTROLS = {"position", "concentricity", "plane", "profile"}
_CONTROL_ALIASES = {("distance", "profile"), ("flatness", "plane"), ("plane", "flatness")}
_QUALITATIVE = {"thread", "visual"}
_FINAL_RESULT_HOLDS = {"GDT_AXIS_COMPONENT_NOT_FINAL_RESULT", "PROFILE_FINAL_RESULT_NOT_ESTABLISHED",
                       "COMPOSITE_SEGMENT_MAPPING_REQUIRED", "STANDALONE_DATUM_NO_MEASUREMENT",
                       "SURFACE_ATTRIBUTE_METHOD_UNVERIFIED", "SURFACE_PARAMETER_CONFLICT"}
_ALIASES = {
    "radii": "radius", "parralellism": "parallelism", "perpendicular": "perpendicularity",
    "surface finish": "surface", "surface roughness": "surface", "run-out": "runout",
    "total run-out": "total runout", "circular runout": "runout", "circularity": "roundness",
    "notes": "note", "dia/depth": "diameter/depth",
    "pitch circle diameter": "pcd", "formula calculation": "formula",
    "pitch diameter": "thread pitch diameter",
}
_MEAS_CONTROLS = {
    "TP": "position", "FL": "flatness", "RN": "roundness", "PERPENDICULARITY": "perpendicularity",
    "PARALLELISM": "parallelism", "CYLINDRICITY": "cylindricity",
}
_MEAS_NATIVE_KINDS = {
    "D": "diameter", "R": "radius", "PR": "radius", "A": "angle", "PA": "angle",
    "X": "distance", "Y": "distance", "Z": "distance", **_MEAS_CONTROLS,
}
_MEAS_CONTROL_CODES = {
    "fcperp": "perpendicularity", "fcfperp": "perpendicularity",
    "fcpara": "parallelism", "fcfpara": "parallelism", "fcparl": "parallelism", "fcfparl": "parallelism",
    "fccyl": "cylindricity", "fcfcyl": "cylindricity", "fccyly": "cylindricity", "fcfcyly": "cylindricity",
}
_MEAS_CONTROL_KINDS = set(_MEAS_CONTROLS.values()) | _CONTROLS
_MEAS_SCALAR_FEATURE = re.compile(r"(dist|distance|width)(?:[0-9]+| [a-z]?[0-9]+| [a-z])?(?: - .+)?")


@dataclass(frozen=True)
class _Item:
    evidence: SourceEvidence
    source: Measurement | ReportAnnotation
    report_order: int
    marker: bool = False

    @property
    def key(self):
        evidence = self.evidence
        return evidence.report_sha256, evidence.kind, evidence.source_index

    @property
    def order(self):
        return self.report_order, self.evidence.page, self.evidence.visual_lines, self.evidence.source_index

    @property
    def parent(self):
        if self.evidence.actual_column == "MEAS" or self.evidence.kind == "raster_block":
            return ""
        if isinstance(self.source, Measurement):
            return self.source.dim_no if _PARENT.fullmatch(self.source.dim_no) else ""
        return balloon_number(self.source.balloon_label) or ""


@dataclass(frozen=True)
class _Choice:
    selection: Selection
    meaning: str
    tooling: str | None
    partial: bool = False
    primary_component: bool = True


def _decimal(token):
    return Decimal(token.replace("−", "-")) if _DECIMAL.fullmatch(token) else None


def _kind(label):
    base = " ".join(label.casefold().split())
    return _ALIASES.get(base, base)


def _family(label):
    kind = _kind(label)
    axis = re.fullmatch(r"(distance|position|angle) ([xyz])", kind)
    if axis:
        return axis.groups()
    plane = re.fullmatch(r"(xy|yz|zx)-angle", kind)
    return ("angle", plane[1]) if plane else (kind, "")


def _standalone_datum(target):
    return (_kind(target.type_label) in {'datum', 'datum flag', 'datum identifier'}
            and re.fullmatch(r'-\s*[A-Z]{1,3}\s*-|\[[A-Z]{1,3}\]|[A-Z]', target.requirement.strip()))


def _target_parts(key):
    match = _KEY.fullmatch(key)
    return match.groups() if match else ("", "")


def _active_article(form, reports, options, issues, warnings):
    mappings = {mapping.report_sha256: mapping.article for mapping in options.report_articles}
    identities = {report.sha256: report.identities.get("serial", "").strip() for report in reports}
    workbook_serial = form.identities.get("serial", "").strip()
    if set(mappings) - identities.keys():
        issues.append("REPORT_ARTICLE_UNKNOWN_REPORT: a mapping refers to a missing input")
    known = {mappings.get(key, value) for key, value in identities.items() if mappings.get(key, value)}
    fallback = options.selected_article or workbook_serial
    if len(reports) == 1:
        fallback = fallback or "Unlabelled article"
    elif any(not serial and key not in mappings for key, serial in identities.items()):
        issues.append("ARTICLE_MAPPING_REQUIRED: multiple reports include an unlabelled article")
    assignments = {key: mappings.get(key, value or fallback) for key, value in identities.items()}
    article = options.selected_article
    if not article:
        article = (workbook_serial if workbook_serial in known else
                   next(iter(known)) if len(known) == 1 else fallback if not known else "")
    if not article or article not in assignments.values():
        issues.append("ARTICLE_SELECTION_REQUIRED: choose an article present in the package")
    active = [report for report in reports if article and assignments[report.sha256] == article]
    numeric = {identities[r.sha256] for r in active if identities[r.sha256].isascii()
               and identities[r.sha256].isdigit()}
    if len(numeric) > 1:
        issues.append("ARTICLE_SERIAL_CONFLICT: different numeric report serials cannot be combined")
    for key in ("drawing", "part", "revision"):
        verified = {
            value for owner in (form, *active)
            if (value := owner.identities.get(key, "").strip().casefold())
        }
        if len(verified) > 1:
            issues.append(f"IDENTITY_CONFLICT: competing {key} identifiers in selected package")
    for report in active:
        serial = identities[report.sha256]
        if workbook_serial and serial and workbook_serial.casefold() != serial.casefold():
            # A mapped textual setup identifier can document a common article.
            # An explicit numeric serial on the FAIR cannot be overridden.
            if (report.sha256 not in mappings or workbook_serial != article
                    or (workbook_serial.isascii() and workbook_serial.isdigit())
                    or (serial.isascii() and serial.isdigit())):
                issues.append(f"IDENTITY_CONFLICT: serial on {report.source} differs from the FAIR")
        if not any(form.identities.get(key, "").strip() and report.identities.get(key, "").strip()
                   for key in ("drawing", "part")):
            entry = f"IDENTITY_MISSING: no common labelled drawing or part for {report.source}"
            (warnings if options.pairing_confirmed else issues).append(entry)
        for key in ("drawing", "part", "revision", "serial"):
            missing = [label for owner, label in ((form, "FAIR"), (report, report.source))
                       if not owner.identities.get(key, "").strip()]
            if missing:
                warnings.append(f"IDENTITY_MISSING: {key} absent in {', '.join(missing)}")
    return article, assignments, active


def _has_invalid_units(report):
    return any(_INVALID_UNITS_FIELD.match(issue) for issue in report.issues)


def _package_checks(form, reports, options):
    issues = []
    warnings = list(form.warnings)
    for issue in form.issues:
        absent = issue.startswith(("IDENTITY_MISSING:", "WORKBOOK_METADATA_MISSING:"))
        (warnings if absent and options.pairing_confirmed else issues).append(issue)
    if not form.reporting_groups or not form.sheet_path or not _HASH.fullmatch(form.sha256):
        issues.append("UNSAFE_FORM3: a verified reporting-group Form 3 is required")
    if (options.workbook_sha256 and options.workbook_sha256 != form.sha256):
        issues.append("WORKBOOK_FINGERPRINT_MISMATCH: options belong to a different input workbook")
    unique = {}
    for report in reports:
        if not isinstance(report, ParsedReport) or not isinstance(report.sha256, str) or not _HASH.fullmatch(report.sha256):
            issues.append("INVALID_REPORT: every report must have a valid fingerprint")
            continue
        prior = unique.get(report.sha256)
        if prior is not None:
            if replace(prior, source=report.source) != report:
                issues.append("REPORT_HASH_COLLISION: duplicate hash contains conflicting parsed evidence")
            continue
        unique[report.sha256] = report
        for issue in report.issues:
            confirmed_identity = options.pairing_confirmed and issue.startswith(
                ("PDF_PAGE_IDENTITY_MISSING:", "IDENTITY_MISSING:")
            )
            confirmed_units = (options.dimensional_units == "mm" and _BASELINE_UNITS_OMISSION.fullmatch(issue)
                               and not _has_invalid_units(report))
            destination = warnings if confirmed_identity or confirmed_units else issues
            destination.append(f"{report.source}: {issue}")
        warnings.extend(f"{report.source}: {warning}" for warning in report.warnings)
        if not report.records and not any(a.text != a.balloon_label for a in report.annotations):
            issues.append(f"NO_REPORT_READINGS: {report.source}")
        origins = set()
        for source in (*report.records, *report.annotations):
            if isinstance(source, ReportAnnotation) and source.reason.startswith("RASTER_"):
                # Raster block locations and component locations use independent indexes.
                continue
            if isinstance(source, Measurement) and source.dim_no and not _PARENT.fullmatch(source.dim_no):
                issues.append(f"INVALID_SOURCE_DIM: {report.source} page {source.page}")
            if source.page < 1 or not source.visual_lines or any(line < 1 for line in source.visual_lines):
                issues.append(f"INVALID_SOURCE_LOCATION: {report.source} page {source.page}")
                continue
            origin = source.page, source.visual_lines[0]
            if origin in origins:
                issues.append(f"DUPLICATE_SOURCE_LOCATION: {report.source} page {source.page}")
            origins.add(origin)
    reports = tuple(unique.values())
    if not reports:
        issues.append("NO_REPORTS: select at least one parsed report")
    if options.report_sha256s and set(options.report_sha256s) != unique.keys():
        issues.append("REPORT_FINGERPRINT_MISMATCH: options belong to a different report package")
    if any(entry.report_sha256 not in unique for entry in options.raster_evidence):
        issues.append("RASTER_EVIDENCE_UNKNOWN_REPORT: transcription refers to a missing input")
    article, assignments, active = _active_article(form, reports, options, issues, warnings)
    for owner, label in [(form, "FAIR"), *((r, r.source) for r in active)]:
        units = owner.units.strip().casefold()
        if units and units not in {"mm", "millimeters", "millimetres"}:
            issues.append(f"UNIT_CONFLICT_OR_UNSUPPORTED: {label} prints {owner.units!r}")
        if not units:
            entry = f"UNITS_MISSING: {label} has no complete printed units"
            if options.dimensional_units == "mm" and (owner is form or not _has_invalid_units(owner)):
                warnings.append(f"{entry}; confirmed mm")
            else:
                issues.append(entry)
    if options.pairing_confirmed:
        warnings.append("PAIRING_CONFIRMED: inspector confirmed the selected workbook and report package")
    if options.reference:
        warnings.append(f"TRANSFER_OPTIONS_REFERENCE: {options.reference}")
    if options.draft_test_only or form.test_only:
        warnings.append("TEST_ONLY: draft for testing and engineering review")
    return reports, article, assignments, issues, warnings


def _inventory(reports, assignments, options):
    items = {}
    references = {entry.report_sha256: entry.reference for entry in options.raster_evidence}
    for order, report in enumerate(reports):
        common = (report.sha256, report.source, assignments[report.sha256])
        for index, r in enumerate(report.records, 1):
            raster = r.actual_column == "MEAS"
            evidence = SourceEvidence(
                *common, "machine", index, r.page, r.visual_lines, r.dim_no, r.line_no, r.element_no,
                r.element_name, r.characteristic, r.nominal, r.upper, r.lower, r.actual, r.deviation, r.error,
                r.axis, r.detail_axis, r.detail_nominal, r.detail_actual, r.raw_text, r.balloon_label,
                actual_column=r.actual_column, association_evidence=r.blank_dim_context,
                source_bbox=r.source_bbox, source_crop=r.source_crop, component=r.component,
                source_unit=r.source_unit, source_verified=r.source_verified if raster else None,
                extraction_flags=r.extraction_flags + (("OCR_VALUE_UNCERTAIN",) if raster and not r.source_verified else ()),
                source_review_reference=references.get(report.sha256, "") if raster else "",
            )
            item = _Item(evidence, r, order)
            items[item.key] = item
        for index, a in enumerate(report.annotations, 1):
            raster = a.reason.startswith("RASTER_")
            location = json.loads(a.text) if raster and a.text else {}
            evidence = SourceEvidence(*common, "raster_block" if raster else "manual", index, a.page, a.visual_lines,
                                      raw_text=a.text, balloon_label=a.balloon_label,
                                      association_evidence=a.reason, source_crop=location.get("crop", ""),
                                      source_bbox=tuple(location.get("bbox_page_pt", ())) or None)
            item = _Item(evidence, a, order, marker=raster or bool(a.balloon_label and a.text == a.balloon_label))
            items[item.key] = item
    return items


def _ref_key(ref):
    return ref.report_sha256, ref.kind, ref.source_index


def _scalar_source(record, target_kind, target_axis, explicit_role):
    source, source_axis = _family(record.characteristic)
    printed_axis = record.axis.casefold()
    multisided = bool(record.detail_axis or record.detail_nominal or record.detail_actual
                      or printed_axis not in ("", "x", "y", "z"))
    if source == "thread pitch diameter" and target_kind == "thread" and not multisided:
        return "value", False
    if source_axis in ("x", "y", "z") and printed_axis and source_axis != printed_axis:
        return "", False
    if source == "position" and source_axis:
        if (target_kind == "distance" and not multisided and target_axis in ("", source_axis)
                and printed_axis in ("", source_axis)):
            return "length", False
    if source == "formula" and target_kind in _LENGTHS | {"angle"} and not multisided:
        return "scalar", False
    if (source in _CONTROLS | _MAPPED_CONTROLS and source == target_kind
            and (source in _MAPPED_CONTROLS or not multisided)
            and (not target_axis or not multisided and target_axis == (source_axis or printed_axis))):
        return "control", False
    if explicit_role == "control" and (source, target_kind) in _CONTROL_ALIASES and not multisided:
        return "control", False
    if multisided:
        return "", False
    if explicit_role in {"profile_offset", "profile_points"} and source == "distance" and target_kind == "profile":
        return explicit_role, explicit_role == "profile_points"
    if target_kind == "diameter/depth" and source in {"diameter", "depth"}:
        return source, True
    if target_kind == "chamfer" and explicit_role == "length" and source == "distance":
        return "length", True
    if target_kind == "chamfer" and explicit_role == "angle" and source == "angle":
        return "angle", True
    if target_kind == source and source in _LENGTHS | {"angle"} and target_axis in ("", source_axis or printed_axis):
        return {"diameter": "diameter", "angle": "angle"}.get(source, "length"), False
    return "", False


def _meas_feature_kind(record):
    feature = _kind(json.loads(record.raw_text).get("feature", ""))
    if feature in _MEAS_CONTROL_KINDS:
        return feature
    if match := _MEAS_SCALAR_FEATURE.fullmatch(feature):
        return "width" if match[1] == "width" else "distance"
    code = re.sub(r"[0-9]+$", "", feature.partition(" ")[0])
    return _MEAS_CONTROL_CODES.get(code, "")


def _meas_role(component, native_kind, kind, axis):
    if not native_kind:
        return ""
    if component in {"X", "Y", "Z"}:
        if axis in ("", component.lower()):
            return {"distance": "length", "depth": "depth", "diameter/depth": "depth"}.get(kind, "")
        return ""
    if axis:
        return ""
    if component == "M" and native_kind in {"distance", "width"} and kind in {"distance", "width"}:
        return "length"
    if native_kind == "diameter" and kind == "diameter/depth":
        return "diameter"
    if native_kind == "angle" and kind == "chamfer":
        return "angle"
    if native_kind != kind:
        return ""
    if native_kind in _MEAS_CONTROL_KINDS:
        return "control"
    return {"diameter": "diameter", "angle": "angle"}.get(native_kind, "length")


def _meas_choice(item, target, options, ref, *, component_layout=False):
    record = item.source
    if not record.source_verified:
        return None, "OCR_VALUE_UNCERTAIN"
    if ref is None:
        return None, "FEATURE_MAPPING_UNVERIFIED"
    if ref.column != "MEAS":
        return None, "SOURCE_COLUMN_MISMATCH"
    if ref.source_component != record.component or not ref.source_component:
        return None, "SOURCE_COMPONENT_MISMATCH"
    if not any(entry.report_sha256 == ref.report_sha256 for entry in options.raster_evidence):
        return None, "RASTER_SOURCE_REVIEW_REQUIRED"

    kind, axis = _family(target.type_label)
    component = record.component
    context = _meas_feature_kind(record)
    native_kind = context if component == "M" else _MEAS_NATIVE_KINDS.get(component, "")
    if component in _MEAS_CONTROLS and context and context != native_kind:
        return None, "SOURCE_ROLE_UNVERIFIED"
    role = _meas_role(component, native_kind, kind, axis)
    primary = bool(role and role == ref.role)
    if component_layout and not primary:
        role = _meas_role(component, native_kind, native_kind, "")
    if not role or ref.role != role:
        return None, "SOURCE_ROLE_UNVERIFIED"
    if record.source_unit != ("DEG" if role == "angle" else "MM"):
        return None, "SOURCE_UNIT_UNVERIFIED"

    token = record.actual
    if (value := _decimal(token)) is None:
        return None, "PRINTED_RESULT_MISSING_OR_UNSUPPORTED"
    if ref.transform == "magnitude" and role not in {"length", "diameter", "depth"}:
        return None, "SOURCE_TRANSFORM_UNSUPPORTED"
    if value < 0 and role == "control":
        return None, "PRINTED_RESULT_MISSING_OR_UNSUPPORTED"
    rendered = token.lstrip("-−") if ref.transform == "magnitude" else token
    rule = "EXPLICIT_MEAS_COMPONENT_LAYOUT" if component_layout else "EXPLICIT_MEAS_FEATURE_BINDING"
    selection = Selection(ref, "MEAS", role, token, rendered, rule)
    compound_flags = ("COMPOUND_REQUIREMENT_VALIDATION_PENDING",)
    if role == "control":
        flags = compound_flags if component_layout else _validate(target, selection)
    else:
        # The heading already expresses the sign of -TOL. Normalize only the
        # comparison record so the published source evidence keeps the ink.
        lower = _decimal(record.lower)
        upper = _decimal(record.upper)
        lower_token = "-" + record.lower.lstrip("+") if lower is not None and lower > 0 else record.lower
        unsupported_sign = upper is not None and upper < 0
        program = replace(record, lower=lower_token, upper="" if unsupported_sign else record.upper)
        flags = compound_flags if component_layout else _validate(target, selection, program)
        if unsupported_sign:
            flags = (*flags, "PROGRAM_TOLERANCE_SIGN_UNVERIFIED")
        elif _printed_program_oot(program, token):
            flags = (*flags, "PROGRAM_OUT_OF_TOLERANCE")
    partial = component_layout or kind in {"diameter/depth", "chamfer"}
    meaning = f"{native_kind if component_layout else kind}:{role}"
    return _Choice(replace(selection, validation_flags=flags), meaning, "CMM", partial, primary), ""


def _pcd_feature(record):
    """A pitch-circle name identifies the measured feature, not a hole on it."""
    name = re.sub(r'[_-]+', ' ', record.element_name).casefold()
    return bool(re.search(r'(?<![a-z])pcd(?![a-z])|\bpitch\s+circle\b', name)
                and not re.search(r'\b(?:holes?|bore|drill)\b', name))


def _double_pcd_token(token):
    with localcontext() as context:
        context.prec = max(28, len(token) + 4)
        value = _decimal(token) * 2
        return format(value, '+f' if token.startswith('+') else 'f')


def _pcd_machine_choice(item, target, ref):
    record = item.source
    kind, axis = _family(record.characteristic)
    if record.actual_column != 'Actual' or ref and (ref.column != 'Actual' or ref.source_component):
        return None, 'PCD_SOURCE_COLUMN_UNVERIFIED'
    if (record.detail_axis or record.detail_nominal or record.detail_actual
            or record.axis.casefold() not in ('', axis)):
        return None, 'PCD_AXIS_MEANING_UNVERIFIED'
    transform = ref.transform if ref else 'identity'
    if transform not in ('identity', 'pcd_radius_to_diameter'):
        return None, 'PCD_TRANSFORM_UNVERIFIED'
    named = _pcd_feature(record)
    reviewed = bool(ref and transform == 'pcd_radius_to_diameter' and ref.mapping_evidence)
    definition = f'Printed feature {record.element_name!r}; measurement type {record.characteristic!r}'
    if kind == 'diameter' and not axis:
        if transform == 'pcd_radius_to_diameter':
            return None, 'PCD_DIAMETER_MUST_NOT_BE_DOUBLED'
        if not named:
            return None, 'PCD_FEATURE_NOT_IDENTIFIED'
        role, transform, evidence = 'diameter', 'identity', definition
    elif (kind == 'radius' and not axis) or (kind == 'position' and axis in ('x', 'y')):
        if not (reviewed or kind == 'radius' and named):
            return None, 'PCD_RADIUS_MAPPING_UNVERIFIED'
        role, transform = 'length', 'pcd_radius_to_diameter'
        evidence = ref.mapping_evidence if reviewed else definition
    else:
        return None, 'PCD_SOURCE_MEANING_UNVERIFIED'
    if ref and ref.role not in ('auto', 'scalar', role):
        return None, 'PCD_SOURCE_ROLE_UNVERIFIED'
    if (value := _decimal(record.actual)) is None:
        return None, 'PCD_ACTUAL_MISSING_OR_UNSUPPORTED'
    if value < 0 or (_decimal(record.nominal) is not None and _decimal(record.nominal) < 0):
        return None, 'PCD_SIZE_SIGN_UNVERIFIED'
    rendered = _double_pcd_token(record.actual) if transform == 'pcd_radius_to_diameter' else record.actual
    selector = replace(ref, role=role, transform=transform, mapping_evidence=evidence) if ref else SourceRef(
        *item.key, 'Actual', role, transform, mapping_evidence=evidence)
    rule = 'PCD_RADIUS_TO_DIAMETER' if transform == 'pcd_radius_to_diameter' else 'PCD_DIAMETER_ACTUAL'
    selection = Selection(selector, 'Actual', role, record.actual, rendered, rule,
                          conversion_factor='2' if transform == 'pcd_radius_to_diameter' else '1')
    flags = _validate(target, selection, record)
    if 'PROGRAM_REQUIREMENT_NOMINAL_CONFLICT' in flags:
        return None, 'PCD_REQUIREMENT_NOMINAL_CONFLICT'
    if _printed_program_oot(record, record.actual):
        flags = (*flags, 'PROGRAM_OUT_OF_TOLERANCE')
    if transform == 'pcd_radius_to_diameter':
        flags = (*flags, 'PCD_RADIUS_CONVERTED')
    return _Choice(replace(selection, validation_flags=flags), 'pcd:diameter', 'CMM'), ''


def _machine_choice(item, target, options, mapped_column, ref, *, component_layout=False):
    r = item.source
    target_kind, target_axis = _family(target.type_label)
    if target_kind == 'pcd':
        return _pcd_machine_choice(item, target, ref)
    if ref and ref.transform == 'pcd_radius_to_diameter':
        return None, 'PCD_TRANSFORM_TARGET_CONFLICT'
    if _standalone_datum(target):
        return None, "STANDALONE_DATUM_NO_MEASUREMENT"
    reviewed_profile_offset = False
    if target_kind == "profile" and (_family(r.characteristic)[0] == 'distance'
                                     or ref and ref.role in {"profile_offset", "profile_points"}):
        reviewed_profile_offset = bool(
            options.test_only and ref and ref.role == 'profile_offset' and ref.mapping_evidence
            and ref.transform == 'magnitude' and ref.column == 'Actual' and r.actual_column == 'Actual'
            and _family(r.characteristic) == ('distance', '') and _decimal(r.nominal) == 0
            and not any((r.axis, r.detail_axis, r.detail_nominal, r.detail_actual))
        )
        if not reviewed_profile_offset:
            return None, "PROFILE_FINAL_RESULT_NOT_ESTABLISHED"
    if re.search(r'\bCOMPOSITE\b', target.requirement, re.IGNORECASE) and not (
        ref and re.search(r'\b(?:UPPER|LOWER)\s+(?:SEGMENT|TIER)\b', target.requirement, re.IGNORECASE)
    ):
        return None, "COMPOSITE_SEGMENT_MAPPING_REQUIRED"
    if ref and ref.transform == "unresolved":
        return None, "TRANSFORM_UNVERIFIED"
    if r.actual_column == "MEAS":
        return _meas_choice(item, target, options, ref, component_layout=component_layout)
    if r.actual_column != "Actual":
        return None, "UNSUPPORTED_SOURCE_PROFILE"
    if ref and ref.source_component:
        return None, "SOURCE_COMPONENT_UNSUPPORTED"
    source_kind, _ = _family(r.characteristic)
    role, partial = _scalar_source(r, target_kind, target_axis, ref.role if ref else "")
    if not role:
        return None, "SOURCE_TYPE_OR_ROLE_UNRESOLVED"
    if ref and ref.role not in ("auto", role) and not (
        ref.role == "scalar" and role in ("length", "diameter", "depth", "angle")
    ):
        return None, "SOURCE_ROLE_MISMATCH"
    values = {"Actual": r.actual, "Error": r.error, "Deviation": r.deviation}
    column = ref.column if ref else mapped_column
    actual_required = role != "control" or (source_kind, target_kind) == ("distance", "profile")
    has_form_actual = (source_kind in _CONTROLS or target_kind in _CONTROLS) and r.actual != ""
    if actual_required or has_form_actual:
        if column == "control" and has_form_actual:
            # The control selector still requires an unambiguous printed field.
            if r.error or r.deviation or any((r.axis, r.detail_axis, r.detail_actual)):
                return None, "RESULT_COLUMN_UNRESOLVED"
            column = "Actual"
        if column and column != "Actual":
            return None, "SOURCE_COLUMN_MISMATCH"
        column = "Actual"
    elif not column:
        if target_kind in _MAPPED_CONTROLS:
            return None, "RESULT_COLUMN_UNRESOLVED"
        fallback = [name for name in ("Error", "Deviation") if values[name]]
        if len(fallback) > 1:
            return None, "RESULT_COLUMN_UNRESOLVED"
        column = fallback[0] if fallback else ""
    elif column == "control":
        printed = [name for name, value in values.items()
                   if value and (name != "Actual" or not any((r.axis, r.detail_axis, r.detail_actual)))]
        if len(printed) != 1:
            return None, "RESULT_COLUMN_UNRESOLVED"
        column = printed[0]
    token = values.get(column, "")
    if role == "control" and (_family(r.characteristic)[1] or column == "Actual" and any((
        r.axis, r.detail_axis, r.detail_actual,
    ))):
        return None, "GDT_AXIS_COMPONENT_NOT_FINAL_RESULT"
    if _decimal(token) is None:
        return None, "PRINTED_RESULT_MISSING_OR_UNSUPPORTED"
    can_use_magnitude = (role in {"length", "diameter", "depth", "scalar"} and column == "Actual"
                         and target_kind in _LENGTHS | {"diameter/depth", "chamfer"})
    transform = ref.transform if ref else "magnitude" if options.scalar_magnitude and can_use_magnitude else "identity"
    if transform == "magnitude" and not (can_use_magnitude or role == "profile_offset"):
        return None, "SOURCE_TRANSFORM_UNSUPPORTED"
    rendered = token.lstrip("-−") if transform == "magnitude" else token
    selector = ref or SourceRef(*item.key, mapped_column or column, role, transform)
    selection = Selection(selector, column, role, token, rendered,
                          'APPROVED_TEST_PROFILE_OFFSET' if reviewed_profile_offset else
                          "EXPLICIT_SOURCE_BINDING" if ref else "EXPLICIT_CONTROL_COLUMN" if mapped_column else "NUMBERED_MACHINE")
    if reviewed_profile_offset:
        flags = ('PROFILE_SUPPORTING_OFFSET_ONLY', 'PROFILE_EVALUATION_PENDING', 'TOLERANCE_NOT_VERIFIED')
    elif role == "profile_points":
        flags = ("PROFILE_AGGREGATION_UNVERIFIED", "TOLERANCE_NOT_VERIFIED")
    else:
        flags = _validate(target, selection, r)
    if source_kind == "thread pitch diameter":
        flags = (*flags, "THREAD_PITCH_DIAMETER_ONLY")
    if target_kind in {"position", "concentricity"} and column in {"Deviation", "Error"} and r.actual:
        flags = (*flags, "LEGACY_RULE_CONFLICT", "EVALUATED_CONTROL_COLUMN_CONVENTION")
    if target_kind == "angle" and "PROGRAM_REQUIREMENT_NOMINAL_CONFLICT" in flags:
        if not (ref and ref.role == "angle" and ref.transform == "identity"):
            return None, "TRANSFORM_UNVERIFIED"
    if column == "Actual" and role not in {"control", "profile_offset", "profile_points"} and _printed_program_oot(r, token):
        flags = (*flags, "PROGRAM_OUT_OF_TOLERANCE")
    return _Choice(replace(selection, validation_flags=flags), f"{target_kind}:{role}", "CMM", partial), ""


def _printed_program_oot(record, token):
    """Compare the raw reading with the printed program interval in its own sign convention."""
    tokens = (record.nominal, record.lower, record.upper, token)
    nominal, lo, hi, value = map(_decimal, tokens)
    if None in (nominal, lo, hi) or lo > hi:
        return False
    with localcontext() as context:
        context.prec = max(28, sum(map(len, tokens)) + 2)
        return not nominal + lo <= value <= nominal + hi


def _quantity(requirement):
    matches = [
        match[1] for match in re.finditer(r"(?<![\w.,])([1-9][0-9]*)" + _QUANTITY_SUFFIX, requirement, re.IGNORECASE)
        if not requirement[:match.start()].rstrip().endswith(("-", "−", "–", "—", "+"))
    ]
    return int(matches[0]) if len(matches) == 1 else None


def _manual_choice(item, target, ref):
    a = item.source
    value = a.text.strip()
    kind, _ = _family(target.type_label)
    if kind == 'pcd':
        return None, 'PCD_SOURCE_MEANING_UNVERIFIED'
    if _standalone_datum(target):
        return None, "STANDALONE_DATUM_NO_MEASUREMENT"
    if kind == 'surface' and _PASS.fullmatch(value):
        return None, "SURFACE_ATTRIBUTE_METHOD_UNVERIFIED"
    role, tooling, partial, validation = "", None, False, ()
    if _UNABLE.fullmatch(value):
        role = "unable"
    elif _PASS.fullmatch(value) and kind in _QUALITATIVE:
        role = "pass"
        if kind == "thread":
            tooling, validation = "Thread Gauge", ("INFERRED_TOOLING",)
    elif kind == "note" and value.casefold() == "noted":
        role = "note"
    elif kind == "chamfer" and (chamfer := _CHAMFER_TEXT.fullmatch(value)):
        if not (Decimal(chamfer["length"]) > 0 and 0 < Decimal(chamfer["angle"]) < 180):
            return None, "MANUAL_CHAMFER_OUT_OF_RANGE"
        role = "value"
        if not chamfer["unit"]:
            validation = ("MANUAL_ANGLE_UNIT_NOT_PRINTED",)
    elif kind == "surface" and re.fullmatch(
        rf"(?:R[az]\s*{_NUMBER}|{_NUMBER}\s*R[az])(?:\s*[µμu]m)?", value, re.IGNORECASE,
    ):
        required = re.search(r'\bR([az])(?=\b|[0-9.])', target.requirement, re.IGNORECASE)
        reported = re.search(r'R([az])', value, re.IGNORECASE)
        if required and required[1].casefold() != reported[1].casefold():
            return None, "SURFACE_PARAMETER_CONFLICT"
        role = "value"
    elif kind in _LENGTHS | {"angle", "diameter/depth"}:
        prefix = {"radius": r"R?\s*", "diameter": r"[Ø⌀ø]?\s*", "diameter/depth": r"[Ø⌀ø]\s*"}.get(kind, "")
        suffix = r"\s*°?" if kind == "angle" else r"\s*(?:mm)?"
        if re.fullmatch(prefix + _NUMBER + suffix, value, re.IGNORECASE):
            role = "diameter" if kind == "diameter/depth" else "value"
            partial = kind == "diameter/depth"
    if not role or item.marker:
        return None, "MANUAL_READING_ROLE_UNRESOLVED"
    if ref and ref.role not in ("auto", role):
        return None, "SOURCE_ROLE_MISMATCH"
    selector = ref or SourceRef(*item.key, "annotation", role)
    selection = Selection(selector, "annotation", role, a.text,
                          "CONFORMS" if role == "pass" else value,
                          "EXPLICIT_SOURCE_BINDING" if ref else "MANUAL_SOURCE")
    if role in ("value", "diameter"):
        validation = (*validation, *_validate(target, selection))
    return _Choice(replace(selection, validation_flags=validation), f"{kind}:{role}", tooling, partial), ""


def _measurement_text(text, kind):
    if kind == "angle":
        return re.sub(r"(?<=\d)\s*°(?=\s|[±+/\-]|$)", "", text)
    if kind in {"diameter", "pcd"}:
        text = re.sub(r"^[Ø⌀ø]\s*", "", text)
    if kind == "radius":
        text = re.sub(r"^[Rr]\s*", "", text)
    if kind in _LENGTHS:
        text = re.sub(r"(?<=\d)\s*mm\b", "", text, flags=re.IGNORECASE)
    return text


def _validate(target, selection, record=None):
    """Use a literal drawing-derived grammar for independent validation."""
    text = target.requirement.strip().replace("−", "-")
    if selection.role in ("unable", "note", "pass"):
        return ()
    kind, _ = _family(target.type_label)
    if kind in {"diameter/depth", "chamfer"}:
        return ("COMPOUND_REQUIREMENT", "TOLERANCE_NOT_VERIFIED")
    if text == "=":
        return ("EQUALITY_VALIDATION_PENDING", "TOLERANCE_NOT_VERIFIED")
    if re.fullmatch(r"\(.+\)|.*\bREF(?:ERENCE)?\b.*", text, re.IGNORECASE):
        return ("REFERENCE", "TOLERANCE_NOT_VERIFIED")
    if re.fullmatch(r"\[.+\]|.*\bBASIC\b.*", text, re.IGNORECASE):
        return ("BASIC", "TOLERANCE_NOT_VERIFIED")
    text = re.sub(r"\s+(?:ALONG THE GROOVE|TYP\.?)$", "", text, flags=re.IGNORECASE)
    text = re.sub(rf"(?:\s*\(\s*[0-9]+{_QUANTITY_SUFFIX}\s*\)|"
                  rf"\s+[0-9]+{_QUANTITY_SUFFIX})$", "", text, flags=re.IGNORECASE).rstrip()
    text = _measurement_text(text, kind)
    nominal = lower = upper = None
    limit = re.fullmatch(rf"({_NUMBER})\s+(MIN|MAX)", text, re.IGNORECASE)
    if selection.role in {"control", "profile_offset"} and not (limit and limit[2].upper() == "MAX"):
        return ("REQUIREMENT_DECODE_PENDING", "TOLERANCE_NOT_VERIFIED")
    pair = re.fullmatch(rf"({_NUMBER})\s*\n\s*({_NUMBER})", text)
    bilateral = re.fullmatch(rf"({_NUMBER})\s*±\s*({_NUMBER})", text)
    unilateral = re.fullmatch(rf"({_NUMBER})\s*\+\s*({_NUMBER})\s*/\s*-\s*({_NUMBER})", text)
    validation = []
    with localcontext() as context:
        program_length = sum(map(len, (record.nominal, record.lower, record.upper))) if record else 0
        context.prec = max(28, len(text) + len(selection.raw_token) + program_length + 8)
        if limit:
            if limit[2].upper() == "MIN":
                lower = _decimal(limit[1])
            else:
                upper = _decimal(limit[1])
        elif pair:
            lower, upper = sorted(map(_decimal, pair.groups()))
        elif bilateral and (tolerance := _decimal(bilateral[2])) >= 0:
            nominal = _decimal(bilateral[1])
            lower, upper = nominal - tolerance, nominal + tolerance
        elif unilateral and all(_decimal(item) >= 0 for item in unilateral.groups()[1:]):
            nominal, up, down = map(_decimal, unilateral.groups())
            lower, upper = nominal - down, nominal + up
        else:
            nominal = _decimal(text)
            if nominal is None:
                validation.append("REQUIREMENT_DECODE_PENDING")
        token = _measurement_text(selection.rendered_value, kind).strip()
        value = _decimal(token)
        if (lower is None and upper is None) or value is None:
            validation.append("TOLERANCE_NOT_VERIFIED")
        elif (lower is not None and value < lower) or (upper is not None and value > upper):
            validation.append("OUT_OF_TOLERANCE")
        if record and nominal is not None and (program := _decimal(record.nominal)) is not None:
            if selection.ref.transform == "magnitude":
                program = abs(program)
            elif selection.ref.transform == 'pcd_radius_to_diameter':
                program *= 2
            if program != nominal:
                validation.append("PROGRAM_REQUIREMENT_NOMINAL_CONFLICT")
        if record and lower is not None and upper is not None:
            program, lo, hi = map(_decimal, (record.nominal, record.lower, record.upper))
            if program is not None and lo is not None and hi is not None and lo <= hi:
                program_limits = program + lo, program + hi
                if selection.ref.transform == "magnitude":
                    left, right = program_limits
                    abs_limits = sorted((abs(left), abs(right)))
                    program_limits = (0 if left <= 0 <= right else abs_limits[0], abs_limits[1])
                elif selection.ref.transform == 'pcd_radius_to_diameter':
                    program_limits = tuple(value * 2 for value in program_limits)
                if program_limits != (lower, upper):
                    validation.append("PROGRAM_REQUIREMENT_TOLERANCE_CONFLICT")
    return tuple(validation)


def _range_bounds(item):
    if item.evidence.kind == "manual" and (match := _UNABLE.fullmatch(item.source.text.strip())) and match[1]:
        return match[1], match[2] or match[1]
    return None


def _in_range(parent, bounds):
    if not parent:
        return False
    start, end = bounds
    # A zero-padded key is a distinct identifier, even within a printed interval.
    if any(value.startswith("0") and len(value) > 1 for value in bounds):
        if len(start) != len(end) or len(parent) != len(start):
            return False
    elif parent.startswith("0") and len(parent) > 1:
        return False
    return int(start) <= int(parent) <= int(end)


def _associated_items(active, groups):
    associations = defaultdict(list)
    candidates = defaultdict(set)
    for item in active:
        if item.evidence.actual_column == "MEAS" or item.evidence.kind == "raster_block":
            continue
        bounds = _range_bounds(item)
        parents = [parent for parent in groups if _in_range(parent, bounds)] if bounds else (item.parent,)
        for parent in parents:
            if parent not in groups:
                continue
            candidates[item.key].update(target.char_no for target in groups[parent])
            if not item.marker:
                associations[parent].append(item)
        if isinstance(item.source, Measurement) and item.source.blank_dim_context == "possible_continuation":
            candidates[item.key].update(t.char_no for t in groups.get(item.source.preceding_dim_no, ()))

    # A manual token between two distinct known contexts can be presented as a
    # candidate. No candidate from this pass enters the authorization index.
    by_report = defaultdict(list)
    for item in active:
        by_report[item.evidence.report_sha256].append(item)
    for sequence in by_report.values():
        ordered = sorted(sequence, key=lambda item: item.order)
        anchors = [(index, item.parent) for index, item in enumerate(ordered) if item.parent]
        for (left, first), (right, last) in zip(anchors, anchors[1:]):
            if int(last) <= int(first) + 1:
                continue
            for item in ordered[left + 1:right]:
                if item.evidence.kind != "manual" or item.parent or _range_bounds(item):
                    continue
                candidates[item.key].update(
                    target.char_no for parent, targets in groups.items()
                    if int(first) < int(parent) < int(last) for target in targets
                    if _manual_choice(item, target, None)[0]
                )
    return associations, candidates


def _pass_scope_matches(item, targets):
    count = _PASS.fullmatch(item.source.text.strip())
    if not count:
        return False
    quantities = [_quantity(target.requirement) for target in targets]
    if not count[1]:
        return True
    number = int(count[1])
    if len(targets) == 1:
        return number == (quantities[0] or 1)
    return number == len(targets) and all(qty in (None, 1, number) for qty in quantities)


def _numbered_continuations(active, groups, associations, candidates, choices, used, notes, proposals):
    """Authorize typed gaps, or a typed prefix ending at a printed inability range."""
    by_report = defaultdict(list)
    for item in active:
        by_report[item.evidence.report_sha256].append(item)
    result = {}
    for sequence in by_report.values():
        ordered = sorted(sequence, key=lambda item: item.order)
        anchors = [(index, item) for index, item in enumerate(ordered) if item.parent]

        def machine_boundary(index, item):
            if item.evidence.kind == 'machine':
                return item.evidence.actual_column == 'Actual'
            return (item.marker and index + 1 < len(ordered)
                    and ordered[index + 1].evidence.kind == 'machine'
                    and ordered[index + 1].parent == item.parent)

        for (left, before), (right, after) in zip(anchors, anchors[1:]):
            first, last = before.parent, after.parent
            span = ordered[left + 1:right]
            gap = int(last) - int(first) - 1
            if (not span or gap < 1 or first != str(int(first)) or last != str(int(last))):
                continue
            context = (f'NUMBERED_CONTINUATION: printed contexts {first} '
                       f'(page {before.evidence.page}, lines {before.evidence.visual_lines}) to {last} '
                       f'(page {after.evidence.page}, lines {after.evidence.visual_lines})')
            missing = []
            bounds = _range_bounds(span[-1])
            if bounds:
                start, end = bounds
                if (start != str(int(start)) or end != str(int(end))
                        or not int(first) < int(start) <= int(end) == int(last) - 1):
                    continue
                range_item = span[-1]
                span = span[:-1]
                gap = int(start) - int(first) - 1
                if len(span) > gap or gap > len(groups):
                    continue
                missing = [str(int(first) + step) for step in range(len(span) + 1, gap + 1)]
                context += (f'; {range_item.evidence.source_name} SHA-256 {range_item.evidence.report_sha256}; '
                            f'printed range {start}-{end}: {range_item.source.text} '
                            f'(page {range_item.evidence.page}, lines {range_item.evidence.visual_lines})')
            if any(item.parent or item.marker or item.evidence.kind != 'manual'
                   or _range_bounds(item) for item in span):
                continue
            if not bounds and gap != len(span):
                for item in span:
                    proposals[item.key].append(context + '; reading count does not fill the numbered gap')
                continue
            keys = [str(int(first) + step) for step in range(1, gap + 1)]
            if any(len(groups.get(key, ())) != 1 or groups[key][0].char_no != key
                   or associations[key] or key in choices or key in notes for key in keys):
                for item in span:
                    proposals[item.key].append(context + '; missing, competing or explicitly assigned FAIR targets')
                continue
            assigned = keys[:len(span)]
            evaluated = [_manual_choice(item, groups[key][0], None)[0] for item, key in zip(span, assigned, strict=True)]
            if (any(item.key in used for item in span) or not all(evaluated)
                    or any(choice.selection.role not in {'value', 'diameter'} for choice in evaluated)):
                for item in span:
                    proposals[item.key].append(context + '; target types or source ownership are unresolved')
                continue
            cmm = machine_boundary(left, before) and machine_boundary(right, after)
            for key in missing:
                notes[key] = ('CONTINUATION_READING_MISSING', context + '; no printed reading for this target before the stated range')
            for item, key in zip(span, assigned, strict=True):
                associations[key].append(item)
                candidates[item.key] = {key}
                result[item.key] = cmm
                proposals[item.key].append(context + f'; source assigned to characteristic {key} in printed order')
    return result


def _same_meaning(choices, *, compound=False):
    if compound and choices and {choice.selection.role for choice in choices} in ({"diameter", "depth"}, {"angle", "length"}):
        return all(count == 1 for count in Counter(c.selection.role for c in choices).values())
    return len({choice.meaning for choice in choices}) <= 1


def _resolve_explicit(options, items, active, targets, candidates, issues):
    result = {}
    ownership = defaultdict(list)
    scopes = {}
    holds = {}
    proposals = defaultdict(list)
    proposed_keys = {binding.target_key for binding in options.proposed_bindings}
    entries = [(binding, False) for binding in options.bindings]
    entries.extend((binding, True) for binding in options.proposed_bindings)
    for binding, proposed in entries:
        target = targets.get(binding.target_key)
        if target is None:
            issues.append(f"UNKNOWN_BOUND_TARGET: {binding.target_key}")
            continue
        choices = []
        claims = []
        has_meas = False
        refs = binding.sources
        if not proposed and _family(target.type_label)[0] == 'pcd' and len(refs) == 1:
            original = active.get(_ref_key(refs[0]))
            parent, suffix = _target_parts(target.char_no)
            initial = (_pcd_machine_choice(original, target, refs[0])[0]
                       if original and isinstance(original.source, Measurement) and original.parent == parent else None)
            if not suffix and initial and initial.selection.rule == 'PCD_RADIUS_TO_DIAMETER':
                direct = [choice for item in active.values()
                          if item.parent == parent and isinstance(item.source, Measurement)
                          for choice, _ in (_pcd_machine_choice(item, target, None),)
                          if choice and choice.selection.rule == 'PCD_DIAMETER_ACTUAL']
                if len(direct) > 1:
                    holds[binding.target_key] = ('PCD_FEATURE_MATCH_AMBIGUOUS',)
                    refs = ()
                elif direct:
                    proposals[original.key].append('PCD_DIAMETER_PREFERRED: uniquely matched printed diameter '
                                                   'takes precedence over this reviewed radius conversion')
                    refs = (direct[0].selection.ref,)
        pending_transform = any(ref.transform == "unresolved" for ref in refs)
        for position, ref in enumerate(refs, 1):
            key = _ref_key(ref)
            source = items.get(key)
            if source is None or source.marker:
                issues.append(f"UNKNOWN_BOUND_SOURCE: {binding.target_key} source {ref.source_index}")
                continue
            if proposed or pending_transform:
                component = f" component {ref.source_component}" if ref.source_component else ""
                proposal = f"{binding.target_key}: {ref.column}{component}, role {ref.role}, transform {ref.transform}"
                if binding.component_layout:
                    proposal += f", ordered component {position} of {len(binding.sources)}"
                elif pending_transform and len(binding.sources) > 1:
                    proposal += f", source {position} of {len(binding.sources)}"
                if binding.proposal_note:
                    proposal += f" — {binding.proposal_note}"
                if options.reference:
                    proposal += f" [{options.reference}]"
                proposals[key].append(proposal)
            if proposed:
                candidates[key].add(binding.target_key)
                continue
            if key not in active:
                issues.append(f"CROSS_ARTICLE_BINDING: {binding.target_key} source {ref.source_index}")
                continue
            candidates[key].add(binding.target_key)
            is_meas = source.evidence.actual_column == "MEAS"
            has_meas |= is_meas
            if binding.component_layout and not is_meas:
                holds[binding.target_key] = (*holds.get(binding.target_key, ()), "COMPONENT_LAYOUT_REQUIRES_MEAS")
                continue
            parent, _ = _target_parts(target.char_no)
            bounds = _range_bounds(source)
            matches_parent = _in_range(parent, bounds) if bounds else source.parent in ("", parent)
            if not matches_parent and (bounds or not binding.reuse_group):
                issues.append(f"EXPLICIT_SOURCE_CONTEXT_CONFLICT: {binding.target_key} source {ref.source_index}")
                continue
            if ref.kind == "machine":
                choice, hold = _machine_choice(source, target, options, None, ref,
                                               component_layout=binding.component_layout)
            else:
                choice, hold = _manual_choice(source, target, ref)
                if choice and choice.selection.role == "pass" and not _pass_scope_matches(source, (target,)):
                    choice, hold = None, "MANUAL_PASS_QUANTITY_CONFLICT"
            if not choice:
                if hold in _FINAL_RESULT_HOLDS or hold.startswith('PCD_'):
                    proposals[key].append(
                        f'HELD_EXISTING_BINDING: {binding.target_key}; source {position} of {len(binding.sources)}; '
                        f'{ref.column}, role {ref.role}, transform {ref.transform}; {options.reference}')
                if (is_meas or binding.component_layout or ref.transform == "unresolved"
                        or hold in _FINAL_RESULT_HOLDS or hold.startswith('PCD_')):
                    holds[binding.target_key] = (*holds.get(binding.target_key, ()), hold)
                else:
                    issues.append(f"INVALID_SOURCE_BINDING: {binding.target_key}: {hold}")
                continue
            choices.append(choice)
            claims.append((key, choice, matches_parent))
        if proposed and binding.target_key not in result:
            holds[binding.target_key] = ("FEATURE_MAPPING_UNVERIFIED",)
        if not proposed:
            if (any(c.selection.rule == 'APPROVED_TEST_PROFILE_OFFSET' for c in choices)
                    and len(binding.sources) != 1):
                holds[binding.target_key] = ('PROFILE_COPY_REQUIRES_SINGLE_SOURCE',)
                choices = []
            elif _family(target.type_label)[0] == 'pcd' and len(binding.sources) != 1:
                holds[binding.target_key] = ('PCD_FEATURE_MATCH_AMBIGUOUS',)
                choices = []
            elif binding.component_layout:
                reason = ""
                if len(choices) < 2 or len(choices) != len(binding.sources):
                    reason = "COMPONENT_LAYOUT_INCOMPLETE"
                elif not any(choice.primary_component for choice in choices):
                    reason = "COMPONENT_LAYOUT_PRIMARY_ROLE_UNVERIFIED"
                if reason:
                    holds[binding.target_key] = (*holds.get(binding.target_key, ()), reason)
                    choices = []
            elif (has_meas or pending_transform) and len(choices) != len(binding.sources):
                choices = []
            elif not _same_meaning(choices, compound=True):
                issues.append(f"EXPLICIT_SOURCE_ROLE_CONFLICT: {binding.target_key}")
            if (len(choices) == 2
                    and {c.selection.role for c in choices} in ({"diameter", "depth"}, {"angle", "length"})
                    and all(c.partial and c.selection.resolved_column != "MEAS" for c in choices)):
                choices = [replace(c, partial=False) for c in choices]
            result[binding.target_key] = tuple(choices)
            if choices:
                for key, choice, matches_parent in claims:
                    ownership[key].append((binding, choice, matches_parent))
    for key, owners in ownership.items():
        bindings = [binding for binding, _, _ in owners]
        groups = {binding.reuse_group for binding in bindings}
        unscoped_manual = items[key].evidence.kind == "manual" and _range_bounds(items[key]) is None
        if len(owners) > 1 and (
            len(groups) != 1 or "" in groups or len({choice.meaning for _, choice, _ in owners}) != 1
            or len({(choice.selection.resolved_column, choice.selection.ref.transform)
                    for _, choice, _ in owners}) != 1
            or unscoped_manual
        ):
            issues.append("SOURCE_REUSE_UNAPPROVED: bindings require an identical declared source relationship")
        if not any(matches for _, _, matches in owners):
            issues.append("SOURCE_REUSE_UNAPPROVED: no binding owns the printed source context")
    for scope in options.manual_group_scopes:
        key = _ref_key(scope.source)
        source = active.get(key)
        group = tuple(targets[char] for char in scope.target_keys if char in targets)
        parents = {_target_parts(t.char_no)[0] for t in group}
        if (source is None or source.marker or not _PASS.fullmatch(source.source.text.strip())
                or key in ownership or len(group) != len(scope.target_keys) or len(parents) != 1
                or (source.parent and source.parent not in parents)
                or not _pass_scope_matches(source, group)
                or any(_family(t.type_label)[0] not in _QUALITATIVE for t in group)
                or len({_family(t.type_label)[0] for t in group}) != 1):
            issues.append("INVALID_MANUAL_GROUP_SCOPE: PASS selector, context, quantity or targets conflict")
            continue
        for target in group:
            if target.char_no in proposed_keys:
                continue
            choice, _ = _manual_choice(source, target, scope.source)
            candidates[key].add(target.char_no)
            result[target.char_no] = (replace(choice, selection=replace(
                choice.selection, rule="APPROVED_MANUAL_GROUP_SCOPE")),)
            scopes[target.char_no] = source.key
    return result, set(ownership) | set(scopes.values()), holds, proposals


def _possible_remeasurement(sources):
    seen = set()
    for source in sources:
        record = source.source
        if not isinstance(record, Measurement):
            continue
        context = (source.evidence.report_sha256, record.dim_no, _kind(record.characteristic),
                   record.axis, record.detail_axis)
        feature = ("element", record.element_no) if record.element_no else ("name", record.element_name.casefold())
        if not feature[1]:
            continue
        identity = (*context, *feature)
        if identity in seen:
            return True
        seen.add(identity)
    return False


def _numbered_feature_sequence(sources, target_count):
    """Recognize a complete, consistent printed feature_1..feature_N sequence."""
    if any(not isinstance(item.source, Measurement) for item in sources):
        return False, ''
    matches = [re.fullmatch(r'(.+)_([1-9][0-9]*)', item.source.element_name.strip()) for item in sources]
    if not any(matches):
        return False, ''
    if not all(matches) or len(sources) != target_count:
        return False, 'FEATURE_INSTANCE_SEQUENCE_INCOMPLETE'
    if (len({' '.join(match[1].casefold().split()) for match in matches}) != 1
            or [int(match[2]) for match in matches] != list(range(1, target_count + 1))):
        return False, 'FEATURE_INSTANCE_IDENTIFIERS_CONFLICT'
    programs = [(_family(item.source.characteristic), *map(_decimal, (
        item.source.nominal, item.source.lower, item.source.upper))) for item in sources]
    if (any(None in program[1:] or program[2] > program[3] for program in programs)
            or len(set(programs)) != 1):
        return False, 'FEATURE_INSTANCE_PROGRAM_CONFLICT'
    return True, ''


def _associated_group(group, sources, options, columns, markers, continuations):
    """Return independently authorized choices and holds for one printed parent."""
    if not sources:
        return {}, {}
    sources = sorted(sources, key=lambda item: item.order)
    keys = [target.char_no for target in group]

    def hold(reason):
        return {}, dict.fromkeys(keys, (reason,))

    kinds = {item.evidence.kind for item in sources}
    if len(kinds) > 1:
        return hold("MACHINE_MANUAL_SOURCE_COLLISION")
    if "manual" in kinds and markers > 1:
        return hold("DUPLICATE_BALLOON_LABEL")
    possible_remeasurement = _possible_remeasurement(sources)

    def evaluate(item, target):
        if item.evidence.kind == "manual":
            choice, reason = _manual_choice(item, target, None)
            if choice and item.key in continuations:
                method = (continuations[item.key] and _family(target.type_label)[0]
                          in _LENGTHS | {'angle', 'chamfer', 'diameter/depth'})
                flags = (*choice.selection.validation_flags, 'CONTINUATION_NUMBERING_INFERRED')
                if method:
                    flags = (*flags, 'METHOD_FROM_CMM_CONTINUATION_CONTEXT')
                elif not choice.tooling and _family(target.type_label)[0] == 'surface':
                    flags = (*flags, 'TOOLING_METHOD_NOT_STATED')
                choice = replace(choice, tooling='CMM' if method else choice.tooling,
                                 selection=replace(choice.selection, rule='NUMBERED_CONTINUATION', validation_flags=flags))
            return choice, reason
        parent, _ = _target_parts(target.char_no)
        column = columns.get(target.char_no) or columns.get(parent)
        return _machine_choice(item, target, options, column, None)

    manual = "manual" in kinds
    if len(group) == 1 and _family(group[0].type_label)[0] == 'pcd' and not _target_parts(keys[0])[1]:
        evaluated = [evaluate(item, group[0]) for item in sources]
        valid = [choice for choice, _ in evaluated if choice]
        direct = [choice for choice in valid if choice.selection.rule == 'PCD_DIAMETER_ACTUAL']
        preferred = direct or valid
        if len(preferred) > 1:
            return hold('PCD_FEATURE_MATCH_AMBIGUOUS')
        if not preferred:
            return hold(next(reason for _, reason in evaluated if reason))
        return {keys[0]: (preferred[0],)}, {}
    if len(sources) == 1 and len(group) > 1 and all(_target_parts(key)[1] for key in keys):
        source = sources[0]
        parent, _ = _target_parts(keys[0])
        individual = (isinstance(source.source, Measurement)
                      and bool(_target_parts(source.source.element_name.strip().upper())[1]))
        if source.parent == parent and not individual:
            if len({_family(t.type_label) for t in group}) != 1:
                return hold("SHARED_READING_INCOMPATIBLE_TARGETS")
            if manual and _PASS.fullmatch(source.source.text.strip()) and not _pass_scope_matches(source, group):
                return hold("MANUAL_PASS_SCOPE_OR_QUANTITY_UNRESOLVED")
            evaluated = [evaluate(source, target) for target in group]
            if not all(choice for choice, _ in evaluated):
                return hold(next(reason for choice, reason in evaluated if not choice))
            choices = [choice for choice, _ in evaluated]
            values = {(choice.selection.resolved_column, choice.selection.ref.transform,
                       choice.selection.rendered_value) for choice in choices}
            if not _same_meaning(choices) or len(values) != 1:
                return hold("SHARED_READING_CONFLICTING_FIELDS")
            return {target.char_no: (replace(choice, selection=replace(
                choice.selection, rule="SHARED_PARENT_READING")),)
                for target, choice in zip(group, choices, strict=True)}, {}
    if manual and len(sources) == 1:
        source = sources[0]
        printed = source.source.text.strip()
        if _PASS.fullmatch(printed):
            if any(_family(t.type_label)[0] == 'surface' for t in group):
                return hold("SURFACE_ATTRIBUTE_METHOD_UNVERIFIED")
            quantity = _PASS.fullmatch(printed)[1]
            if (len(group) > 1 and not quantity) or not _pass_scope_matches(source, group):
                return hold("MANUAL_PASS_SCOPE_OR_QUANTITY_UNRESOLVED")
            choices = {t.char_no: evaluate(source, t)[0] for t in group}
            if not all(choices.values()) or not _same_meaning(choices.values()):
                return hold("MANUAL_PASS_SCOPE_OR_QUANTITY_UNRESOLVED")
            return {key: (replace(choice, selection=replace(choice.selection, rule="PRINTED_MANUAL_PASS_SCOPE")),)
                    for key, choice in choices.items()}, {}
        if _UNABLE.fullmatch(printed):
            if len(group) > 1 and not _range_bounds(source):
                return hold("MANUAL_INABILITY_SCOPE_UNRESOLVED")
            return {t.char_no: (evaluate(source, t)[0],) for t in group}, {}
    if manual and any(_PASS.fullmatch(item.source.text.strip()) or _UNABLE.fullmatch(item.source.text.strip())
                      for item in sources):
        return hold("CONFLICTING_MANUAL_STATEMENTS")
    if len(group) == 1 and not _target_parts(keys[0])[1]:
        choices, holds = zip(*(evaluate(item, group[0]) for item in sources))
        if not all(choices):
            return hold(next(reason for reason in holds if reason))
        if not _same_meaning(choices):
            return hold("MIXED_RESULT_MEANING")
        if possible_remeasurement:
            choices = tuple(replace(choice, selection=replace(
                choice.selection, validation_flags=(*choice.selection.validation_flags, "POSSIBLE_REMEASUREMENT"),
            )) for choice in choices)
        return {keys[0]: choices}, {}
    if possible_remeasurement:
        return hold("POSSIBLE_REMEASUREMENT")
    if any(not _target_parts(key)[1] for key in keys):
        return hold("MIXED_BARE_AND_LETTERED_TARGETS")

    # A source element that explicitly names its full suffixed target can be
    # linked even where the suffixes denote physical locations.
    parent, _ = _target_parts(keys[0])
    names = [(item.source.element_name.strip().upper(), item) for item in sources
             if isinstance(item.source, Measurement)]
    named = {}
    for name, item in names:
        named_parent, suffix = _target_parts(name)
        if named_parent != parent or not suffix:
            continue
        if name not in keys:
            return hold("PRINTED_SUFFIX_OUTSIDE_TARGET_GROUP")
        named[name] = item
    if len(named) == len(sources):
        selected, held = {}, {}
        for target in group:
            item = named.get(target.char_no)
            if item is None:
                held[target.char_no] = ("PARTIAL_GROUP",)
                continue
            choice, reason = evaluate(item, target)
            if choice:
                selected[target.char_no] = (replace(
                    choice, selection=replace(choice.selection, rule="NAMED_REPORT_INSTANCE")),)
            else:
                held[target.char_no] = (reason,)
        if len(selected) < len(group):
            held.update({key: ("PARTIAL_GROUP",) for key in selected})
        return selected, held
    numbered, numbered_hold = (_numbered_feature_sequence(sources, len(group))
                              if not named and not options.reporting_slots else (False, ''))
    if named or not (options.reporting_slots or numbered):
        reasons = ('REPORTING_SLOT_OR_EXPLICIT_BINDING_REQUIRED',)
        if numbered_hold:
            reasons = (*reasons, numbered_hold)
        return {}, dict.fromkeys(keys, reasons)
    suffixes = [_target_parts(key)[1] for key in keys]
    if suffixes != [chr(ord("A") + index) for index in range(len(suffixes))]:
        return hold("UNVERIFIED_REPORTING_SLOT_STRUCTURE")
    if (len({_family(t.type_label) for t in group}) != 1 or
            len({" ".join(t.requirement.casefold().split()) for t in group}) != 1):
        return hold("REPORTING_SLOTS_REQUIRE_COMPATIBLE_TARGETS")
    if numbered and any(_quantity(t.requirement) not in (None, 1, len(group)) for t in group):
        return hold('FEATURE_INSTANCE_QUANTITY_CONFLICT')
    if len({item.evidence.report_sha256 for item in sources}) > 1:
        return hold("REPORTING_SLOT_ORDER_ACROSS_REPORTS_UNVERIFIED")
    if len(sources) > len(group):
        return hold("EXCESS_SOURCE_INSTANCES")
    choices, holds = zip(*(evaluate(item, target) for item, target in zip(sources, group)))
    if not all(choices):
        return hold(next(reason for reason in holds if reason))
    if numbered:
        conflicts = {'PROGRAM_REQUIREMENT_NOMINAL_CONFLICT', 'PROGRAM_REQUIREMENT_TOLERANCE_CONFLICT'}
        if any(conflicts.intersection(choice.selection.validation_flags) for choice in choices):
            return hold('FEATURE_INSTANCE_REQUIREMENT_CONFLICT')
        numbered_choices = []
        for index, (item, target, choice) in enumerate(zip(sources, group, choices), 1):
            evidence = ' | '.join(filter(None, (
                choice.selection.ref.mapping_evidence,
                f'Complete printed feature sequence: {item.source.element_name!r}, index {index} '
                f'of {len(group)} -> characteristic {target.char_no}; balloon, type and program agreement verified',
            )))
            selector = replace(choice.selection.ref, mapping_evidence=evidence)
            selection = replace(choice.selection, rule='NUMBERED_FEATURE_INSTANCE', ref=selector)
            numbered_choices.append(replace(choice, selection=selection))
        return {key: (choice,) for key, choice in zip(keys, numbered_choices)}, {}
    selected = {
        key: (replace(choice, selection=replace(choice.selection, rule="PRINTED_REPORTING_SLOT")),)
        for key, choice in zip(keys, choices)
    }
    return selected, dict.fromkeys(keys, ("PARTIAL_GROUP",)) if len(sources) < len(group) else {}


def _canonical_tool(value):
    key = " ".join(value.casefold().split())
    return "thread gauge" if key == "thread" else key


def _existing_agrees(existing, rendered):
    text = str(existing)
    if text == rendered:
        return True
    left = _decimal(text)
    return left is not None and left == _decimal(rendered)


def _target_decision(target: Target, choices, notes, *, candidate, blocked, shared_results):
    if _standalone_datum(target):
        choices, notes, candidate = (), (*notes, 'STANDALONE_DATUM_NO_MEASUREMENT'), True
    base = TargetDecision(target.char_no, target.results_cell, target.tooling_cell, "unresolved")
    values = tuple(choice.selection.rendered_value for choice in choices)
    rendered = "\n".join(values) if values else None
    validation = list(dict.fromkeys(flag for choice in choices for flag in choice.selection.validation_flags))
    if re.search(r'[ⓂⓁ]|\b(?:MMC|LMC)\b', target.requirement, re.IGNORECASE):
        validation.append("BONUS_TOLERANCE_NOT_VERIFIED")
    if re.search(r'\bCOMPOSITE\b', target.requirement, re.IGNORECASE):
        validation.append("COMPOSITE_SEGMENT_VALIDATION_PENDING")
    proposed = {choice.tooling for choice in choices}
    tooling = next(iter(proposed)) if len(proposed) == 1 else None
    if target.results_present:
        if rendered is not None and not _existing_agrees(target.existing_result, rendered):
            validation.append("EXISTING_RESULT_CONFLICT")
        if tooling and target.tooling_present and _canonical_tool(tooling) != _canonical_tool(target.existing_tooling):
            validation.append("EXISTING_TOOLING_CONFLICT")
        safe = not (blocked or target.issue or shared_results) and bool(choices)
        machine = safe and all(choice.selection.ref.kind == "machine" for choice in choices)
        if not machine:
            reasons = ["EXISTING_RESULT_NOT_REPLACED", *notes]
            if target.issue:
                reasons.append(target.issue)
            if shared_results:
                reasons.append("SHARED_RESULTS_DESTINATION")
            if blocked:
                reasons.append("PACKAGE_BLOCKED")
            elif not choices and not notes:
                reasons.append("UNAUTHORIZED_SOURCE_CANDIDATES" if candidate else "SOURCE_ABSENT")
            elif safe:
                reasons.append("NO_MACHINE_REPLACEMENT_SOURCE")
            return replace(base, disposition="existing", reasons=tuple(reasons),
                           validation_flags=tuple(validation))
    if blocked or target.issue or shared_results or not choices:
        reasons = [*notes]
        if target.issue:
            reasons.append(target.issue)
        if shared_results:
            reasons.append("SHARED_RESULTS_DESTINATION")
        if blocked:
            reasons.append("PACKAGE_BLOCKED")
        if not reasons:
            reasons.append("UNAUTHORIZED_SOURCE_CANDIDATES" if candidate else "SOURCE_ABSENT")
        disposition = "unresolved" if candidate or reasons != ["SOURCE_ABSENT"] else "source_absent"
        return replace(base, disposition=disposition, reasons=tuple(dict.fromkeys(reasons)), validation_flags=tuple(validation))
    if tooling and target.tooling_present and _canonical_tool(tooling) != _canonical_tool(target.existing_tooling):
        validation.append("EXISTING_TOOLING_CONFLICT")
    quantity = _quantity(target.requirement)
    if quantity and not _target_parts(target.char_no)[1] and not any(
        choice.selection.role in {"pass", "unable", "note"} for choice in choices
    ):
        readings_by_meaning = Counter(choice.meaning for choice in choices)
        if any(count != quantity for count in readings_by_meaning.values()):
            notes = (*notes, "PARTIAL_GROUP")
    reason = ("PARTIAL_TARGET", *notes) if any(choice.partial for choice in choices) else notes
    if any(choice.selection.rule == "SHARED_PARENT_READING" for choice in choices):
        validation.append("SHARED_SOURCE_NOT_INDIVIDUAL_MEASUREMENTS")
    disposition = "partial" if reason else "transferred"
    if target.results_present:
        reason = (*reason, "EXISTING_RESULT_REPLACED")
    return replace(
        base, disposition=disposition,
        selections=tuple(choice.selection for choice in choices), rendered_value=rendered,
        proposed_tooling=tooling, tooling_write=None if target.tooling_present else tooling,
        reasons=reason, validation_flags=tuple(validation),
    )


def _shared_tooling(targets, decisions):
    owners = defaultdict(list)
    for index, target in enumerate(targets):
        owners[target.tooling_cell].append(index)
    for indices in owners.values():
        if len(indices) == 1 and not targets[indices[0]].shared_tooling:
            continue
        agreement = {decisions[i].tooling_write for i in indices}
        if len(indices) > 1 and len(agreement) == 1 and None not in agreement:
            continue
        for index in indices:
            decision = decisions[index]
            if decision.tooling_write:
                decisions[index] = replace(
                    decision, tooling_write=None,
                    validation_flags=(*decision.validation_flags, "SHARED_TOOLING_UNRESOLVED"),
                )


def _coverage(targets, decisions, sources):
    dispositions = Counter(decision.disposition for decision in decisions)
    source_counts = Counter(source.disposition for source in sources)
    return PacketCoverage(
        len(targets), len({target.results_cell for target in targets}),
        sum(len(decision.selections) for decision in decisions), source_counts["selected"],
        dispositions["transferred"], dispositions["partial"], dispositions["existing"],
        dispositions["unresolved"], dispositions["source_absent"], source_counts["grouped_unassigned"],
        source_counts["orphan"], len(sources), source_counts["other_article"], source_counts["marker"],
    )


def plan_packet(form: Form3, reports: tuple[ParsedReport, ...], options: TransferOptions) -> PacketPlan:
    """Recompute all assignments, values and holds from the supplied evidence."""
    if not isinstance(options, TransferOptions) or not isinstance(reports, tuple):
        raise ValueError("Package planning requires TransferOptions and a tuple of parsed reports")
    reports, article, assignments, issues, warnings = _package_checks(form, reports, options)
    if any(not _CELL.fullmatch(t.results_cell) or not _CELL.fullmatch(t.tooling_cell) for t in form.targets):
        issues.append("UNSAFE_DESTINATION: invalid Result or Tooling anchor")
    result_cells = Counter(t.results_cell for t in form.targets)
    if result_cells.keys() & {t.tooling_cell for t in form.targets}:
        issues.append("OVERLAPPING_RESULTS_TOOLING: workbook anchors overlap")
    targets = {target.char_no: target for target in form.targets if _KEY.fullmatch(target.char_no)}
    if Counter(t.char_no for t in form.targets if _KEY.fullmatch(t.char_no)) != Counter(targets.keys()):
        issues.append("DUPLICATE_CHAR_NO: repeated characteristic keys")
    groups = defaultdict(list)
    for target in targets.values():
        groups[_target_parts(target.char_no)[0]].append(target)
    items = _inventory(reports, assignments, options)
    active = {key: item for key, item in items.items() if article and item.evidence.article == article}
    associates, candidates = _associated_items(active.values(), groups)
    choices, used, notes, proposals = _resolve_explicit(options, items, active, targets, candidates, issues)
    continuations = _numbered_continuations(active.values(), groups, associates, candidates,
                                          choices, used, notes, proposals)
    columns = {mapping.target_key: mapping.column for mapping in options.control_columns}
    for key in columns:
        scope = (targets[key],) if key in targets and _target_parts(key)[1] else groups.get(key, ())
        if not scope or any(_family(t.type_label)[0] not in _CONTROLS | _MAPPED_CONTROLS for t in scope):
            issues.append(f"INVALID_CONTROL_COLUMN_SCOPE: {key}")
    markers = Counter(item.parent for item in active.values() if item.marker)
    for parent, group in groups.items():
        remaining = [t for t in group if t.char_no not in choices and t.char_no not in notes]
        if not remaining:
            continue
        sources = [item for item in associates[parent] if item.key not in used]
        if len(remaining) != len(group) and sources:
            # A partial explicit override cannot shift the ordinal positions of
            # the remaining sources. The other suffixes need their own evidence.
            notes.update({t.char_no: ("PARTIALLY_BOUND_GROUP",) for t in remaining})
            continue
        assignments_for_group, holds = _associated_group(remaining, sources, options, columns, markers[parent], continuations)
        choices.update(assignments_for_group)
        notes.update(holds)
        for target in remaining:
            if target.char_no not in choices and target.char_no not in notes and associates[parent]:
                notes[target.char_no] = ("SOURCE_ASSIGNED_TO_DIFFERENT_TARGET",)
    candidate_targets = {key for source, keys in candidates.items() if not items[source].marker for key in keys}
    decisions = [
        _target_decision(target, choices.get(target.char_no, ()), notes.get(target.char_no, ()),
                         candidate=target.char_no in candidate_targets, blocked=bool(issues),
                         shared_results=target.shared_results or result_cells[target.results_cell] > 1)
        for target in form.targets
    ]
    _shared_tooling(form.targets, decisions)
    selected = defaultdict(list)
    for decision in decisions:
        for selection in decision.selections:
            selected[_ref_key(selection.ref)].append(decision.target_key)
    sources = []
    for key, item in items.items():
        disposition = (
            "other_article" if key not in active else "marker" if item.marker else
            "selected" if key in selected else "grouped_unassigned" if candidates[key] else "orphan"
        )
        sources.append(replace(item.evidence, candidate_targets=tuple(sorted(candidates[key])),
                               selected_targets=tuple(selected[key]), disposition=disposition,
                               mapping_proposals=tuple(proposals[key])))
    return PacketPlan(
        form.sha256, form.sheet_name, form.sheet_path, reports, options, article, tuple(decisions), tuple(sources),
        _coverage(form.targets, decisions, sources), tuple(dict.fromkeys(issues)), tuple(dict.fromkeys(warnings)),
    )
