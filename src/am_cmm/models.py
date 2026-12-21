"""Evidence passed from the PDF parser to the transfer policy."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Measurement:
    dim_no: str
    line_no: str
    element_no: str
    characteristic: str
    nominal: str
    upper: str
    lower: str
    actual: str
    error: str
    page: int
    visual_lines: tuple[int, int]
    raw_text: str
    element_name: str = ""
    deviation: str = ""
    axis: str = ""
    detail_axis: str = ""
    detail_nominal: str = ""
    detail_actual: str = ""
    actual_column: str = "Actual"
    balloon_label: str = ""
    balloon_location: tuple[int, int] | None = None
    blank_dim_context: str = ""
    preceding_dim_no: str = ""
    source_verified: bool = True
    source_bbox: tuple[float, float, float, float] | None = None
    source_crop: str = ""
    component: str = ""
    source_unit: str = ""
    extraction_flags: tuple[str, ...] = ()

    @property
    def is_scalar(self) -> bool:
        return not any((self.axis, self.detail_axis, self.detail_nominal, self.detail_actual))


@dataclass(frozen=True)
class ReportAnnotation:
    page: int
    visual_lines: tuple[int, ...]
    text: str
    balloon_label: str
    reason: str


@dataclass(frozen=True)
class ParsedReport:
    source: str
    sha256: str
    identities: dict[str, str] = field(default_factory=dict)
    units: str = ""
    records: tuple[Measurement, ...] = ()
    issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    annotations: tuple[ReportAnnotation, ...] = ()
