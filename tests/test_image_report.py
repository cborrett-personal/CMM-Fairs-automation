"""Tests for native raster measurements using invented PDF contents."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image, ImageDraw, ImageFont
import pytest
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def _image_module():
    try:
        from am_cmm import image_report
    except ImportError:
        pytest.fail("The raster MEAS adapter is missing")
    return image_report


def _bitmap(kind, rows, *, swapped_headers=False, heading_pair=None):
    width = 960
    layout = {
        "axis": (("AX", "NOMINAL", "MEAS", "DEV", "+TOL", "-TOL"),
                 (12, 244, 382, 520, 658, 796)),
        "polar": (("Feature", "AX", "NOMINAL", "MEAS", "DEV", "+TOL", "-TOL", "BONUS"),
                  (12, 140, 330, 444, 558, 672, 786, 900)),
    }
    if kind == "report":
        image = Image.new("RGB", (width, 88), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(20)
        draw.rectangle((0, 0, width - 1, 87), outline=(0, 0, 160), width=3)
        draw.text((24, 22), "PART NAME: A-901    REV NUMBER: C", font=font, fill="black")
        draw.text((24, 52), "SER NUMBER: BUYER SAMPLE 4", font=font, fill="black")
        return image
    labels, anchors = layout[kind]
    if swapped_headers:
        labels = (labels[0], "MEAS", "NOMINAL", *labels[3:])
    if heading_pair:
        labels = (labels[0], *heading_pair, *labels[3:])
    height = 72 + sum(len(band) * 32 + 5 for band in rows)
    image = Image.new("RGB", (width, height), (0, 0, 160))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(22)
    draw.rectangle((4, 4, width - 5, 33), fill=(255, 248, 202))
    title = "FEAT-9 CONTROL" if kind == "polar" else "LOC-91 STEP"
    draw.text((12, 8), f"MM   {title}", font=font, fill="black")
    draw.rectangle((4, 39, width - 5, 69), fill=(233, 233, 233))
    for i, (anchor, label) in enumerate(zip(anchors, labels, strict=True)):
        align = "lt" if i == 0 or label == "AX" else "rt"
        draw.text((anchor, 44), label, anchor=align, font=font, fill="black")
    y = 72
    for band in rows:
        draw.rectangle((4, y, width - 5, y + len(band) * 32 - 1), fill=(204, 255, 255))
        for cells in band:
            for i, (anchor, text) in enumerate(zip(anchors, cells, strict=True)):
                align = "lt" if i == 0 or labels[i] == "AX" else "rt"
                draw.text((anchor, y + 6), text, anchor=align, font=font, fill="black")
            y += 32
        y += 5
    return image


def _report(
    directory, *, unknown=False, title="Unrelated filename", variant="", swapped_headers=False,
    heading_pair=None, axis_measurement=None, unbanded_ink=None, clip_width=None, obscure_cell=False,
):
    path = directory / f"{title}.pdf"
    scalar = [
        [("Z", "18.0000", "-3.4130", "-0.2100", "0.0400", "0.0300")],
        [("R", "18.0000", "3.4130", "-0.2100", "0.0400", "0.0300")],
        [("D", "18.0000", "3.4130", "-0.2100", "0.0400", "0.0300")],
        [("FL", "0.0000", "0.1430", "0.1430", "0.0400", "0.0000")],
    ]
    polar = [[
        ("", "PR", "1.2000", "1.4130", "0.2130", "", "", ""),
        ("", "PA", "1.2000", "1.6130", "0.4130", "", "", ""),
        ("BORE_TEST", "TP", "0.0000", "0.0130", "0.0130", "0.0400", "0.0000", "0.0000"),
    ]]
    if axis_measurement is not None:
        scalar[0] = [("Z", "", axis_measurement, "-0.2100", "0.0400", "0.0300")]
    table = _bitmap("axis", scalar, swapped_headers=swapped_headers, heading_pair=heading_pair)
    if unbanded_ink is not None:
        for y in range(183, table.height):
            for x in range(table.width):
                pixel = table.getpixel((x, y))
                if pixel == (204, 255, 255):
                    table.putpixel((x, y), (255, 255, 255))
                elif pixel != (0, 0, 160):
                    table.putpixel((x, y), unbanded_ink)
    images = [_bitmap("report", []), table, _bitmap("polar", polar)]
    if unknown:
        images.append(Image.new("RGB", (100, 100), "violet"))
    pdf = Canvas(str(path), pagesize=(550, 600), invariant=True)
    y = 578
    for image in images:
        image_bytes = BytesIO()
        image.save(image_bytes, "PNG")
        height = image.height / 2
        if image is table and clip_width is not None:
            pdf.saveState()
            clip = pdf.beginPath()
            clip.rect(20, y - height, clip_width, height)
            pdf.clipPath(clip, stroke=0)
        pdf.drawImage(ImageReader(image_bytes), 20, y - height, 480, height)
        if image is table and clip_width is not None:
            pdf.restoreState()
        if image is table and obscure_cell:
            pdf.setFillColorRGB(1, 1, 1)
            pdf.rect(150, y - 53, 66, 17, stroke=0, fill=1)
        y -= height + 6
    if variant:
        pdf.drawString(15, 20, variant)
    pdf.save()
    return path


_VALUES = (
    ("Z", "-3.4130"), ("R", "3.4130"), ("D", "3.4130"), ("FL", "0.1430"),
    ("PR", "1.4130"), ("PA", "1.6130"), ("TP", "0.0130"),
)


def _manifest(report):
    identities, = [entry for entry in report.annotations if entry.reason == "RASTER_REPORT_HEADER"]
    rows = []
    for index, ((component, meas), record) in enumerate(zip(_VALUES, report.records, strict=True)):
        anchor = json.loads(record.raw_text)["anchor"]
        if index < 4:
            label, instance = "LOC-91 STEP", ""
        else:
            label, instance = "FEAT-9 CONTROL", "BORE_TEST"
        rows.append({
            **anchor,
            "feature": label,
            "feature_instance": instance,
            "component": component,
            "unit": "DEG" if component == "PA" else "MM",
            "source_kind": "machine_raster",
            "token": meas,
            "other_columns": {"NOMINAL": "18.0000", "DEV": "-0.2100"} if not index else {},
        })
    return {
        "profile_version": 1,
        "report_sha256": report.sha256,
        "review_reference": "Synthetic crop review",
        "identities": {"part": "A-901", "revision": "C", "serial": "BUYER SAMPLE 4"},
        "identity_evidence": json.loads(identities.text)["anchor"],
        "rows": rows,
    }


def _write(tmp_path, manifest):
    path = tmp_path / "review.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_missing_ocr_keeps_every_meas_slot_and_relative_crop(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    root = tmp_path / "crop-cache"
    report = adapter.parse_meas_pdf(path, evidence_dir=root)

    assert not report.issues
    assert len(report.records) == 7
    assert len({r.visual_lines[0] for r in report.records}) == 7
    assert report.sha256 == sha256(path.read_bytes()).hexdigest()
    for row in report.records:
        assert row.actual_column == "MEAS"
        assert row.actual == row.dim_no == row.line_no == ""
        assert not row.source_verified
        assert "OCR_BACKEND_UNAVAILABLE" in row.extraction_flags
        assert row.source_crop.startswith(report.sha256 + "/")
        assert (root / row.source_crop).is_file()
    assert adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "other-cache") == report


def test_ocr_confidence_one_does_not_approve_missing_meas_sign(tmp_path, monkeypatch):
    adapter = _image_module()
    path = _report(tmp_path)
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    first = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "before").records[0]
    box = json.loads(first.raw_text)["anchor"]["bbox_px"]
    token = {"raw": "3.4130", "confidence": 1.0, "bbox_px": [1, 1, box[2]-box[0]-1, box[3]-box[1]-1]}

    def ocr(paths):
        return {key: (token,) for key in paths if key.endswith("/r001-MEAS.png")}

    monkeypatch.setattr(adapter, "_vision", ocr)
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")
    row = report.records[0]
    assert row.actual == "3.4130"
    assert not row.source_verified
    assert "OCR_REVIEW_REQUIRED" in row.extraction_flags
    assert json.loads(row.raw_text)["column_ocr"]["MEAS"][0]["confidence"] == 1.0


def test_reviewed_meas_keeps_columns_roles_sign_and_source_identity(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    root = tmp_path / "source-crops"
    initial = adapter.parse_meas_pdf(path, evidence_dir=root)
    manifest_path = _write(tmp_path, _manifest(initial))

    report = adapter.parse_meas_pdf(path, transcription=manifest_path, evidence_dir=root)

    assert not report.issues
    assert report.identities == {"part": "A-901", "revision": "C", "serial": "BUYER SAMPLE 4"}
    assert report.units == "mm"
    assert [(r.component, r.actual) for r in report.records] == list(_VALUES)
    assert report.records[0].nominal == "18.0000"
    assert report.records[0].deviation == "-0.2100"
    assert report.records[5].source_unit == "DEG"
    assert report.records[0].source_bbox == initial.records[0].source_bbox
    assert report.records[1].element_name != report.records[2].element_name
    assert all(r.dim_no == "" and r.source_verified for r in report.records)
    assert all("VISUAL_SOURCE_TRANSCRIPTION" in r.extraction_flags for r in report.records)


@pytest.mark.parametrize("problem", [
    "column", "bbox_px", "crop_sha256", "row_id", "duplicate", "partial",
    "review_reference", "identity_evidence", "other_columns", "changed_pdf",
])
def test_invalid_transcription_blocks_all_source_verified_rows(tmp_path, monkeypatch, problem):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    evidence_dir = tmp_path / "source-crops"
    manifest = _manifest(adapter.parse_meas_pdf(path, evidence_dir=evidence_dir))
    row = manifest["rows"][0]
    if problem == "duplicate":
        manifest["rows"].append(deepcopy(row))
    elif problem == "partial":
        manifest["rows"].pop()
    elif problem == "changed_pdf":
        path = _report(tmp_path, variant="New exact input")
    elif problem == "review_reference":
        manifest[problem] = " "
    elif problem == "identity_evidence":
        manifest[problem]["bbox_px"] = [0, 0, 3, 3]
    elif problem == "other_columns":
        row[problem]["MEAS"] = "15.0000"
    else:
        row[problem] = {
            "column": "NOMINAL",
            "bbox_px": [0, 0, 100000, 100000],
            "crop_sha256": "0" * 64,
            "row_id": "unrelated",
        }[problem]

    report = adapter.parse_meas_pdf(path, transcription=_write(tmp_path, manifest), evidence_dir=evidence_dir)

    assert any("TRANSCRIPTION" in issue for issue in report.issues)
    assert len(report.records) == 7
    assert all(not row.source_verified for row in report.records)


def test_unknown_block_has_evidence_and_blocks_even_complete_transcription(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, unknown=True)
    evidence_dir = tmp_path / "source-crops"
    initial = adapter.parse_meas_pdf(path, evidence_dir=evidence_dir)

    assert len(initial.records) == 7
    assert any(a.reason == "RASTER_BLOCK_UNSUPPORTED" for a in initial.annotations)
    report = adapter.parse_meas_pdf(path, transcription=_write(tmp_path, _manifest(initial)), evidence_dir=evidence_dir)
    assert report.issues
    assert all(not row.source_verified for row in report.records)


def test_swapped_meas_and_nominal_heading_is_not_the_supported_profile(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, swapped_headers=True)
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")

    assert any(a.reason == "RASTER_BLOCK_UNSUPPORTED" for a in report.annotations)
    assert report.issues
    assert len(report.records) == 3


@pytest.mark.parametrize("heading_pair", [("SPECIFICATION", "NOMINAL"), ("NOMINAL", "MFAS")])
def test_numeric_spacing_does_not_establish_a_meas_heading(tmp_path, monkeypatch, heading_pair):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, heading_pair=heading_pair)
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")

    assert any(a.reason == "RASTER_BLOCK_UNSUPPORTED" for a in report.annotations)
    assert report.issues
    assert len(report.records) == 3


@pytest.mark.parametrize("alter", [{"clip_width": 55}, {"obscure_cell": True}])
def test_hidden_printed_ink_blocks_review_despite_intact_native_image(tmp_path, monkeypatch, alter):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, **alter)
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")

    assert report.issues
    assert any(a.reason == "RASTER_BLOCK_UNSUPPORTED" for a in report.annotations)
    assert any(record.page == 1 for record in report.records)


def test_clipping_only_an_unused_border_keeps_supported_source(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, clip_width=455)
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")

    assert not report.issues
    assert len(report.records) == 7


def test_overflowing_numeric_cell_cannot_drop_a_minus(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path, axis_measurement="-333333.4130")
    report = adapter.parse_meas_pdf(path, evidence_dir=tmp_path / "crops")

    assert report.issues
    assert all(not row.source_verified for row in report.records)


@pytest.mark.parametrize("ink", [(0, 0, 0), (230, 30, 30), (20, 80, 220)])
def test_row_ink_outside_cyan_body_is_unresolved_source(tmp_path, monkeypatch, ink):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    crops = tmp_path / "crops"
    complete = adapter.parse_meas_pdf(_report(tmp_path), evidence_dir=crops)
    manifest = _manifest(complete)
    path = _report(tmp_path, unbanded_ink=ink)
    report = adapter.parse_meas_pdf(path, evidence_dir=crops)
    header, = [a for a in report.annotations if a.reason == "RASTER_REPORT_HEADER"]
    reviewed_rows = {r["row_id"]: r for r in manifest["rows"]}
    anchors = [json.loads(record.raw_text)["anchor"] for record in report.records]
    manifest.update(
        report_sha256=report.sha256,
        identity_evidence=json.loads(header.text)["anchor"],
        rows=[reviewed_rows[anchor["row_id"]] | anchor for anchor in anchors],
    )
    reviewed = adapter.parse_meas_pdf(path, transcription=_write(tmp_path, manifest), evidence_dir=crops)

    assert all(not record.source_verified for record in reviewed.records)
    assert report.issues
    assert any(a.reason == "RASTER_BLOCK_UNSUPPORTED" for a in report.annotations)


@pytest.mark.parametrize("index,field,value", [
    (4, "unit", "DEG"), (0, "feature_instance", "invented"),
    (4, "block_unit", "MM"), (5, "block_unit", "DEG"),
])
def test_reviewed_roles_cannot_contradict_the_printed_structure(tmp_path, monkeypatch, index, field, value):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    evidence_dir = tmp_path / "crops"
    initial = adapter.parse_meas_pdf(path, evidence_dir=evidence_dir)
    manifest = _manifest(initial)
    manifest["rows"][5]["block_unit"] = "DEG" if index == 4 and field == "block_unit" else "MM"
    manifest["rows"][index][field] = value

    reviewed = adapter.parse_meas_pdf(path, transcription=_write(tmp_path, manifest), evidence_dir=evidence_dir)

    assert any("TRANSCRIPTION" in issue for issue in reviewed.issues)
    assert all(not row.source_verified for row in reviewed.records)


def test_transcription_without_printed_block_unit_keeps_it_unknown(tmp_path, monkeypatch):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    evidence_dir = tmp_path / "crops"
    manifest = _manifest(adapter.parse_meas_pdf(path, evidence_dir=evidence_dir))
    reviewed = adapter.parse_meas_pdf(path, transcription=_write(tmp_path, manifest), evidence_dir=evidence_dir)

    assert not reviewed.issues and all(row.source_verified for row in reviewed.records)
    assert [json.loads(row.raw_text)["block_unit"] for row in reviewed.records[4:]] == ["", "", ""]


@pytest.mark.parametrize("missing_review", [True, False])
def test_local_io_errors_keep_absolute_path_out_of_report(tmp_path, monkeypatch, missing_review):
    adapter = _image_module()
    monkeypatch.setattr(adapter, "_vision", lambda paths: {})
    path = _report(tmp_path)
    kwargs = {"evidence_dir": tmp_path / "crops"}
    if missing_review:
        kwargs["transcription"] = tmp_path / "missing.json"
    else:
        kwargs["evidence_dir"].write_text("unrelated content", encoding="utf-8")

    report = adapter.parse_meas_pdf(path, **kwargs)

    assert report.issues
    assert all(str(tmp_path) not in issue for issue in report.issues)
