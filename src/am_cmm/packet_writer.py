"""Build and independently verify the evidence for an OOXML package draft."""

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from os.path import lexists
from pathlib import Path
import re
from shutil import copytree, rmtree
from stat import S_ISDIR

from .packet import plan_packet
from .packet_models import PacketPlan, TransferOptions
from .service import load_package_report
from .workbook import DraftPlan, Form3, read_form3, write_draft


@dataclass(frozen=True)
class PacketWriteProof:
    packet_plan: PacketPlan
    report_inputs: tuple[tuple[Path, str], ...]


_TEST_ONLY_NAME = re.compile(r"(?<![a-z0-9])TEST[ _-]?ONLY(?![a-z0-9])", re.IGNORECASE | re.ASCII)


def packet_output_path(path: Path, options: TransferOptions) -> Path:
    if type(options) is not TransferOptions:
        raise ValueError("Invalid packet write proof")
    if options.raster_evidence and not _TEST_ONLY_NAME.search(path.stem):
        return path.with_name(f"TESTONLY-{path.name}")
    return path


def _crop_fingerprints(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Raster evidence directory is missing or invalid")
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("Raster evidence contains a symbolic link")
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = sha256(path.read_bytes()).hexdigest()
        elif not path.is_dir():
            raise ValueError("Raster evidence contains an unsupported file")
    return files


@dataclass(frozen=True)
class PublishedCrops:
    directory: Path
    directory_id: tuple[int, int]
    files: dict[str, str]

    def _owns_directory(self):
        try:
            info = self.directory.lstat()
        except FileNotFoundError:
            return False
        return S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == self.directory_id

    def verify(self):
        try:
            if self._owns_directory() and _crop_fingerprints(self.directory) == self.files:
                return
        except (OSError, ValueError):
            pass
        raise ValueError("Raster evidence crops changed during transfer; no draft was published")

    def discard(self):
        if self._owns_directory():
            rmtree(self.directory)


def prepare_packet_crops(staging, output_path, sources):
    files = _crop_fingerprints(staging)
    if any(source.source_crop and source.source_crop not in files for source in sources):
        raise ValueError("Raster review references a missing crop; no draft was published")
    if not files:
        return None
    destination = output_path.with_name(f"{output_path.stem}-sources")
    destination.mkdir(mode=0o700, parents=True)
    info = destination.lstat()
    crops = PublishedCrops(destination, (info.st_dev, info.st_ino), files)
    try:
        copytree(staging, destination, dirs_exist_ok=True)
    except BaseException:
        crops.discard()
        raise
    return crops


def _read_digest(path: Path) -> str:
    try:
        return sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"Cannot verify PDF fingerprint for {path.name}") from exc


def _assert_report_digest(source: Path, expected: str, actual: str) -> None:
    if not expected or expected != actual:
        raise ValueError(f"PDF changed during transfer ({source.name}); no draft was published")


def verify_raster_transcription(entry) -> Path:
    path = Path(entry.transcription_path)
    try:
        digest = sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"Cannot verify raster transcription fingerprint ({path.name})") from exc
    if digest != entry.transcription_sha256:
        raise ValueError(f"Raster transcription changed during transfer ({path.name}); no draft was published")
    return path


def validate_packet_inputs(proof: PacketWriteProof, output_path: Path) -> None:
    """Recheck the exact uploaded PDFs and raster transcriptions before publication."""
    for path, digest in proof.report_inputs:
        if output_path.resolve() == path.resolve():
            raise ValueError("Draft output must be distinct from every input report")
        _assert_report_digest(path, digest, _read_digest(path))
    for entry in proof.packet_plan.options.raster_evidence:
        if output_path.resolve() == verify_raster_transcription(entry).resolve():
            raise ValueError("Draft output must be distinct from every input transcription")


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
        "Source kind": {"machine": "Machine record", "raster_block": "Raster block"}.get(evidence.kind, "Balloon text"),
        "Source record": evidence.source_index if machine else "",
        "Source annotation": "" if machine else evidence.source_index,
        "PDF page": evidence.page,
        "Visual lines": visual,
        "Source crop/location": evidence.source_crop or f"PDF page {evidence.page}, visual lines {visual}",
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
        "Source column": evidence.actual_column if machine else "annotation" if evidence.kind == "manual" else "",
        "Source value": evidence.actual if machine else evidence.raw_text,
        "Balloon label": evidence.balloon_label,
        "Candidate targets": ", ".join(evidence.candidate_targets),
        "Selected targets": ", ".join(evidence.selected_targets),
        "Reason": evidence.association_evidence,
        "Source component": evidence.component,
        "Source unit": evidence.source_unit,
        "Source verification": {True: "VERIFIED", False: "HELD"}.get(evidence.source_verified, ""),
        "Source bbox (PDF pt)": ", ".join(map(str, evidence.source_bbox or ())),
        "Source extraction": "; ".join(evidence.extraction_flags),
        "Source review reference": evidence.source_review_reference,
        "Mapping proposal": "\n".join(evidence.mapping_proposals),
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
    proposals = {binding.target_key: binding for binding in packet.options.proposed_bindings}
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
            "Mapping proposal": proposals[decision.target_key].proposal_note if decision.target_key in proposals else "",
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
                "Conversion factor": selection.conversion_factor,
                "Mapping evidence": ref.mapping_evidence,
                "Component value": selection.rendered_value,
                "Rule": selection.rule,
                "Validation": "; ".join(selection.validation_flags),
                "Mapping proposal": source['Mapping proposal'] if selection.rule == 'NUMBERED_CONTINUATION' else row['Mapping proposal'],
            })
    rows.extend(row | {"Status": "SOURCE"} for row in source_rows.values())
    rows.extend({"Status": status, "Reason": message}
                for status, messages in (("ISSUE", packet.issues), ("WARNING", packet.warnings))
                for message in messages)
    return tuple(rows)


def packet_coverage(packet: PacketPlan) -> dict[str, int | str]:
    counts = asdict(packet.coverage)
    counts["list_targets"] = sum(len(decision.selections) > 1 for decision in packet.decisions)
    counts["replaced_targets"] = sum(
        decision.rendered_value is not None and "EXISTING_RESULT_REPLACED" in decision.reasons
        for decision in packet.decisions
    )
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
    test_only = form.test_only or options.draft_test_only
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
    if options.raster_evidence:
        assumptions.append("source-reviewed raster transcriptions")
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
        "summary": (f"{transferred} Results written ({counts['replaced_targets']} replaced); "
                    f"{packet.coverage.existing_targets} existing retained for review"),
        "test_only": "true" if test_only else "false",
    }


def _draft_plan(form, proof):
    packet = proof.packet_plan
    highlights = tuple(sorted(
        decision.destination for target, decision in zip(form.targets, packet.decisions, strict=True)
        if not packet.blocked and (
            decision.rendered_value is not None and _requires_review(decision)
            or ('CONTINUATION_READING_MISSING' in decision.reasons and not target.results_present
                and not target.issue and not target.shared_results)
        )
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
            if target.issue or target.shared_results or target.results_cell in allowed:
                raise ValueError(f"Packet proof attempts to write an unsafe Result at {target.results_cell}")
            replacing = "EXISTING_RESULT_REPLACED" in decision.reasons
            if replacing != target.results_present or (replacing and (
                not decision.selections or any(s.ref.kind != "machine" for s in decision.selections)
            )):
                raise ValueError(f"Packet proof lacks CMM replacement evidence at {target.results_cell}")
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


def validate_packet_proof(draft_plan: DraftPlan, form: Form3, *, evidence_dir: Path) -> DraftPlan:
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
        report = load_package_report(path, packet.options, evidence_dir=evidence_dir)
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
    if type(packet_plan) is not PacketPlan or type(packet_plan.options) is not TransferOptions:
        raise ValueError("Invalid packet write proof")
    output_path = packet_output_path(output_path, packet_plan.options)
    transcriptions = tuple(Path(entry.transcription_path) for entry in packet_plan.options.raster_evidence)
    if any(output_path.resolve() == path.resolve() for path in (form_path, *paths, *transcriptions)):
        raise ValueError("Draft output must be distinct from every input")
    if lexists(output_path):
        raise FileExistsError(f"Output already exists: {output_path}")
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
