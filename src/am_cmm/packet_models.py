"""Scoped decisions and immutable output from the report package planner."""

from dataclasses import dataclass, replace
from pathlib import Path
import json
import re

from .models import ParsedReport


_KEY = re.compile(r"[0-9]+[A-Z]?", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}")


def _string(value, label, *, optional=False):
    if not isinstance(value, str) or (not optional and not value.strip()):
        raise ValueError(f"{label} must be a {'string' if optional else 'nonempty string'}")
    return value.strip()


def _target_key(value):
    key = _string(value, "Target key").upper()
    if not _KEY.fullmatch(key):
        raise ValueError(f"Unsupported characteristic key {value!r}")
    return key


def _fingerprint(value):
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValueError("An exact SHA-256 fingerprint is required")
    return value


def _tuple_of(values, kind, label):
    if type(values) is not tuple or any(not isinstance(value, kind) for value in values):
        raise ValueError(f"{label} must be a tuple of {kind.__name__} entries")


def _unique(values, label):
    if len(set(values)) != len(values):
        raise ValueError(f"Duplicate {label}")


@dataclass(frozen=True)
class ReportArticle:
    report_sha256: str
    article: str

    def __post_init__(self):
        _fingerprint(self.report_sha256)
        object.__setattr__(self, "article", _string(self.article, "Article"))


@dataclass(frozen=True)
class RasterEvidence:
    report_sha256: str
    transcription_path: str
    transcription_sha256: str
    reference: str

    def __post_init__(self):
        _fingerprint(self.report_sha256)
        _fingerprint(self.transcription_sha256)
        path = _string(self.transcription_path, "Transcription path")
        if "\0" in path:
            raise ValueError("Invalid transcription path")
        object.__setattr__(self, "transcription_path", path)
        object.__setattr__(self, "reference", _string(self.reference, "Raster evidence reference"))


@dataclass(frozen=True)
class ControlColumn:
    target_key: str
    column: str

    def __post_init__(self):
        object.__setattr__(self, "target_key", _target_key(self.target_key))
        if self.column not in ("Actual", "Deviation", "Error", "control"):
            raise ValueError("Unsupported printed control column")


@dataclass(frozen=True)
class SourceRef:
    report_sha256: str
    kind: str
    source_index: int
    column: str
    role: str = "auto"
    transform: str = "identity"
    source_component: str = ""
    mapping_evidence: str = ""

    def __post_init__(self):
        _fingerprint(self.report_sha256)
        if self.kind not in ("machine", "manual"):
            raise ValueError("Source kind must be machine or manual")
        if type(self.source_index) is not int or self.source_index < 1:
            raise ValueError("Source indexes start at one")
        allowed = ("Actual", "Deviation", "Error", "control", "MEAS") if self.kind == "machine" else ("annotation",)
        if self.column not in allowed:
            raise ValueError("Unsupported source column for this kind")
        if self.role not in ("auto", "scalar", "control", "diameter", "depth", "length", "angle",
                             "profile_offset", "profile_points", "value", "pass", "unable", "note"):
            raise ValueError("Unsupported source role")
        if self.transform not in ("identity", "magnitude", "unresolved", "pcd_radius_to_diameter"):
            raise ValueError("Unsupported transform")
        if self.kind == "manual" and self.transform != "identity":
            raise ValueError("Manual annotations preserve their printed tokens")
        component = _string(self.source_component, "Source component", optional=True).upper()
        if component and self.kind != "machine":
            raise ValueError("Only a machine selector can identify a source component")
        object.__setattr__(self, "source_component", component)
        object.__setattr__(self, "mapping_evidence", _string(self.mapping_evidence, "Mapping evidence", optional=True))


@dataclass(frozen=True)
class TargetBinding:
    target_key: str
    sources: tuple[SourceRef, ...]
    reuse_group: str = ""
    proposal_note: str = ""
    component_layout: bool = False

    def __post_init__(self):
        object.__setattr__(self, "target_key", _target_key(self.target_key))
        object.__setattr__(self, "reuse_group", _string(self.reuse_group, "Reuse group", optional=True))
        object.__setattr__(self, "proposal_note", _string(self.proposal_note, "Proposal note", optional=True))
        if type(self.component_layout) is not bool:
            raise ValueError("component_layout must be an explicit boolean")
        _tuple_of(self.sources, SourceRef, "Binding sources")
        if not self.sources:
            raise ValueError("A target binding needs an explicit source selector")
        _unique(tuple((ref.report_sha256, ref.kind, ref.source_index) for ref in self.sources), "binding source")


@dataclass(frozen=True)
class ManualGroupScope:
    source: SourceRef
    target_keys: tuple[str, ...]

    def __post_init__(self):
        if (not isinstance(self.source, SourceRef) or self.source.kind != "manual"
                or self.source.role not in ("auto", "pass")):
            raise ValueError("A manual group scope needs a manual PASS selector")
        _tuple_of(self.target_keys, str, "Scope target keys")
        if not self.target_keys:
            raise ValueError("A manual group scope needs target keys")
        keys = tuple(map(_target_key, self.target_keys))
        _unique(keys, "scope target key")
        object.__setattr__(self, "target_keys", keys)


@dataclass(frozen=True)
class TransferOptions:
    pairing_confirmed: bool = False
    selected_article: str = ""
    dimensional_units: str | None = None
    report_articles: tuple[ReportArticle, ...] = ()
    reporting_slots: bool = False
    scalar_magnitude: bool = False
    control_columns: tuple[ControlColumn, ...] = ()
    bindings: tuple[TargetBinding, ...] = ()
    proposed_bindings: tuple[TargetBinding, ...] = ()
    manual_group_scopes: tuple[ManualGroupScope, ...] = ()
    reference: str = ""
    test_only: bool = False
    workbook_sha256: str = ""
    report_sha256s: tuple[str, ...] = ()
    raster_evidence: tuple[RasterEvidence, ...] = ()

    def __post_init__(self):
        for label in ("pairing_confirmed", "reporting_slots", "scalar_magnitude", "test_only"):
            if type(getattr(self, label)) is not bool:
                raise ValueError(f"{label} must be an explicit boolean")
        for label in ("selected_article", "reference"):
            object.__setattr__(self, label, _string(getattr(self, label), label, optional=True))
        if self.dimensional_units not in (None, "mm"):
            raise ValueError("Only explicit millimetres are supported for absent units")
        for label, kind, key in (
            ("report_articles", ReportArticle, "report_sha256"),
            ("control_columns", ControlColumn, "target_key"),
            ("bindings", TargetBinding, "target_key"),
            ("proposed_bindings", TargetBinding, "target_key"),
            ("manual_group_scopes", ManualGroupScope, "source"),
            ("raster_evidence", RasterEvidence, "report_sha256"),
        ):
            values = getattr(self, label)
            _tuple_of(values, kind, label)
            _unique(tuple(getattr(value, key) for value in values), label)
        _unique(tuple(
            (scope.source.report_sha256, scope.source.kind, scope.source.source_index)
            for scope in self.manual_group_scopes
        ), "manual scope source")
        if set(self.bindings) & set(self.proposed_bindings):
            raise ValueError("Duplicate binding in approved and proposed options")
        _unique(tuple(key for scope in self.manual_group_scopes for key in scope.target_keys), "manual scope target")
        if {binding.target_key for binding in self.bindings}.intersection(
            key for scope in self.manual_group_scopes for key in scope.target_keys
        ):
            raise ValueError("A target cannot have both a binding and a manual group scope")
        if self.workbook_sha256 != "":
            _fingerprint(self.workbook_sha256)
        _tuple_of(self.report_sha256s, str, "Report fingerprints")
        for value in self.report_sha256s:
            _fingerprint(value)
        _unique(self.report_sha256s, "report fingerprint")

    @property
    def draft_test_only(self) -> bool:
        return self.test_only or bool(self.raster_evidence)

    @classmethod
    def from_dict(cls, data):
        """Decode the JSON representation, including nested source selectors."""
        if not isinstance(data, dict):
            raise ValueError("Transfer options must be a JSON object")

        def members(value, convert):
            if not isinstance(value, list):
                raise ValueError("Transfer option collections must be JSON arrays")
            return tuple(convert(item) for item in value)

        def binding(target_key, sources, reuse_group="", proposal_note="", component_layout=False):
            return TargetBinding(
                target_key, members(sources, lambda ref: SourceRef(**ref)), reuse_group, proposal_note,
                component_layout,
            )

        def scope(source, target_keys):
            return ManualGroupScope(SourceRef(**source), members(target_keys, lambda key: key))

        conversions = {
            "report_articles": lambda value: ReportArticle(**value),
            "control_columns": lambda value: ControlColumn(**value),
            "bindings": lambda value: binding(**value),
            "proposed_bindings": lambda value: binding(**value),
            "manual_group_scopes": lambda value: scope(**value),
            "report_sha256s": lambda value: value,
            "raster_evidence": lambda value: RasterEvidence(**value),
        }
        try:
            return cls(**{
                key: members(value, conversions[key]) if key in conversions else value
                for key, value in data.items()
            })
        except TypeError as exc:
            raise ValueError("Missing or unrecognized transfer option fields") from exc


def load_transfer_options(path: Path) -> TransferOptions:
    def unique_fields(pairs):
        _unique(tuple(key for key, _ in pairs), "JSON field")
        return dict(pairs)

    path = Path(path).absolute()
    options = TransferOptions.from_dict(json.loads(path.read_text(encoding="utf-8"),
                                                  object_pairs_hook=unique_fields))
    return replace(options, raster_evidence=tuple(
        replace(entry, transcription_path=str(path.parent / entry.transcription_path))
        for entry in options.raster_evidence
    ))


@dataclass(frozen=True)
class Selection:
    ref: SourceRef
    resolved_column: str
    role: str
    raw_token: str
    rendered_value: str
    rule: str
    validation_flags: tuple[str, ...] = ()
    conversion_factor: str = ""


@dataclass(frozen=True)
class TargetDecision:
    target_key: str
    destination: str
    tooling_destination: str
    disposition: str
    selections: tuple[Selection, ...] = ()
    rendered_value: str | None = None
    proposed_tooling: str | None = None
    tooling_write: str | None = None
    reasons: tuple[str, ...] = ()
    validation_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceEvidence:
    report_sha256: str
    source_name: str
    article: str
    kind: str
    source_index: int
    page: int
    visual_lines: tuple[int, ...]
    dim_no: str = ""
    line_no: str = ""
    element_no: str = ""
    element_name: str = ""
    source_type: str = ""
    nominal: str = ""
    upper: str = ""
    lower: str = ""
    actual: str = ""
    deviation: str = ""
    error: str = ""
    axis: str = ""
    detail_axis: str = ""
    detail_nominal: str = ""
    detail_actual: str = ""
    raw_text: str = ""
    balloon_label: str = ""
    candidate_targets: tuple[str, ...] = ()
    selected_targets: tuple[str, ...] = ()
    disposition: str = ""
    actual_column: str = ""
    association_evidence: str = ""
    source_bbox: tuple[float, float, float, float] | None = None
    source_crop: str = ""
    component: str = ""
    source_unit: str = ""
    source_verified: bool | None = None
    extraction_flags: tuple[str, ...] = ()
    mapping_proposals: tuple[str, ...] = ()
    source_review_reference: str = ""


@dataclass(frozen=True)
class PacketCoverage:
    target_rows: int
    result_cells: int
    selected_readings: int
    unique_selected_sources: int
    transferred_targets: int
    partial_targets: int
    existing_targets: int
    unresolved_targets: int
    source_absent_targets: int
    grouped_unassigned_sources: int
    orphan_sources: int
    source_items: int
    other_article_sources: int
    marker_sources: int


@dataclass(frozen=True)
class PacketPlan:
    form_sha256: str
    sheet_name: str
    sheet_path: str
    reports: tuple[ParsedReport, ...]
    options: TransferOptions
    article: str
    decisions: tuple[TargetDecision, ...]
    sources: tuple[SourceEvidence, ...]
    coverage: PacketCoverage
    issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return bool(self.issues)

    @property
    def writes(self) -> tuple[tuple[str, str], ...]:
        if self.blocked:
            return ()
        writes = {}
        for decision in self.decisions:
            if decision.rendered_value is not None:
                writes[decision.destination] = decision.rendered_value
            if decision.tooling_write is not None:
                writes[decision.tooling_destination] = decision.tooling_write
        return tuple(writes.items())
