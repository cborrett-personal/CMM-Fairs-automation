"""Saved raster package regressions using invented measurements."""

from contextlib import closing
from dataclasses import asdict
from io import BytesIO
import json
from pathlib import Path

from openpyxl import load_workbook
from PIL import ImageDraw, ImageFont
import pytest
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from am_cmm import image_report, packet_writer, service, workbook
from am_cmm.__main__ import main
from am_cmm.packet import plan_packet
from am_cmm.packet_models import TransferOptions, load_transfer_options
from test_image_report import _bitmap, _manifest, _report
import test_packet_writer as text_fixtures
from test_packet_writer import _digest, _pdf, _review
from tools.generate_fixtures import FORMULA, make_workbook


@pytest.fixture(autouse=True)
def disable_vision(monkeypatch):
    monkeypatch.setattr(image_report, "_vision", lambda paths: {})


def _form(path, *, targets=((17, "12", "Diameter"), (18, "13", "Distance"))):
    def edit(book, sheet):
        sheet["B3"] = None
        sheet["B4"] = None
        sheet["B5"] = None
        for row, char, kind in targets:
            sheet[f"C{row}"] = char
            sheet[f"E{row}"] = kind
            sheet[f"F{row}"] = "unreadable requirement symbol"
        sheet["G19"] = 0
        sheet["G20"] = FORMULA
        book.create_sheet("Retain")["B4"] = "other sheet"
        return sheet

    return make_workbook(path, "candidate", mutate=edit)


def _raster(directory):
    name = "Raster"
    pdf = _report(directory, title=name)
    parsed = image_report.parse_meas_pdf(pdf, evidence_dir=directory / "fixture-cache")
    manifest = _manifest(parsed)
    path = directory / f"{name}.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return pdf, {
        "report_sha256": parsed.sha256,
        "transcription_path": str(path),
        "transcription_sha256": _digest(path),
        "reference": manifest["review_reference"],
    }


def _width_raster(directory, name, widths, *, serial="BUYER SAMPLE 4", review_limits=False):
    components = [(feature, "M", token, "MM") for feature, token in widths]
    return _component_raster(directory, name, components, serial=serial, review_limits=review_limits)


def _component_raster(directory, name, components, *, serial="BUYER SAMPLE 4", review_limits=False):
    path = directory / f"{name}.pdf"
    pdf = Canvas(str(path), pagesize=(550, 600), invariant=True)
    report_header = _bitmap("report", [])
    draw = ImageDraw.Draw(report_header)
    draw.rectangle((10, 48, 920, 80), fill="white")
    draw.text((24, 52), f"SER NUMBER: {serial}", font=ImageFont.load_default(20), fill="black")
    images = [report_header]
    for feature, component, token, unit in components:
        width = _bitmap("axis", [[(component, "18.0000", token, "0.2100", "0.0400", "0.0300")]])
        heading = ImageDraw.Draw(width)
        heading.rectangle((6, 6, 950, 32), fill=(255, 248, 202))
        heading.text((12, 8), f"{unit}   {feature}", font=ImageFont.load_default(22), fill="black")
        images.append(width)
    y = 578
    for image in images:
        buffer = BytesIO()
        image.save(buffer, "PNG")
        height = image.height / 2
        pdf.drawImage(ImageReader(buffer), 20, y - height, 480, height)
        y -= height + 6
    pdf.save()
    parsed = image_report.parse_meas_pdf(path, evidence_dir=directory / "fixture-cache")
    header, = [entry for entry in parsed.annotations if entry.reason == "RASTER_REPORT_HEADER"]
    manifest = {
        "profile_version": 1,
        "report_sha256": parsed.sha256,
        "review_reference": "Synthetic native component review",
        "identities": {"part": "A-901", "revision": "C", "serial": serial},
        "identity_evidence": json.loads(header.text)["anchor"],
        "rows": [{
            **json.loads(record.raw_text)["anchor"],
            "feature": feature, "feature_instance": "", "component": component, "source_kind": "machine_raster",
            "token": token, "unit": unit, "other_columns": {
                "NOMINAL": "18.0000", "DEV": "0.2100",
                **({"+TOL": "0.0400", "-TOL": "0.0300"} if review_limits else {}),
            },
        } for (feature, component, token, unit), record in zip(components, parsed.records, strict=True)],
    }
    transcription = directory / f"{name}.json"
    transcription.write_text(json.dumps(manifest), encoding="utf-8")
    return path, {
        "report_sha256": parsed.sha256,
        "transcription_path": str(transcription),
        "transcription_sha256": _digest(transcription),
        "reference": manifest["review_reference"],
    }


def _binding(pdf, char, index, component, role, *, column="MEAS", transform="identity", note=""):
    return {
        "target_key": char,
        "sources": [{
            "report_sha256": _digest(pdf), "kind": "machine", "source_index": index, "column": column,
            "role": role, "transform": transform, "source_component": component,
        }],
        "proposal_note": note,
    }


def _component_binding(pdf, char, selections, layout=True):
    return {
        "target_key": char,
        "component_layout": layout,
        "sources": [_binding(pdf, char, index, component, role)["sources"][0]
                    for index, component, role in selections],
    }


def _options(*, evidence=(), bindings=(), proposals=(), **args):
    return TransferOptions.from_dict({
        "pairing_confirmed": True,
        "dimensional_units": "mm",
        "reference": "Synthetic feature review",
        "raster_evidence": list(evidence),
        "bindings": list(bindings),
        "proposed_bindings": list(proposals),
        **args,
    })


def test_reviewed_meas_and_signed_length_save_from_normal_options_entry(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    pdf, manifest = _raster(tmp_path)
    options = _options(evidence=[manifest], bindings=[
        _binding(pdf, "12", 3, "D", "diameter"),
        _binding(pdf, "13", 1, "Z", "length", transform="magnitude"),
    ])
    profile = tmp_path / "options.json"
    profile.write_text(json.dumps(asdict(options)), encoding="utf-8")
    outcome = service.transfer(form, (pdf,), tmp_path / "result.xlsx", options=load_transfer_options(profile))
    assert not outcome.blocked and outcome.test_only and outcome.transferred == 2
    assert outcome.output_path.name.startswith("TESTONLY")
    with closing(load_workbook(outcome.output_path)) as saved, closing(load_workbook(form)) as original:
        sheet = saved["AS9102 Form 3"]
        assert [sheet[f"G{row}"].value for row in range(17, 21)] == ["3.4130", "3.4130", 0, FORMULA]
        assert [sheet[f"J{row}"].value for row in (17, 18)] == ["CMM", "CMM"]
        for row in range(17, 21):
            for col in "CDEFMN":
                before = original[sheet.title][f"{col}{row}"]
                after = sheet[f"{col}{row}"]
                assert (after.value, after._style) == (before.value, before._style)
        assert saved["Retain"]["B4"].value == "other sheet"
        rows = _review(saved)
        selected = [row for row in rows if row["Component value"]]
        assert [row["Source component"] for row in selected] == ["D", "Z"]
        assert [row["Source value"] for row in selected] == ["3.4130", "-3.4130"]
        assert {row["Source column"] for row in selected} == {"MEAS"}
        assert {row["Source verification"] for row in selected} == {"VERIFIED"}
        assert {row["Source unit"] for row in selected} == {"MM"}
        assert all("TOLERANCE_NOT_VERIFIED" in row["Validation"] for row in selected)
        for row in selected:
            crops = outcome.output_path.with_name(outcome.output_path.stem + "-sources")
            assert (crops / row["Source crop/location"]).is_file()
        assert [row["Source nominal"] for row in selected] == [None, "18.0000"]
        inventory = [row for row in rows if row["Status"] == "SOURCE" and row["Source column"] == "MEAS"]
        assert len(inventory) == 7
        assert "TEST ONLY" in saved["CMM Review"]["A1"].value


@pytest.mark.parametrize(("char", "index", "component", "role", "column", "reason"), [
    ("12", 7, "TP", "length", "MEAS", "SOURCE_ROLE_UNVERIFIED"),
    ("13", 5, "PR", "control", "MEAS", "SOURCE_ROLE_UNVERIFIED"),
    ("13", 7, "PR", "control", "MEAS", "SOURCE_COMPONENT_MISMATCH"),
    ("13", 7, "TP", "control", "Deviation", "SOURCE_COLUMN_MISMATCH"),
])
def test_control_roles_and_alternate_columns_never_write(tmp_path, char, index, component, role, column, reason):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Radius"), (18, "13", "Position")))
    pdf, manifest = _raster(tmp_path)
    options = _options(evidence=[manifest], bindings=[_binding(pdf, char, index, component, role, column=column)])
    outcome = service.transfer_package(form, pdf, tmp_path / "result.xlsx", options=options)
    assert outcome.transferred == 0
    assert any(reason in reason_ for decision in outcome.target_outcomes for reason_ in decision.reasons)


def test_proposed_map_vetoes_matching_bare_dim_and_leaves_trace(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Diameter"), (18, "13", "Diameter")))
    pdf = _pdf(tmp_path / "structured.pdf", dims={"12", "13"}, manual=False)
    proposal = _binding(pdf, "12", 1, "", "diameter", column="Actual", note="Consider a radius difference")
    outcome = service.transfer_package(form, pdf, tmp_path / "result.xlsx", options=_options(proposals=[proposal]))
    assert not outcome.blocked and outcome.transferred == 1
    with closing(load_workbook(outcome.output_path)) as saved:
        sheet = saved["AS9102 Form 3"]
        assert sheet["G17"].value is None
        assert sheet["G18"].value == "5.0060\n5.0040"
        rows = _review(saved)
        assert any("FEATURE_MAPPING_UNVERIFIED" in (row["Reason"] or "") for row in rows if row["Char No."] == "12")
        assert any(row["Candidate targets"] == "12" and "radius difference" in row["Mapping proposal"]
                   for row in rows if row["Status"] == "SOURCE" and row["Mapping proposal"])


def test_explicit_width_slots_follow_feature_map_on_changed_and_reordered_reports(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12B", "Width"), (18, "12C", "Width")))
    first, first_review = _width_raster(tmp_path, "initial", (("WIDTH B", "7.1120"), ("WIDTH C", "9.9050")))
    revised, revised_review = _width_raster(tmp_path, "revised", (("WIDTH C", "9.9030"), ("WIDTH B", "7.0410")))
    first_options = _options(evidence=[first_review], bindings=[
        _binding(first, "12B", 1, "M", "length"), _binding(first, "12C", 2, "M", "length"),
    ])
    initial = service.transfer_package(form, first, tmp_path / "out-initial.xlsx", options=first_options)
    with closing(load_workbook(initial.output_path)) as saved:
        assert [saved["AS9102 Form 3"][f"G{row}"].value for row in (17, 18)] == ["7.1120", "9.9050"]
    with pytest.raises(ValueError, match="report fingerprint"):
        service.transfer_package(form, revised, tmp_path / "stale.xlsx", options=first_options)

    new_options = _options(evidence=[revised_review], bindings=[
        _binding(revised, "12B", 2, "M", "length"), _binding(revised, "12C", 1, "M", "length"),
    ], reporting_slots=True)
    updated = service.transfer_package(form, revised, tmp_path / "out-revised.xlsx", options=new_options)
    with closing(load_workbook(updated.output_path)) as saved:
        assert [saved["AS9102 Form 3"][f"G{row}"].value for row in (17, 18)] == ["7.0410", "9.9030"]
        source_rows = [row for row in _review(saved) if row["Component value"]]
        assert [row["Source nominal"] for row in source_rows] == ["18.0000", "18.0000"]
        assert [row["Source Deviation"] for row in source_rows] == ["0.2100", "0.2100"]
        assert [row["Source record"] for row in source_rows] == ["2", "1"]


@pytest.mark.parametrize(("feature", "kind"), [
    ("DIST3 - FACE A TO FACE B", "Width"), ("DISTANCE 3", "Width"), ("WIDTH B", "Distance"),
])
def test_verified_pcdmis_distance_or_width_context_authorizes_compatible_scalar(tmp_path, feature, kind):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", kind),))
    pdf, evidence = _width_raster(tmp_path, "scalar", ((feature, "0.1234"),))
    options = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 1, "M", "length")])
    result = service.transfer_package(form, pdf, tmp_path / "out.xlsx", options=options)
    assert not result.blocked and result.transferred == 1
    with closing(load_workbook(result.output_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value == "0.1234"


@pytest.mark.parametrize(("target", "main_feature", "extra_feature", "extra_component", "extra_role"), [
    ("Perpendicularity", "FCPERP8 CYLINDER A", "LOC11", "X", "length"),
    ("Parallelism", "FCFPARL8 BOTTOM PLANE", "LOC16", "FL", "control"),
    ("Cylindricity", "FCCYL8 CYLINDER A", "FCFPERP5 CYLINDER A", "M", "control"),
])
def test_ordered_component_layout_uses_native_roles_and_holds_compound_validation(
    tmp_path, target, main_feature, extra_feature, extra_component, extra_role,
):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", target),))
    pdf, evidence = _component_raster(tmp_path, "components", (
        (main_feature, "M", "0.0420", "MM"), (extra_feature, extra_component, "0.1070", "MM"),
    ))
    selectors = [(2, extra_component, extra_role), (1, "M", "control")]
    default = _options(evidence=[evidence], bindings=[_component_binding(pdf, "12", selectors, layout=False)])
    held = service.transfer_package(form, pdf, tmp_path / "held.xlsx", options=default)
    assert not held.blocked and held.transferred == 0
    assert held.target_outcomes[0].disposition == "unresolved"

    approved = _options(evidence=[evidence], bindings=[_component_binding(pdf, "12", selectors)])
    saved = service.transfer_package(form, pdf, tmp_path / "approved.xlsx", options=approved)
    assert not saved.blocked and saved.transferred == 1
    assert "COMPOUND_REQUIREMENT_VALIDATION_PENDING" in saved.target_outcomes[0].validation_flags
    assert saved.target_outcomes[0].disposition == "partial"
    with closing(load_workbook(saved.output_path)) as book:
        sheet = book["AS9102 Form 3"]
        assert sheet["G17"].value == "0.1070\n0.0420"
        assert sheet["J17"].value == "CMM"
        rows = [row for row in _review(book) if row["Component value"]]
        assert [(row["Source component"], row["Source role"]) for row in rows] == [
            (extra_component, extra_role), ("M", "control"),
        ]
        assert all("COMPOUND_REQUIREMENT_VALIDATION_PENDING" in row["Validation"] for row in rows)


@pytest.mark.parametrize(("feature", "component", "unit", "role", "expected"), [
    ("LOC12", "X", "MM", "control", "SOURCE_ROLE_UNVERIFIED"),
    ("LOC12", "X", "", "length", "SOURCE_UNIT_UNVERIFIED"),
    ("UNKNOWN", "M", "MM", "control", "SOURCE_ROLE_UNVERIFIED"),
    ("FCCYL8", "M", "MM", "length", "SOURCE_ROLE_UNVERIFIED"),
])
def test_bad_ordered_component_holds_entire_target(tmp_path, feature, component, unit, role, expected):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Perpendicularity"),))
    pdf, evidence = _component_raster(tmp_path, "components", (
        ("FCPERP8", "M", "0.0420", "MM"), (feature, component, "0.1070", unit),
    ))
    binding = _component_binding(pdf, "12", [(1, "M", "control"), (2, component, role)])
    options = _options(evidence=[evidence], bindings=[binding])
    result = service.transfer_package(form, pdf, tmp_path / "held.xlsx", options=options)
    assert not result.blocked and result.transferred == 0
    assert expected in result.target_outcomes[0].reasons
    with closing(load_workbook(result.output_path)) as saved:
        rows = [row for row in _review(saved) if row["Status"] == "SOURCE" and row["Source column"] == "MEAS"]
        assert [row["Candidate targets"] for row in rows] == ["12", "12"]
        assert saved["AS9102 Form 3"]["G17"].value is None


def test_unapproved_ordered_component_layout_never_writes(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Perpendicularity"),))
    pdf, evidence = _component_raster(tmp_path, "proposed", (
        ("FCPERP8", "M", "0.0420", "MM"), ("LOC12", "X", "0.1070", "MM"),
    ))
    proposal = _component_binding(pdf, "12", [(1, "M", "control"), (2, "X", "length")])
    options = _options(evidence=[evidence], proposals=[proposal])
    result = service.transfer_package(form, pdf, tmp_path / "held.xlsx", options=options)
    assert not result.blocked and result.transferred == 0
    assert "FEATURE_MAPPING_UNVERIFIED" in result.target_outcomes[0].reasons


@pytest.mark.parametrize("raster", [False, True])
def test_unresolved_transform_stays_held_if_proposal_is_moved_to_approved(tmp_path, raster):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Diameter"), (18, "13", "Diameter")))
    if raster:
        pdf, entry = _component_raster(tmp_path, "pending", (
            ("BORE A", "D", "5.0001", "MM"), ("BORE B", "D", "5.0002", "MM"),
        ))
        evidence, component, column = [entry], "D", "MEAS"
    else:
        pdf = _pdf(tmp_path / "structured.pdf", manual=False, measurements=[
            ("12", "10", "1", "Diameter", "5.0000", "5.0001"),
            ("12", "20", "2", "Diameter", "5.0000", "5.0002"),
            ("13", "30", "3", "Diameter", "5.0000", "5.0060"),
            ("13", "40", "4", "Diameter", "5.0000", "5.0040"),
        ])
        evidence, component, column = [], "", "Actual"
    note = "Requested radius difference requires engineering approval."
    proposal = _binding(pdf, "12", 2, component, "diameter", column=column, transform="unresolved", note=note)
    proposal["sources"].extend(_binding(pdf, "12", 1, component, "diameter", column=column)["sources"])
    reviewed = service.transfer_package(form, pdf, tmp_path / "pending.xlsx",
                                        options=_options(evidence=evidence, proposals=[proposal]))
    assert "FEATURE_MAPPING_UNVERIFIED" in reviewed.target_outcomes[0].reasons
    with closing(load_workbook(reviewed.output_path)) as book:
        rows = [row for row in _review(book) if row["Candidate targets"] == "12"]
        assert any("transform unresolved" in (row["Mapping proposal"] or "") and "radius difference" in row["Mapping proposal"]
                   for row in rows)
        assert book["AS9102 Form 3"]["G17"].value is None

    approved = _options(evidence=evidence, bindings=[proposal])
    held = service.transfer_package(form, pdf, tmp_path / "approved.xlsx", options=approved)
    assert not held.blocked
    assert "TRANSFORM_UNVERIFIED" in held.target_outcomes[0].reasons
    with closing(load_workbook(held.output_path)) as book:
        assert book["AS9102 Form 3"]["G17"].value is None
        traces = {row["Source record"]: row["Mapping proposal"] or "" for row in _review(book)
                  if row["Status"] == "SOURCE" and row["Candidate targets"] == "12"}
        printed_column = f"{column} component {component}" if component else column
        assert traces == {
            "2": f"12: {printed_column}, role diameter, transform unresolved, source 1 of 2 — {note} [Synthetic feature review]",
            "1": f"12: {printed_column}, role diameter, transform identity, source 2 of 2 — {note} [Synthetic feature review]",
        }
        if not raster:
            assert book["AS9102 Form 3"]["G18"].value == "5.0060\n5.0040"


def test_ordered_component_layout_cannot_change_primary_type_or_structured_rules(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Diameter"),))
    pdf, evidence = _component_raster(tmp_path, "no-primary", (
        ("FCPARA8", "M", "0.0420", "MM"), ("LOC12", "FL", "0.1070", "MM"),
    ))
    binding = _component_binding(pdf, "12", [(1, "M", "control"), (2, "FL", "control")])
    result = service.transfer_package(form, pdf, tmp_path / "no-primary.xlsx",
                                      options=_options(evidence=[evidence], bindings=[binding]))
    assert result.transferred == 0
    assert "COMPONENT_LAYOUT_PRIMARY_ROLE_UNVERIFIED" in result.target_outcomes[0].reasons

    structured = _pdf(tmp_path / "structured.pdf", dims={"12", "13"}, manual=False)
    refs = [_binding(structured, "12", i, "", "diameter", column="Actual")["sources"][0] for i in (1, 2)]
    options = _options(bindings=[{"target_key": "12", "component_layout": True, "sources": refs}])
    result = service.transfer_package(form, structured, tmp_path / "structured-out.xlsx", options=options)
    assert "COMPONENT_LAYOUT_REQUIRES_MEAS" in result.target_outcomes[0].reasons
    assert result.target_outcomes[0].rendered_value is None


def test_ordered_component_layout_does_not_authorize_source_reuse(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Perpendicularity"), (18, "13", "Perpendicularity")))
    pdf, evidence = _component_raster(tmp_path, "reuse", (
        ("FCPERP8", "M", "0.0420", "MM"), ("LOC12", "X", "0.1070", "MM"), ("LOC13", "X", "0.0770", "MM"),
    ))
    options = _options(evidence=[evidence], bindings=[
        _component_binding(pdf, "12", [(1, "M", "control"), (2, "X", "length")]),
        _component_binding(pdf, "13", [(1, "M", "control"), (3, "X", "length")]),
    ])
    result = service.transfer_package(form, pdf, tmp_path / "held.xlsx", options=options)
    assert result.blocked and result.transferred == 0
    assert any("SOURCE_REUSE_UNAPPROVED" in message for message in result.messages)


@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_component_layout_requires_explicit_boolean(tmp_path, value):
    pdf = _report(tmp_path)
    with pytest.raises(ValueError, match="explicit boolean"):
        _options(bindings=[_component_binding(pdf, "12", [(1, "Z", "length")], layout=value)])


@pytest.mark.parametrize("confidence_one", [False, True])
def test_no_ocr_or_confidence_one_retains_inventory_and_holds_the_actual(tmp_path, monkeypatch, confidence_one):
    form = _form(tmp_path / "input.xlsx")
    pdf = _report(tmp_path)
    if confidence_one:
        def ocr(paths):
            return {key: ({"raw": "3.4130", "confidence": 1.0, "bbox_px": [1, 1, 12, 7]},)
                    for key in paths if key.endswith("/r001-MEAS.png")}
        monkeypatch.setattr(image_report, "_vision", ocr)
    options = _options(bindings=[_binding(pdf, "13", 1, "Z", "length", transform="magnitude")])
    result = service.transfer_package(form, pdf, tmp_path / "out.xlsx", options=options)
    assert not result.blocked and result.transferred == 0
    assert "OCR_VALUE_UNCERTAIN" in result.target_outcomes[1].reasons
    with closing(load_workbook(result.output_path)) as saved:
        rows = [row for row in _review(saved) if row["Status"] == "SOURCE"]
        assert len([row for row in rows if row["Source column"] == "MEAS"]) == 7
        assert len([row for row in rows if row["Source kind"] == "Raster block"]) == 3
        held = next(row for row in rows if row["Candidate targets"] == "13")
        assert held["Source verification"] == "HELD"
        assert held["Source value"] == ("3.4130" if confidence_one else None)
        assert "OCR_VALUE_UNCERTAIN" in held["Source extraction"]
        if confidence_one:
            assert json.loads(held["Source raw text"])["column_ocr"]["MEAS"][0]["confidence"] == 1.0
        else:
            assert "OCR_BACKEND_UNAVAILABLE" in held["Source extraction"]


def test_complementary_article_alias_preserves_both_reported_serials_and_proposals(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12B", "Width"), (18, "12C", "Width")))
    one, review_one = _width_raster(tmp_path, "One", (("WIDTH B", "7.1120"),), serial="SAMPLE FOUR BUYER")
    two, review_two = _width_raster(tmp_path, "Two", (("WIDTH C", "9.9030"),), serial="BUYER SAMPLE FOUR")
    proposals = [
        _binding(one, "12B", 1, "M", "length", note="Check feature B"),
        _binding(two, "12C", 1, "M", "length", note="Check feature C"),
    ]
    evidence = [review_one, review_two]
    default_options = _options(evidence=evidence, proposals=proposals)
    pending = service.transfer_package(form, [one, two], tmp_path / "pending.xlsx", options=default_options)
    assert pending.blocked and pending.transferred == 0
    assert any("ARTICLE_SELECTION_REQUIRED" in message for message in pending.messages)
    alias_options = _options(
        evidence=evidence, proposals=proposals, selected_article="Synthetic candidate",
        report_articles=[{"report_sha256": _digest(pdf), "article": "Synthetic candidate"} for pdf in (one, two)],
    )
    result = service.transfer_package(form, [one, two], tmp_path / "alias.xlsx", options=alias_options)
    assert not result.blocked and result.transferred == 0
    with closing(load_workbook(result.output_path)) as saved:
        rows = _review(saved)
        sources = [row for row in rows if row["Status"] == "SOURCE" and row["Source column"] == "MEAS"]
        assert [(row["Source serial"], row["Article"], row["Candidate targets"]) for row in sources] == [
            ("SAMPLE FOUR BUYER", "Synthetic candidate", "12B"), ("BUYER SAMPLE FOUR", "Synthetic candidate", "12C"),
        ]
        assert all("Check feature" in row["Mapping proposal"] for row in sources)
        assert [saved["AS9102 Form 3"][f"G{row}"].value for row in (17, 18)] == [None, None]


def test_geopak_markers_prevent_raster_fallback(tmp_path):
    pdf = _report(tmp_path, variant="GEOPAK Measurement Report")
    report = service.load_package_report(pdf, _options())
    assert not report.records and not report.annotations
    assert any("GEOPAK" in issue for issue in report.issues)


def test_cli_resolves_evidence_from_options_file_directory(tmp_path, capsys):
    form = _form(tmp_path / "input.xlsx")
    pdf, evidence = _raster(tmp_path)
    evidence["transcription_path"] = "Raster.json"
    options = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 3, "D", "diameter")])
    profile = tmp_path / "options.json"
    profile.write_text(json.dumps(asdict(options)), encoding="utf-8")
    assert main(["transfer", "--form3", str(form), "--report", str(pdf),
                 "--output", str(tmp_path / "cli.xlsx"), "--options", str(profile)]) == 0
    saved_path = tmp_path / "TESTONLY-cli.xlsx"
    assert str(saved_path) in capsys.readouterr().out
    with closing(load_workbook(saved_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value == "3.4130"


@pytest.mark.parametrize("invalid", ["hash", "reference", "boolean", "unknown", "duplicate"])
def test_raster_evidence_requires_unambiguous_exact_options(tmp_path, invalid):
    _, evidence = _raster(tmp_path)
    entries = [evidence]
    if invalid == "hash":
        evidence["transcription_sha256"] = "1234"
    elif invalid == "reference":
        evidence["reference"] = " "
    elif invalid == "boolean":
        evidence["transcription_path"] = True
    elif invalid == "unknown":
        evidence["verified"] = True
    else:
        entries.append(evidence)
    with pytest.raises(ValueError):
        _options(evidence=entries)


def test_m_control_needs_reviewed_feature_context(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Perpendicularity"), (18, "13", "Perpendicularity")))
    pdf, evidence = _width_raster(tmp_path, "controls", (("UNIDENTIFIED", "7.1120"), ("PERPENDICULARITY", "0.0120")))
    options = _options(evidence=[evidence], bindings=[
        _binding(pdf, "12", 1, "M", "control"), _binding(pdf, "13", 2, "M", "control"),
    ])
    result = service.transfer_package(form, pdf, tmp_path / "control.xlsx", options=options)
    assert not result.blocked and result.transferred == 1
    assert "SOURCE_ROLE_UNVERIFIED" in result.target_outcomes[0].reasons
    with closing(load_workbook(result.output_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value is None
        assert saved["AS9102 Form 3"]["G18"].value == "0.0120"


def test_stale_or_malformed_review_cache_cannot_authorize_a_value(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    pdf, evidence = _raster(tmp_path)
    manifest = Path(evidence["transcription_path"])
    original = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 3, "D", "diameter")])
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="transcription changed"):
        service.transfer_package(form, pdf, tmp_path / "stale.xlsx", options=original)
    evidence["transcription_sha256"] = _digest(manifest)
    malformed = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 3, "D", "diameter")])
    result = service.transfer_package(form, pdf, tmp_path / "malformed.xlsx", options=malformed)
    assert result.blocked and result.transferred == 0
    assert any("RASTER_TRANSCRIPTION_INVALID" in message for message in result.messages)


@pytest.mark.parametrize("changed", ["transcription", "report", "workbook", "crop", "secondary_crop", "missing_crop"])
def test_prepublication_change_never_publishes_draft(tmp_path, monkeypatch, changed):
    form = _form(tmp_path / "input.xlsx")
    pdf, manifest = _raster(tmp_path)
    options = _options(evidence=[manifest], bindings=[_binding(pdf, "12", 3, "D", "diameter")])
    original = workbook._reopen

    def reopen(*args):
        original(*args)
        if changed in {"crop", "secondary_crop", "missing_crop"}:
            sidecar = tmp_path / "TESTONLY-result-sources"
            label = "NOMINAL" if changed == "secondary_crop" else "MEAS"
            crop = next(sidecar.rglob(f"*-{label}.png"))
            if changed == "missing_crop":
                crop.unlink()
            else:
                crop.write_bytes(b"changed crop")
        else:
            source = {"transcription": tmp_path / "Raster.json", "report": pdf, "workbook": form}[changed]
            source.write_bytes(source.read_bytes() + b"\n")

    monkeypatch.setattr(workbook, "_reopen", reopen)
    with pytest.raises(ValueError, match="changed during transfer"):
        service.transfer_package(form, pdf, tmp_path / "result.xlsx", options=options)
    assert sorted(tmp_path.glob("*.xlsx")) == [form]
    assert not list(tmp_path.glob("*-sources"))


@pytest.mark.parametrize("mixed", [False, True])
def test_explicit_raster_evidence_does_not_hide_structured_profile(tmp_path, monkeypatch, mixed):
    form = _form(tmp_path / "input.xlsx")
    if mixed:
        class MixedCanvas(Canvas):
            def save(self):
                bitmap = _bitmap("axis", [[("D", "18.0000", "3.4130", "-0.2100", "0.0400", "0.0300")]])
                buffer = BytesIO()
                bitmap.save(buffer, "PNG")
                self.drawImage(ImageReader(buffer), 20, 320, 480, bitmap.height / 2)
                super().save()

        monkeypatch.setattr(text_fixtures, "Canvas", MixedCanvas)
        path = _pdf(tmp_path / "mixed.pdf", dims={"12"}, manual=False)
    else:
        path = _report(tmp_path, variant="GEOPAK Measurement Report")
    _, evidence = _raster(tmp_path)
    evidence["report_sha256"] = _digest(path)
    options = _options(evidence=[evidence], bindings=[_binding(path, "12", 1, "D", "diameter")])

    def unexpected(*args, **kwargs):
        pytest.fail("A declared or partially parsed GEOPAK profile must not reach the raster adapter")

    monkeypatch.setattr(image_report, "parse_meas_pdf", unexpected)
    result = service.transfer_package(form, path, tmp_path / "mixed-review.xlsx", options=options)
    assert result.blocked and result.transferred == 0
    assert any("RASTER_PROFILE_CONFLICT" in message for message in result.messages)
    if mixed:
        with closing(load_workbook(result.output_path)) as saved:
            evidence = [row for row in _review(saved) if row["Status"] == "SOURCE"]
            assert [(row["Source column"], row["Source value"], row["Source serial"]) for row in evidence] == [
                ("Actual", "10.0042", "41"),
            ]


@pytest.mark.parametrize("feature", ["PERPENDICULARITY 1", "CYLINDRICITY", "UNIDENTIFIED"])
def test_m_cannot_be_written_as_length_without_positive_scalar_context(tmp_path, feature):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Width"),))
    pdf, evidence = _width_raster(tmp_path, "native", ((feature, "0.0012"),))
    options = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 1, "M", "length")])
    result = service.transfer_package(form, pdf, tmp_path / "out.xlsx", options=options)
    assert result.transferred == 0
    assert "SOURCE_ROLE_UNVERIFIED" in result.target_outcomes[0].reasons


def test_geopak_component_conflict_cannot_be_ignored(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    pdf = _pdf(tmp_path / "structured.pdf", dims={"12"}, manual=False)
    options = _options(bindings=[_binding(pdf, "12", 1, "TP", "diameter", column="Actual")])
    result = service.transfer_package(form, pdf, tmp_path / "out.xlsx", options=options)
    assert result.blocked and result.transferred == 0
    assert any("SOURCE_COMPONENT_UNSUPPORTED" in message for message in result.messages)


def test_raster_limits_compare_signed_interval_and_validate_program_independently(tmp_path):
    form = _form(tmp_path / "input.xlsx", targets=((17, "12", "Width"), (18, "13", "Width")))
    with closing(load_workbook(form)) as book:
        book["AS9102 Form 3"]["F17"] = "18 +0.040/-0.030"
        book.save(form)
    pdf, evidence = _width_raster(
        tmp_path, "widths", (("WIDTH B", "18.0050"), ("WIDTH C", "18.5100")), review_limits=True,
    )
    options = _options(evidence=[evidence], bindings=[
        _binding(pdf, "12", 1, "M", "length"), _binding(pdf, "13", 2, "M", "length"),
    ])
    result = service.transfer_package(form, pdf, tmp_path / "out.xlsx", options=options)
    assert result.transferred == 2
    first, second = result.target_outcomes[:2]
    assert "PROGRAM_REQUIREMENT_TOLERANCE_CONFLICT" not in first.validation_flags
    assert "PROGRAM_OUT_OF_TOLERANCE" not in first.validation_flags
    assert "TOLERANCE_NOT_VERIFIED" in second.validation_flags
    assert "PROGRAM_OUT_OF_TOLERANCE" in second.validation_flags
    with closing(load_workbook(result.output_path)) as saved:
        chosen = [row for row in _review(saved) if row["Component value"]]
        assert [row["Source lower tolerance"] for row in chosen] == ["0.0300", "0.0300"]


def test_direct_writer_marks_output_and_delivers_every_review_crop(tmp_path):
    form = _form(tmp_path / "input.xlsx")
    pdf, evidence = _raster(tmp_path)
    options = _options(evidence=[evidence], bindings=[_binding(pdf, "12", 3, "D", "diameter")])
    report = service.load_package_report(pdf, options, evidence_dir=tmp_path / "loaded")
    plan = plan_packet(workbook.read_form3(form, reporting_groups=True), (report,), options)
    saved_path = packet_writer.write_packet(form, (pdf,), plan, tmp_path / "notestonlyctrl.xlsx")
    assert saved_path.name == "TESTONLY-notestonlyctrl.xlsx"
    sidecar = saved_path.with_name(saved_path.stem + "-sources")
    with closing(load_workbook(saved_path)) as saved:
        assert saved["AS9102 Form 3"]["G17"].value == "3.4130"
        rows = [row for row in _review(saved) if row["Status"] == "SOURCE"]
        for row in rows:
            assert (sidecar / row["Source crop/location"]).is_file()
            data = json.loads(row["Source raw text"])
            assert all((sidecar / crop).is_file() for crop in data.get("column_crops", {}).values())

    orphan = tmp_path / "TESTONLY-orphan-sources"
    orphan.mkdir()
    sentinel = orphan / "prior-crop.png"
    sentinel.write_bytes(b"existing evidence")
    with pytest.raises(FileExistsError):
        packet_writer.write_packet(form, (pdf,), plan, tmp_path / "orphan.xlsx")
    assert sentinel.read_bytes() == b"existing evidence"
    assert not (tmp_path / "TESTONLY-orphan.xlsx").exists()
