"""Read the supported raster MEAS table profile and source-reviewed transcriptions.

A version 1 transcription is a JSON object with `report_sha256`, `profile_version`,
`review_reference`, `identities`, `identity_evidence`, and `rows`. Identity
evidence copies the anchor of a RASTER_REPORT_HEADER annotation. The identities
object carries source-reviewed part/drawing/revision/serial/setup strings.

Each row copies the anchor from that slot's raw_text and adds `feature`,
`feature_instance`, `component`, `unit`, `source_kind` (machine_raster),
`token` (exact printed MEAS), and `other_columns` (optional checked values).
An optional `block_unit` preserves the table's printed unit where it differs
from or does not establish the component unit. No FAIR binding is accepted here.

All anchor boxes are half-open native pixels. Pixel digests cover the ASCII
prefix `RGB:<width>:<height>:` followed by the crop's row-major RGB bytes.
Reported PDF boxes are top-left points.
"""

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
import pdfplumber
import pypdfium2 as pdfium

from .models import Measurement, ParsedReport, ReportAnnotation

PROFILE_VERSION = 1
TableBox = tuple[int, int, int, int]
PageBox = tuple[float, float, float, float]
_MEAS = "MEAS"
_NUMERIC_COLUMNS = ("NOMINAL", _MEAS, "DEV", "+TOL", "-TOL", "BONUS")
_NUMERIC = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?\Z")
_CYAN = (204, 255, 255)
_GREY = (233, 233, 233)
_YELLOW = (255, 248, 202)
_WHITE = (255, 255, 255)
_IDENTITY_KEYS = {"drawing", "part", "revision", "serial", "setup"}
_REVIEW_KEYS = {"feature", "feature_instance", "component", "unit", "source_kind",
                "token", "other_columns", "block_unit"}
_ANGULAR = {"A", "PA"}
_LINEAR = {"D", "FL", "M", "PR", "R", "RN", "TP", "X", "Y", "Z", "CYLINDRICITY",
           "PARALLELISM", "PERPENDICULARITY"}
_PIXEL_TOLERANCE = ImageFilter.MaxFilter(3)


@dataclass(frozen=True)
class _Raster:
    page: int
    index: int
    bbox: PageBox
    image: Image.Image

    def page_box(self, box: TableBox) -> PageBox:
        x0, y0, x1, y1 = self.bbox
        width, height = self.image.size
        left, top, right, bottom = box
        return (
            round(x0 + (x1 - x0) * left / width, 6),
            round(y0 + (y1 - y0) * top / height, 6),
            round(x0 + (x1 - x0) * right / width, 6),
            round(y0 + (y1 - y0) * bottom / height, 6),
        )


@dataclass(frozen=True)
class _Slot:
    anchor: dict[str, Any]
    sequence: int
    page_bbox: PageBox
    block_bbox: PageBox
    block_crop: str
    header_crop: str
    kind: str
    headers: dict[str, list[int]]
    column_boxes: dict[str, TableBox]
    column_crops: dict[str, str]
    present_columns: frozenset[str]


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _pixel_digest(image: Image.Image) -> str:
    prefix = f"RGB:{image.width}:{image.height}:".encode("ascii")
    return sha256(prefix + image.tobytes()).hexdigest()


def _decode(image: dict) -> Image.Image:
    stream = image["stream"]
    colors = image["colorspace"]
    size = tuple(image["srcsize"])
    if (not all(type(n) is int and n > 0 for n in size)
        or image["bits"] != 8 or image["imagemask"]
        or {"Mask", "SMask", "Decode"}.intersection(stream.attrs)):
        raise ValueError("unsupported native image sample format")
    data = stream.get_data()
    if len(colors) == 1 and getattr(colors[0], "name", None) == "DeviceRGB":
        if len(data) == 3 * size[0] * size[1]:
            return Image.frombytes("RGB", size, data)
    elif (len(colors) == 4 and getattr(colors[0], "name", None) == "Indexed"
          and getattr(colors[1], "name", None) == "DeviceRGB" and isinstance(colors[3], bytes)
          and len(data) == size[0] * size[1]):
        pixels = Image.frombytes("P", size, data)
        pixels.putpalette(colors[3])
        return pixels.convert("RGB")
    raise ValueError("unsupported native image color space or encoding")


def _ranges(points, gap: int = 0) -> list[list[int]]:
    spans: list[list[int]] = []
    for point in points:
        if spans and point <= spans[-1][1] + gap:
            spans[-1][1] = point + 1
        else:
            spans.append([point, point + 1])
    return spans


def _ink(image: Image.Image) -> Image.Image:
    r, g, b = image.split()
    return ImageChops.lighter(ImageChops.lighter(r, g), b).point(
        lambda value: 255 if value < 150 else 0
    )


def _normalized_glyph(mask: Image.Image, bbox: TableBox) -> Image.Image:
    return mask.crop(bbox).resize((18, 24), Image.Resampling.BILINEAR).point(
        lambda value: 255 if value > 110 else 0
    )


@lru_cache(maxsize=1)
def _glyph_templates() -> tuple:
    """Independent sans-serif reference letters and confusable digits."""
    font = ImageFont.load_default(size=38)
    glyphs = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        image = Image.new("RGB", (60, 60), "white")
        ImageDraw.Draw(image).text((1, 0), letter, font=font, fill="black")
        mask = _ink(image)
        glyph = _normalized_glyph(mask, mask.getbbox())
        glyphs.append((letter, glyph, glyph.filter(_PIXEL_TOLERANCE)))
    return tuple(glyphs)


def _glyph_distance(mask: Image.Image, bbox: TableBox) -> tuple[float, str]:
    glyph = _normalized_glyph(mask, bbox)
    vicinity = glyph.filter(_PIXEL_TOLERANCE)
    best = (math.inf, "")
    for letter, template, expanded in _glyph_templates():
        union = ImageChops.lighter(glyph, template).histogram()[255]
        different = ImageChops.difference(glyph, template).histogram()[255]
        unmatched = (ImageChops.subtract(glyph, expanded).histogram()[255]
                     + ImageChops.subtract(template, vicinity).histogram()[255])
        best = min(best, ((.34 * different + .66 * unmatched) / union, letter))
    return best


@lru_cache(maxsize=32)
def _printed_meas_heading(size: tuple[int, int], pixels: bytes) -> bool:
    """Recognize the literal four-glyph heading for the supported raster font family."""
    width, height = size
    if height < 9 or not 2.5 <= width / height <= 4.6:
        return False
    mask = Image.frombytes("L", size, pixels)
    tolerance = round(.06 * width)
    cuts = [range(round(fraction * width) - tolerance, round(fraction * width) + tolerance + 1)
            for fraction in (.30, .52, .77)]
    paths = {0: (0.0, "")}
    for ends in (*cuts, (width,)):
        next_paths = {}
        for end in ends:
            # Penalize cuts through foreground, while allowing lightly kerned glyphs.
            seam_cost = 0 if end == width else (
                .14 * mask.crop((end - 1, 0, end + 1, height)).histogram()[255] / (2 * height)
            )
            best = (math.inf, "")
            for start, (cost, text) in paths.items():
                segment = mask.crop((start, 0, end, height))
                if bbox := segment.getbbox():
                    distance, letter = _glyph_distance(segment, bbox)
                    best = min(best, (cost + seam_cost + distance, text + letter))
            next_paths[end] = best
        paths = next_paths
    distance, text = paths[width]
    return text == _MEAS and distance < .75


def _bands(image: Image.Image) -> dict:
    pix = image.load()
    step = max(3, image.width // 175)
    samples = range(step, int(image.width * 0.80), step)
    colors = [Counter(pix[x, y] for x in samples).most_common(1)[0][0]
              for y in range(image.height)]
    return {color: _ranges(y for y, observed in enumerate(colors) if observed == color)
            for color in (_CYAN, _GREY, _YELLOW, _WHITE)}


def _columns(mask: Image.Image, heading: list[int]) -> tuple[str, dict, dict]:
    width = mask.width
    top, bottom = heading
    y_pad = max(2, (bottom - top) // 12)
    trim = max(3, width // 250)
    ink_x = (x for x in range(trim, width - trim)
             if mask.crop((x, top + y_pad, x + 1, bottom - y_pad)).getbbox())
    headings = _ranges(ink_x, gap=max(5, width // 160))
    count = len(headings)
    if count not in (6, 7, 8):
        raise ValueError("unrecognized table column count")
    n_start = 2 if count == 8 else 1
    numeric = _NUMERIC_COLUMNS[:count - n_start]
    nominal_width, meas_width, dev_width = (b - a for a, b in headings[n_start:n_start + 3])
    if nominal_width < 1.25 * meas_width or meas_width < 1.08 * dev_width:
        raise ValueError("unrecognized NOMINAL, MEAS, and DEV heading order")
    meas_left, meas_right = headings[n_start + 1]
    meas_mask = mask.crop((meas_left, top, meas_right, bottom))
    meas_mask = meas_mask.crop(meas_mask.getbbox())
    if not _printed_meas_heading(meas_mask.size, meas_mask.tobytes()):
        raise ValueError("the visible column heading did not match the supported printed MEAS glyphs")
    positions = [right for _, right in headings[n_start:]]
    pitch = (positions[-1] - positions[0]) / (len(positions) - 1)
    if not width * .08 <= pitch <= width * .18 or any(
        not pitch * .75 <= b - a <= pitch * 1.25 for a, b in zip(positions, positions[1:])
    ):
        raise ValueError("unrecognized table column spacing")
    kind = "axis"
    first_roles = ("AX",)
    if count == 8:
        kind, first_roles = "polar", ("Feature", "AX")
    elif count == 7 or headings[0][1] - headings[0][0] > (headings[1][1] - headings[1][0]) * .46:
        kind, first_roles = "feature", ("Feature",)
    left = round(positions[0] - pitch) + trim
    right_edges = [edge + max(5, width // 180) for edge in positions]
    if left <= headings[n_start - 1][1] or right_edges[-1] > width:
        raise ValueError("table content extends outside its layout")
    first_end = headings[1][0] - trim if kind == "polar" else left
    columns = {first_roles[0]: (trim, first_end)}
    if kind == "polar":
        columns["AX"] = (first_end, left)
    columns.update(zip(numeric, zip([left, *right_edges[:-1]], right_edges, strict=True), strict=True))
    header_boxes = {label: [a, top, b, bottom]
                    for label, (a, b) in zip(columns, headings, strict=True)}
    return kind, columns, header_boxes


def _body_lines(mask: Image.Image, body: list[int], columns: dict, kind: str) -> list[TableBox]:
    top, bottom = body
    left, right = columns["NOMINAL"][0], columns["DEV"][1]
    ink_y = (y for y in range(top, bottom) if mask.crop((left, y, right, y + 1)).getbbox())
    lines = _ranges(ink_y, gap=max(2, mask.width // 500))
    if len(lines) != (3 if kind == "polar" else 1):
        raise ValueError("unrecognized component rows inside measurement band")
    pad = max(3, mask.width // 300)
    return [(left, max(top, a - pad), right, min(bottom, b + pad)) for a, b in lines]


def _check_row_coverage(
    raster: Image.Image, mask: Image.Image, occupied: list[tuple[int, int]],
    start: int, end: int, columns: dict,
) -> None:
    gaps = zip([start, *(bottom for _, bottom in occupied)], [*(top for top, _ in occupied), end],
               strict=True)
    right = next(reversed(columns.values()))[1]
    numeric_left, numeric_right = columns["NOMINAL"][0], columns["DEV"][1]
    for top, bottom in gaps:
        if top >= bottom:
            continue
        # Colored text can escape the dark-ink mask. A uniform numeric
        # scanline still permits horizontal rules and background changes.
        if mask.crop((0, top, right, bottom)).getbbox() or any(
            raster.crop((numeric_left, y, numeric_right, y + 1)).getcolors(1) is None
            for y in range(top, bottom)
        ):
            raise ValueError("visible row ink extends outside the detected measurement bands")


def _check_numeric_crops(mask: Image.Image, boxes: dict[str, TableBox], present: frozenset[str]) -> None:
    guard = max(3, mask.width // 300)
    for label in present.intersection(_NUMERIC_COLUMNS):
        box = boxes[label]
        cell = mask.crop(box)
        left, top, right, bottom = cell.getbbox()
        # A nearby boundary or an isolated dash fragment is evidence of a possible cut.
        if (left < guard or cell.width - right < guard or top < 2 or cell.height - bottom < 2
            or bottom - top < max(5, cell.height // 3)):
            raise ValueError(f"{label} ink is too close to a cell cut or incomplete")


def _visible_ink(expected: Image.Image, observed: Image.Image) -> bool:
    missing = ImageChops.subtract(expected, observed.filter(_PIXEL_TOLERANCE))
    extra = ImageChops.subtract(observed, expected.filter(_PIXEL_TOLERANCE))
    # Adjacent raster placements can contribute a sampled edge pixel. All
    # original ink must still appear within the one-pixel registration tolerance.
    inside = extra.crop((1, 1, extra.width - 1, extra.height - 1))
    return missing.getbbox() is None and inside.histogram()[255] <= 1


def _painted_image(page: Image.Image, raster: _Raster, scale: float) -> Image.Image:
    x0, y0, x1, y1 = raster.bbox
    width, height = raster.image.size
    return page.transform(
        raster.image.size, Image.Transform.AFFINE,
        ((x1 - x0) * scale / width, 0, x0 * scale, 0, (y1 - y0) * scale / height, y0 * scale),
        resample=Image.Resampling.NEAREST,
    )


def _save(root: Path, key: str, image: Image.Image, drawings: dict[str, Path]) -> None:
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")
    drawings[key] = path


def _anchor(raster: _Raster, box: TableBox, image: Image.Image) -> dict:
    return {
        "page": raster.page, "block": raster.index, "bbox_px": list(box),
        "crop_sha256": _pixel_digest(image),
    }


def _annotation(raster: _Raster, reason: str, crop: str, anchor: dict) -> ReportAnnotation:
    text = _json({"anchor": anchor, "crop": crop, "bbox_page_pt": raster.bbox})
    return ReportAnnotation(raster.page, (raster.index,), text, "", reason)


def _scan_block(
    raster: _Raster, report_sha: str, root: Path, drawings: dict[str, Path],
    preceding: ReportAnnotation | None, sequence: int, rendered: Image.Image,
) -> tuple[list[_Slot], ReportAnnotation, str]:
    image = raster.image
    folder = f"{report_sha}/p{raster.page:03d}/b{raster.index:03d}"
    native = f"{folder}/native.png"
    _save(root, native, image, drawings)
    anchor = _anchor(raster, (0, 0, *image.size), image)
    bands = _bands(image)
    threshold = max(6, image.width // 100)
    headings = [band for band in bands[_GREY] if band[1] - band[0] >= threshold]
    body = [band for band in bands[_CYAN] if band[1] - band[0] >= threshold]
    yellow = bands[_YELLOW]
    slots: list[_Slot] = []
    try:
        mask = _ink(image)
        visible = _ink(rendered)
        if not headings and not body:
            white_height = sum(b - a for a, b in bands[_WHITE])
            if yellow and yellow[0][0] < threshold:
                if not _visible_ink(mask, visible):
                    raise ValueError("the source feature header is clipped or obscured")
                return [], _annotation(raster, "RASTER_FEATURE_HEADER", native, anchor), ""
            if raster.index == 1 and white_height > image.height * .7 and image.width > 3 * image.height:
                if not _visible_ink(mask, visible):
                    raise ValueError("the source report header is clipped or obscured")
                return [], _annotation(raster, "RASTER_REPORT_HEADER", native, anchor), ""
        if len(headings) != 1 or not body or not yellow or headings[0][1] > body[0][0]:
            raise ValueError("unrecognized measurement table bands")
        kind, columns, headers = _columns(mask, headings[0])
        right = next(reversed(columns.values()))[1]
        _check_row_coverage(image, mask, [tuple(band) for band in body], headings[0][1], mask.height, columns)
        visible_regions = [(0, 0, image.width, headings[0][1]),
                           *((0, top, right, bottom) for top, bottom in body)]
        if any(not _visible_ink(mask.crop(box), visible.crop(box)) for box in visible_regions):
            raise ValueError("source measurement ink is clipped, obscured, or altered on the visible PDF page")
        meas_heading = tuple(headers[_MEAS])
        heading_sha = _pixel_digest(image.crop(meas_heading))
        header_crop = native
        if kind == "polar" and preceding and preceding.reason == "RASTER_FEATURE_HEADER":
            header_crop = json.loads(preceding.text)["crop"]
        measurement_missing = False
        for band_index, band in enumerate(body, start=1):
            lines = _body_lines(mask, band, columns, kind)
            _check_row_coverage(image, mask, [(top, bottom) for _, top, _, bottom in lines], *band, columns)
            for component_index, (_, top, _, bottom) in enumerate(lines, start=1):
                boxes = {label: (x0, top, x1, bottom) for label, (x0, x1) in columns.items()}
                index = len(slots) + 1
                crops = {}
                present = frozenset(label for label, box in boxes.items() if mask.crop(box).getbbox())
                _check_numeric_crops(mask, boxes, present)
                for name, box in boxes.items():
                    key = f"{folder}/r{index:03d}-{name}.png"
                    _save(root, key, image.crop(box), drawings)
                    crops[name] = key
                box = boxes[_MEAS]
                measurement_missing |= _MEAS not in present
                source = _anchor(raster, box, image.crop(box))
                source.update(
                    row_id=f"p{raster.page:03d}-b{raster.index:03d}-r{index:03d}",
                    band=band_index, slot=component_index, column=_MEAS,
                    block_sha256=anchor["crop_sha256"], header_bbox_px=list(meas_heading),
                    header_sha256=heading_sha,
                )
                slots.append(_Slot(
                    source, sequence + index, raster.page_box(box), raster.bbox, native, header_crop,
                    kind, headers, boxes, crops, present,
                ))
        issue = "missing printed MEAS cell" if measurement_missing else ""
        return slots, _annotation(raster, "RASTER_DATA_BLOCK", native, anchor), issue
    except ValueError as exc:
        return slots, _annotation(raster, "RASTER_BLOCK_UNSUPPORTED", native, anchor), str(exc)


def _image_matrix_ok(image_info: dict, native) -> bool:
    ax, by = image_info["x0"], image_info["y0"]
    bx, ay = image_info["x1"], image_info["y1"]
    bounds = native.get_bounds()
    matrix = native.get_matrix()
    return (
        native.get_px_size() == tuple(image_info["srcsize"])
        and all(abs(k - e) < .08 for k, e in zip(bounds, (ax, by, bx, ay), strict=True))
        and matrix.a > 0 and matrix.d > 0 and abs(matrix.b) < .01 and abs(matrix.c) < .01
    )


def _render_for_visibility(native_page, images: list[dict]) -> tuple[Image.Image, float]:
    densities = [pixels / points
                 for image in images
                 for pixels, points in zip(image["srcsize"], (image["width"], image["height"]), strict=True)
                 if pixels > 0 and points > 0]
    # Render above the native sampling density so thin punctuation remains visible.
    scale = max(2, 1.5 * max(densities, default=0))
    width, height = native_page.get_size()
    if math.ceil(width * scale) * math.ceil(height * scale) > 40_000_000:
        raise ValueError("the raster placement exceeds the supported visibility resolution")
    bitmap = native_page.render(scale=scale, draw_annots=True)
    try:
        return bitmap.to_pil().convert("RGB"), scale
    finally:
        bitmap.close()


def _scan(data: bytes, digest: str, root: Path) -> tuple[list[_Slot], list[ReportAnnotation], dict, list[str]]:
    slots: list[_Slot] = []
    annotations: list[ReportAnnotation] = []
    drawings: dict[str, Path] = {}
    issues: list[str] = []
    with pdfplumber.open(BytesIO(data)) as pdf, pdfium.PdfDocument(data) as native_pdf:
        for page in pdf.pages:
            number = page.page_number
            page_images = sorted(page.images, key=lambda item: (item["top"], item["x0"]))
            sequence = 0
            page_native = native_pdf[number - 1]
            try:
                native_images = list(page_native.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                if (page.rotation or tuple(page.bbox) != tuple(page.cropbox)
                    or not page_images or len(page_images) != len(native_images)):
                    issues.append(f"RASTER_PAGE_UNSUPPORTED: page {number} is missing unambiguous native raster placements.")
                    annotations.append(ReportAnnotation(number, (), "", "", "RASTER_PAGE_UNSUPPORTED"))
                    continue
                try:
                    rendered, scale = _render_for_visibility(page_native, page_images)
                except (ValueError, OSError, RuntimeError):
                    issues.append(f"RASTER_PAGE_UNSUPPORTED: page {number} could not be rendered to verify source visibility.")
                    annotations.append(ReportAnnotation(number, (), "", "", "RASTER_PAGE_UNSUPPORTED"))
                    continue
                preceding = None
                for index, image_info in enumerate(page_images, start=1):
                    label = f"page {number} block {index}"
                    bbox = tuple(round(image_info[key], 6) for key in ("x0", "top", "x1", "bottom"))
                    matched = [image for image in native_images if _image_matrix_ok(image_info, image)]
                    try:
                        width, height = page.width, page.height
                        if (len(matched) != 1 or bbox[0] < 0 or bbox[1] < 0
                            or bbox[2] > width or bbox[3] > height):
                            raise ValueError("ambiguous, transformed, or clipped image placement")
                        native_images.remove(matched[0])
                        raster = _Raster(number, index, bbox, _decode(image_info))
                        found, block, problem = _scan_block(
                            raster, digest, root, drawings, preceding, sequence, _painted_image(rendered, raster, scale),
                        )
                        if preceding and preceding.reason == "RASTER_FEATURE_HEADER" and not (
                            found and found[0].header_crop == json.loads(preceding.text)["crop"]
                        ):
                            issues.append(f"RASTER_BLOCK_UNSUPPORTED: {label} does not complete the preceding control header.")
                        preceding = block
                        sequence += len(found)
                        slots.extend(found)
                        annotations.append(block)
                        if problem:
                            issues.append(f"RASTER_BLOCK_UNSUPPORTED: {label} {problem}.")
                    except (ValueError, OSError, IndexError, KeyError, TypeError) as exc:
                        reason = "could not save raster evidence" if isinstance(exc, OSError) else str(exc)
                        issues.append(f"RASTER_BLOCK_UNSUPPORTED: {label} {reason}.")
                        annotations.append(ReportAnnotation(
                            number, (index,), _json({"bbox_page_pt": bbox}), "", "RASTER_BLOCK_UNSUPPORTED",
                        ))
                if preceding and preceding.reason == "RASTER_FEATURE_HEADER":
                    issues.append(f"RASTER_BLOCK_UNSUPPORTED: page {number} ends with an incomplete control header.")
                if sequence == 0:
                    issues.append(f"RASTER_PAGE_UNSUPPORTED: page {number} has no detected measurement rows.")
            finally:
                page_native.close()
    return slots, annotations, drawings, issues


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def _reviewed(
    path: Path, digest: str, slots: list[_Slot], annotations: list[ReportAnnotation]
) -> tuple[dict, dict, str, str]:
    data = path.read_bytes()
    review = json.loads(data, object_pairs_hook=_unique_object)
    if not isinstance(review, dict) or review.keys() != {
        "profile_version", "report_sha256", "review_reference", "identities", "identity_evidence", "rows",
    }:
        raise ValueError("expected the versioned transcription object")
    if type(review["profile_version"]) is not int or review["profile_version"] != PROFILE_VERSION:
        raise ValueError("transcription profile version differs")
    if review["report_sha256"] != digest:
        raise ValueError("transcription fingerprint differs from the exact PDF input")
    reference = review["review_reference"]
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError("a nonempty transcription review reference is required")
    identities = review["identities"]
    if (not isinstance(identities, dict) or not identities.keys() <= _IDENTITY_KEYS
        or any(not isinstance(value, str) or not value.strip() for value in identities.values())):
        raise ValueError("unrecognized or empty source identity fields")
    headers = [_json(json.loads(a.text)["anchor"]) for a in annotations
               if a.reason == "RASTER_REPORT_HEADER"]
    identity = review["identity_evidence"]
    if _json(identity) not in headers and not (identity is None and not identities):
        raise ValueError("transcribed identity does not match a source header crop")
    expected = {s.anchor["row_id"]: s for s in slots}
    rows = review["rows"]
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("transcription must cover every detected component row exactly once")
    found = {}
    features_by_block: dict[tuple, str] = {}
    instances_by_band: dict[tuple, str] = {}
    units_by_block: dict[tuple, str] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("row_id"), str):
            raise ValueError("malformed transcription row")
        row_id = row["row_id"]
        slot = expected.get(row_id)
        if slot is None or row_id in found:
            raise ValueError("transcription contains an unknown or duplicate row ID")
        anchor = slot.anchor
        if (_json({key: row.get(key) for key in anchor}) != _json(anchor)
            or not row.keys() <= anchor.keys() | _REVIEW_KEYS):
            raise ValueError(f"{row_id}: transcription column, coordinates, or crop fingerprint differs")
        _validate_reviewed_row(row, slot)
        block = anchor["page"], anchor["block"]
        band = *block, anchor["band"]
        if features_by_block.setdefault(block, row["feature"]) != row["feature"]:
            raise ValueError(f"{row_id}: the program feature differs within its source block")
        if instances_by_band.setdefault(band, row["feature_instance"]) != row["feature_instance"]:
            raise ValueError(f"{row_id}: the feature instance differs within its source band")
        if (unit := row.get("block_unit")) and units_by_block.setdefault(block, unit) != unit:
            raise ValueError(f"{row_id}: the printed unit differs within its source block")
        found[row_id] = row
    for row_id, row in found.items():
        block_unit = units_by_block.get((row["page"], row["block"]), "")
        component = row["component"]
        if (block_unit == "DEG" and (component in _LINEAR or expected[row_id].kind == "polar")
            or block_unit == "MM" and component in _ANGULAR - {"PA"}
            or component != "PA" and block_unit and row["unit"] and block_unit != row["unit"]):
            raise ValueError(f"{row_id}: the component unit conflicts with the printed block unit")
        row["block_unit"] = block_unit
    return found, identities, reference, sha256(data).hexdigest()


def _validate_reviewed_row(row: dict, slot: _Slot) -> None:
    strings = ("feature", "feature_instance", "component", "unit", "token", "source_kind")
    if (any(not isinstance(row.get(key), str) for key in strings)
        or not row["feature"].strip() or not row["component"].strip()
        or row["source_kind"] != "machine_raster"
        or row["unit"] not in ("", "MM", "DEG")
        or row.get("block_unit", "") not in ("", "MM", "DEG")
        or not _NUMERIC.fullmatch(row["token"])):
        raise ValueError(f"{slot.anchor['row_id']}: unsupported transcribed fields or MEAS token")
    if slot.kind == "polar" and row["component"] != ("PR", "PA", "TP")[slot.anchor["slot"] - 1]:
        raise ValueError(f"{slot.anchor['row_id']}: transcribed component conflicts with the polar layout")
    if "Feature" in slot.column_boxes and not row["feature_instance"].strip():
        raise ValueError(f"{slot.anchor['row_id']}: a printed feature instance is required")
    if "Feature" not in slot.column_boxes and row["feature_instance"]:
        raise ValueError(f"{slot.anchor['row_id']}: the source has no feature instance column")
    component, unit = row["component"], row["unit"]
    if (unit == "DEG" and component in _LINEAR) or (unit == "MM" and component in _ANGULAR):
        raise ValueError(f"{slot.anchor['row_id']}: the component and unit are inconsistent")
    secondary = row.get("other_columns", {})
    if (not isinstance(secondary, dict)
        or not secondary.keys() <= (slot.present_columns & set(_NUMERIC_COLUMNS)) - {_MEAS}
        or any(not isinstance(value, str) or not _NUMERIC.fullmatch(value) for value in secondary.values())):
        raise ValueError(f"{slot.anchor['row_id']}: invalid secondary source columns")


def _vision(paths: dict[str, Path]) -> dict[str, tuple[dict, ...]]:
    executable = shutil.which("swift") if sys.platform == "darwin" else None
    if not executable or not paths:
        return {}
    helper = Path(__file__).with_name("meas_vision.swift")
    try:
        result = subprocess.run(
            [executable, str(helper)], input="".join(_json(str(path)) + "\n" for path in paths.values()),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=max(60, len(paths) // 2),
        )
        lines = result.stdout.splitlines()
        if result.returncode or len(lines) != len(paths):
            return {}
        return {key: tuple(decoded["tokens"])
                for key, line in zip(paths, lines, strict=True)
                if (decoded := json.loads(line)).get("tokens") is not None}
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return {}


def _ocr_value(tokens: tuple[dict, ...]) -> str:
    if len(tokens) != 1:
        return ""
    raw = tokens[0].get("raw")
    return raw if isinstance(raw, str) and _NUMERIC.fullmatch(raw) else ""


def _ocr_label(tokens: tuple[dict, ...]) -> str:
    if len(tokens) != 1 or not isinstance(tokens[0].get("raw"), str):
        return ""
    return tokens[0]["raw"]


def _materialize(
    slot: _Slot, reviewed: dict | None, ocr: dict[str, tuple[dict, ...]], review_reference: str,
    review_sha: str,
) -> Measurement:
    anchor = slot.anchor
    data: dict[str, Any] = {
        "anchor": anchor, "profile_version": PROFILE_VERSION, "source_kind": "machine_raster",
        "block_bbox_page_pt": slot.block_bbox, "block_crop": slot.block_crop,
        "feature_header_crop": slot.header_crop, "meas_bbox_page_pt": slot.page_bbox,
        "column_headers_bbox_px": slot.headers, "column_bbox_px": slot.column_boxes,
        "column_crops": slot.column_crops,
    }
    if reviewed is not None:
        component = reviewed["component"]
        unit = reviewed["unit"]
        columns = {**reviewed.get("other_columns", {}), _MEAS: reviewed["token"]}
        feature = reviewed["feature"]
        instance = reviewed["feature_instance"]
        data.update(
            feature=feature, feature_instance=instance, component=component,
            component_unit=unit, block_unit=reviewed["block_unit"],
            source_transcription={"sha256": review_sha, "review_reference": review_reference},
        )
        flags = ("VISUAL_SOURCE_TRANSCRIPTION",)
    else:
        options = {label: ocr.get(key, ()) for label, key in slot.column_crops.items()}
        columns = {label: value for label, tokens in options.items()
                   if label in _NUMERIC_COLUMNS and (value := _ocr_value(tokens))}
        component = _ocr_label(options.get("AX", ()))
        instance = _ocr_label(options.get("Feature", ()))
        feature = ""
        unit = ""
        data.update(feature_instance=instance, component=component, column_ocr=options)
        flags = ("OCR_REVIEW_REQUIRED",)
        if slot.column_crops[_MEAS] not in ocr:
            flags += ("OCR_BACKEND_UNAVAILABLE",)
    data["columns"] = columns
    return Measurement(
        dim_no="", line_no="", element_no="", characteristic=component, nominal=columns.get("NOMINAL", ""),
        upper=columns.get("+TOL", ""), lower=columns.get("-TOL", ""), actual=columns.get(_MEAS, ""),
        error=columns.get("DEV", ""), page=anchor["page"], visual_lines=(slot.sequence, slot.sequence),
        raw_text=_json(data), element_name=" / ".join(filter(None, (feature, instance, component))),
        deviation=columns.get("DEV", ""), axis=component, actual_column=_MEAS,
        source_verified=reviewed is not None, source_bbox=slot.page_bbox, source_crop=slot.column_crops[_MEAS],
        component=component, source_unit=unit, extraction_flags=flags,
    )


@lru_cache(maxsize=1)
def _default_evidence_root() -> Path:
    return Path(mkdtemp(prefix="am-cmm-raster-evidence-"))


def parse_meas_pdf(
    path: Path, *, transcription: Path | None = None, evidence_dir: Path | None = None,
) -> ParsedReport:
    """Inventory raster MEAS rows, with optional source-reviewed digit evidence."""
    try:
        data = path.read_bytes()
    except OSError:
        return ParsedReport(path.name, "", issues=("RASTER_PDF_UNREADABLE: Could not read the PDF.",))
    digest = sha256(data).hexdigest()
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        return ParsedReport(path.name, digest, issues=("RASTER_PDF_UNREADABLE: Invalid or incomplete PDF.",))
    try:
        root = evidence_dir if evidence_dir is not None else _default_evidence_root()
        slots, annotations, drawings, issues = _scan(data, digest, root)
    except Exception:
        return ParsedReport(path.name, digest, issues=("RASTER_PDF_UNREADABLE: Could not inventory native raster evidence.",))
    if not slots:
        issues.append("RASTER_MEAS_TABLE_ABSENT: No supported measurement rows were detected.")
    rows: dict[str, dict] = {}
    identities: dict[str, str] = {}
    reference = review_sha = ""
    if transcription is not None:
        try:
            if issues:
                raise ValueError("source contains unknown, unreadable, or incomplete raster blocks")
            rows, identities, reference, review_sha = _reviewed(transcription, digest, slots, annotations)
        except OSError:
            issues.append("RASTER_TRANSCRIPTION_INVALID: Could not read the transcription file.")
        except (UnicodeError, ValueError, TypeError) as exc:
            issues.append(f"RASTER_TRANSCRIPTION_INVALID: {exc}.")
    ocr = _vision(drawings) if slots and transcription is None else {}
    if ocr:
        for index, annotation in enumerate(annotations):
            data = json.loads(annotation.text) if annotation.text else {}
            if tokens := ocr.get(data.get("crop", "")):
                data["ocr"] = tokens
                annotations[index] = ReportAnnotation(
                    annotation.page, annotation.visual_lines, _json(data), annotation.balloon_label, annotation.reason,
                )
    records = tuple(_materialize(
        slot, rows.get(slot.anchor["row_id"]), ocr, reference, review_sha,
    ) for slot in slots)
    warnings = ()
    if records and not rows:
        warnings = ("OCR_REVIEW_REQUIRED: Raster values and labels need source review.",)
        if not ocr:
            warnings += ("OCR_BACKEND_UNAVAILABLE: Native MEAS crops are available for review.",)
    units = "mm" if any("MM" in (row["block_unit"], row["unit"]) for row in rows.values()) else ""
    return ParsedReport(path.name, digest, identities, units, records, tuple(issues), warnings, tuple(annotations))
