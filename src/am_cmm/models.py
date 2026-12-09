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


@dataclass(frozen=True)
class ParsedReport:
    source: str
    sha256: str
    identities: dict[str, str] = field(default_factory=dict)
    units: str = ""
    records: tuple[Measurement, ...] = ()
    issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
