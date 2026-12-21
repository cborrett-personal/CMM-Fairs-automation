"""Build and independently verify the evidence for an OOXML package draft."""

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path

from .models import ParsedReport
from .packet import plan_packet
from .packet_models import PacketPlan, TransferOptions
from .parser import parse_cmm
from .workbook import DraftPlan, Form3, read_form3, write_draft


@dataclass(frozen=True)
class PacketWriteProof:
    packet_plan: PacketPlan
    report_inputs: tuple[tuple[Path, str], ...]


def load_package_report(path: Path, options: TransferOptions) -> ParsedReport:
    """Load structured evidence for the selected input profile."""
    report = parse_cmm(path)
    if not report.sha256:
        raise ValueError(f"Cannot read report {path.name}")
    return report


def _read_digest(path: Path) -> str:
    try:
        return sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"Cannot verify PDF fingerprint for {path.name}") from exc


def _assert_report_digest(source: Path, expected: str, actual: str) -> None:
    if not expected or expected != actual:
        raise ValueError(f"PDF changed during transfer ({source.name}); no draft was published")


def validate_packet_inputs(proof: PacketWriteProof, output_path: Path) -> None:
    """Recheck the exact uploaded PDFs immediately before publication."""
    for path, digest in proof.report_inputs:
        if output_path.resolve() == path.resolve():
            raise ValueError("Draft output must be distinct from every input report")
        _assert_report_digest(path, digest, _read_digest(path))


def _source_row(evidence, serial):
    visual = "–".join(map(str, evidence.visual_lines))
    machine = evidence.kind == "machine"
    return {
        "Report": evidence.source_name,
        "Report SHA256": evidence.report_sha256,
        "Article": evidence.article,
        "Source serial": serial,
        "Source ID": f"{evidence.report_sha256}/{evidence.kind}/{evidence.source_index}",
        "Source disposition": evidence.disposition,
        "Source kind": "Machine record" if machine else "Balloon text",
        "Source record": evidence.source_index if machine else "",
        "Source annotation": "" if machine else evidence.source_index,
        "PDF page": evidence.page,
        "Visual lines": visual,
        "Source crop/location": f"PDF page {evidence.page}, visual lines {visual}",
        "CMM Dim No.": evidence.dim_no,
        "CMM line": evidence.line_no if machine else "",
        "Element No.": evidence.element_no,
        "Element name": evidence.element_name,
        "Source characteristic": evidence.source_type,
        "Source nominal": evidence.nominal,
        "Source upper tolerance": evidence.upper,
        "Source lower tolerance": evidence.lower,
        "Source Actual": evidence.actual,
        "Source Deviation": evidence.deviation,
        "Source Error": evidence.error,
        "Axis": evidence.axis,
        "Detail axis": evidence.detail_axis,
        "Detail nominal": evidence.detail_nominal,
        "Detail Actual": evidence.detail_actual,
        "Source raw text": evidence.raw_text,
        "Source column": evidence.actual_column if machine else "annotation",
        "Source value": evidence.actual if machine else evidence.raw_text,
        "Balloon label": evidence.balloon_label,
        "Candidate targets": ", ".join(evidence.candidate_targets),
        "Selected targets": ", ".join(evidence.selected_targets),
        "Reason": evidence.association_evidence,
    }


def _requires_review(decision):
    return decision.disposition == "partial" or any(
        flag != "WITHIN_LIMITS" for flag in decision.validation_flags
    )


def _review_rows(form, packet):
    prefix = "'" + form.sheet_name.replace("'", "''") + "'!"
    serials = {report.sha256: report.identities.get("serial", "") for report in packet.reports}
    source_rows = {
        (evidence.report_sha256, evidence.kind, evidence.source_index): _source_row(evidence, serials[evidence.report_sha256])
        for evidence in packet.sources
    }
    statuses = {
        "source_absent": "SOURCE_ABSENT", "unresolved": "NEEDS_REVIEW", "existing": "KEPT_EXISTING",
        "partial": "PARTIAL_TARGET", "transferred": "TRANSFERRED",
    }
    rows = []
    for target, decision in zip(form.targets, packet.decisions, strict=True):
        status = statuses[decision.disposition]
        if status == "TRANSFERRED" and _requires_review(decision):
            status = "TRANSFERRED_REVIEW_REQUIRED"
        validation = "; ".join(decision.validation_flags)
        row = {
            "Status": status,
            "Char No.": decision.target_key,
            "Destination": prefix + decision.destination if decision.destination else "",
            "Tooling destination": prefix + decision.tooling_destination if decision.tooling_destination else "",
            "Value written": decision.rendered_value,
            "Target disposition": decision.disposition,
            "Reason": "; ".join(decision.reasons),
            "Validation": validation,
            "Target validation": validation,
            "Existing value": target.existing_result if target.results_present else "",
            "Existing tooling": target.existing_tooling if target.tooling_present else "",
            "FAIR requirement": target.requirement,
            "Requirement evidence": target.requirement_evidence,
            "Raw char no.": target.raw_char_no,
            "Characteristic evidence": target.characteristic_evidence,
            "Proposed tooling": decision.proposed_tooling,
            "Tooling written": decision.tooling_write,
            "Mapping reference": packet.options.reference,
        }
        if not decision.selections:
            rows.append(row)
        for selection in decision.selections:
            ref = selection.ref
            source = source_rows[ref.report_sha256, ref.kind, ref.source_index]
            rows.append(source | row | {
                "Source column": selection.resolved_column,
                "Source value": selection.raw_token,
                "Source role": selection.role,
                "Transform": ref.transform,
                "Component value": selection.rendered_value,
                "Rule": selection.rule,
                "Validation": "; ".join(selection.validation_flags),
            })
    rows.extend(row | {"Status": "SOURCE"} for row in source_rows.values())
    rows.extend({"Status": status, "Reason": message}
                for status, messages in (("ISSUE", packet.issues), ("WARNING", packet.warnings))
                for message in messages)
    return tuple(rows)


def packet_coverage(packet: PacketPlan) -> dict[str, int | str]:
    counts = asdict(packet.coverage)
    counts["list_targets"] = sum(len(decision.selections) > 1 for decision in packet.decisions)
    incomplete = packet.blocked or any(counts[key] for key in (
        "partial_targets", "unresolved_targets", "source_absent_targets", "grouped_unassigned_sources",
        "orphan_sources", "existing_targets",
    )) or any(_requires_review(decision) for decision in packet.decisions if decision.rendered_value is not None)
    return counts | {"status": "INCOMPLETE" if incomplete else "COMPLETE"}


def _metadata(form, proof):
    packet = proof.packet_plan
    options = packet.options
    counts = packet_coverage(packet)
    coverage = ", ".join(f"{key.replace('_', ' ')} {value}" for key, value in counts.items() if key != "status")
    identities = ", ".join(f"{key} {value}" for key, value in sorted(form.identities.items()))
    test_only = form.test_only or options.test_only
    assumptions = []
    if options.pairing_confirmed:
        assumptions.append("pairing explicitly confirmed")
    if options.dimensional_units:
        assumptions.append(f"{options.dimensional_units} assumed where units are absent")
    if options.reporting_slots:
        assumptions.append("reporting slots enabled")
    if options.scalar_magnitude:
        assumptions.append("scalar-length magnitude enabled")
    if options.reference:
        assumptions.append(f"decision reference {options.reference}")
    identity = f"Selected article: {packet.article or 'pending'} | FAIR: {identities or 'identifiers absent'}"
    report_inputs = "\n".join(f"{path.name} | SHA-256 {digest}" for path, digest in proof.report_inputs)
    transferred = packet.coverage.transferred_targets + packet.coverage.partial_targets
    return {
        "packet_version": "1",
        "packet_reports": report_inputs,
        "packet_coverage": f"Coverage {counts['status']} — {coverage}",
        "workbook_sha256": packet.form_sha256,
        "status": "BLOCKED" if packet.blocked else "DRAFT",
        "rule": "Evidence-driven package" + (f" | {'; '.join(assumptions)}" if assumptions else ""),
        "identity": identity,
        "summary": f"{transferred} Results written; {packet.coverage.existing_targets} existing retained",
        "test_only": "true" if test_only else "false",
    }


def _draft_plan(form, proof):
    packet = proof.packet_plan
    highlights = tuple(sorted(
        decision.destination for decision in packet.decisions
        if decision.rendered_value is not None and _requires_review(decision) and not packet.blocked
    ))
    return DraftPlan(
        packet.sheet_path, packet.sheet_name, dict(packet.writes), _review_rows(form, packet),
        _metadata(form, proof), packet.issues + packet.warnings, highlights, proof,
    )


def _validate_destinations(form, packet):
    if packet.blocked:
        return
    tooling_owners = defaultdict(list)
    allowed = {}
    for target, decision in zip(form.targets, packet.decisions, strict=True):
        if (target.char_no, target.results_cell, target.tooling_cell) != (
            decision.target_key, decision.destination, decision.tooling_destination
        ):
            raise ValueError("Packet proof contains an unverified destination")
        tooling_owners[target.tooling_cell].append((target, decision))
        if decision.rendered_value is not None:
            if target.issue or target.results_present or target.shared_results or target.results_cell in allowed:
                raise ValueError(f"Packet proof attempts to write an unsafe Result at {target.results_cell}")
            allowed[target.results_cell] = decision.rendered_value
    for address, owners in tooling_owners.items():
        methods = {decision.tooling_write for _, decision in owners} - {None}
        if not methods:
            continue
        method = next(iter(methods))
        if address in allowed or any(
            target.issue or target.tooling_present or not decision.selections
            or decision.rendered_value is None or decision.tooling_write != method
            or decision.proposed_tooling != method or (target.shared_tooling and len(owners) == 1)
            for target, decision in owners
        ):
            raise ValueError(f"Packet proof contains conflicting Tooling evidence at {address}")
        allowed[address] = method
    accountability = {cell.cell for target in form.targets for cell in target.inspection_cells}
    if allowed.keys() & accountability or allowed != dict(packet.writes):
        raise ValueError("Packet proof contains writes outside the verified Result and Tooling anchors")


def validate_packet_proof(draft_plan: DraftPlan, form: Form3) -> DraftPlan:
    """Return a freshly regenerated draft only if it matches all supplied evidence."""
    proof = draft_plan.packet_proof
    if (
        type(proof) is not PacketWriteProof or type(proof.packet_plan) is not PacketPlan
        or type(proof.packet_plan.options) is not TransferOptions
        or type(proof.report_inputs) is not tuple or not proof.report_inputs
        or any(
            type(item) is not tuple or len(item) != 2
            or not isinstance(item[0], Path) or not item[0].is_absolute() or type(item[1]) is not str
            for item in proof.report_inputs
        )
    ):
        raise ValueError("Invalid or missing packet write proof")
    packet = proof.packet_plan
    if not form.reporting_groups or packet.form_sha256 != form.sha256:
        raise ValueError("Workbook changed during transfer; packet proof cannot be verified")
    reports = []
    for path, digest in proof.report_inputs:
        report = load_package_report(path, packet.options)
        _assert_report_digest(path, digest, report.sha256)
        reports.append(report)
    authoritative = plan_packet(form, tuple(reports), packet.options)
    if authoritative != packet:
        raise ValueError("Packet proof differs from the canonical input decisions")
    _validate_destinations(form, authoritative)
    canonical = _draft_plan(form, replace(proof, packet_plan=authoritative))
    if canonical != draft_plan:
        raise ValueError("Packet writes or review evidence differ from the canonical draft")
    return canonical


def write_packet(
    form_path, report_paths, packet_plan: PacketPlan, output_path, *, _report_digests=None,
) -> Path:
    """Write one package draft through the guarded workbook publisher."""
    form_path, output_path = Path(form_path), Path(output_path)
    paths = tuple(Path(path).absolute() for path in report_paths)
    if any(output_path.resolve() == path.resolve() for path in paths):
        raise ValueError("Draft output must be distinct from every input report")
    if type(packet_plan) is not PacketPlan or type(packet_plan.options) is not TransferOptions:
        raise ValueError("Invalid packet write proof")
    form = read_form3(form_path, reporting_groups=True)
    if form.sha256 != packet_plan.form_sha256:
        raise ValueError("Workbook changed during transfer; no draft was published")
    if _report_digests is None:
        _report_digests = tuple(map(_read_digest, paths))
    try:
        proof = PacketWriteProof(packet_plan, tuple(zip(paths, _report_digests, strict=True)))
        draft = _draft_plan(form, proof)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid packet write proof or review evidence") from exc
    return write_draft(form_path, draft, output_path)
