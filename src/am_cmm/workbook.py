"""Discover Form 3 destinations and make a restricted OOXML workbook copy."""

from collections import Counter, defaultdict
from copy import copy
from dataclasses import dataclass, replace
from decimal import Context, Decimal, InvalidOperation, ROUND_DOWN
from hashlib import sha256
from io import BytesIO
import json
import os
import math
from pathlib import Path
import posixpath
import re
import struct
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import TYPE_CHECKING
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

if TYPE_CHECKING:
    from .packet_writer import PacketWriteProof


_MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_DOC_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PKG_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
_CONTENT = 'http://schemas.openxmlformats.org/package/2006/content-types'
_XML = 'http://www.w3.org/XML/1998/namespace'
_XMLNS = 'http://www.w3.org/2000/xmlns/'
_WORKBOOK = 'xl/workbook.xml'
_RELATIONSHIPS = 'xl/_rels/workbook.xml.rels'
_CONTENT_TYPES = '[Content_Types].xml'
_WORKBOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'
_WORKSHEET_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'
_ADDRESS = re.compile(r'([A-Z]{1,3})([1-9][0-9]{0,6})')
_SIMPLE_REFERENCE = re.compile(r"(?:(?:'((?:[^']|'')+)'|([^'!\[\]]+))!)?(\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})")
_CHAR_NO = re.compile(r'[0-9]+[A-Z]?')
_EXCEL_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
_EXCEL_ESCAPE = re.compile(r'_x([0-9a-fA-F]{4})_')
_INVALID_TEXT = re.compile(r'[\x00-\x08\x0b-\x0d\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_NUMBERED_FIELD = re.compile(r'(?:[1-9]|1[0-9])[a-z]')
_HEADINGS = {
    '5charno': 'char', '5charnumber': 'char',
    '7characteristicdesignator': 'type', '8requirement': 'requirement',
    '9results': 'results', '10designedqualifiedtooling': 'tooling',
}
_ROLES = tuple(dict.fromkeys(_HEADINGS.values()))
_OPTIONAL_HEADINGS = {
    '11nonconformancenumber': 'nonconformance', '11nonconformanceno': 'nonconformance',
    '12additionalcomments': 'comments', '12comments': 'comments',
}
_HIGHLIGHT = 'FFFFF2CC'
_METADATA_LABELS = {
    'drawingno': 'drawing', 'drawingnumber': 'drawing',
    'partno': 'part', 'partnumber': 'part',
    'drawingrevision': 'revision', 'drawingrevisionlevel': 'revision', 'drawingrev': 'revision',
    'revision': 'revision', 'revisionlevel': 'revision', 'issueno': 'revision', 'issuenumber': 'revision',
    'serialno': 'serial', 'serialnumber': 'serial',
    'unit': 'units', 'units': 'units', 'measurementunits': 'units',
}
_FORM3_HEADER_LABELS = {'2partname', '4fairidentifier'}
_FORM3_SECTIONS = {'characteristicaccountability', 'inspectiontestresults'}
_LINKED_HEADERS = {
    'firstarticleinspectionreportreleasesheet': (
        'purchaseorderbatchno',
        ((('departmentmodule', ''), ('drawingno', 'drawing'), ('drawingrevision', 'revision')),),
    ),
    'as9102firstarticleinspectionform1partnumberaccountability': (
        '9manufacturingprocessref',
        (
            (('1partnumber', 'part'), ('2partname', ''), ('3serialnumber', 'serial'), ('4fairidentifier', '')),
            (('5partrevisionlevel', ''), ('6drawingnumber', 'drawing'), ('7drawingrevisionlevel', 'revision'),
             ('8additionalchanges', '')),
        ),
    ),
}
_REVIEW_TITLE = 'DRAFT — A&M review required'
_TEST_REVIEW_TITLE = 'TEST ONLY — Quality confirmation pending — not for production or sign-off'
_REVIEW_HEADERS = (
    'Status', 'Char No.', 'Destination', 'Value written', 'Reason', 'Report', 'PDF page',
    'CMM line', 'Visual lines', 'Source column', 'Source value', 'Element No.',
    'Validation', 'Rule', 'Report SHA256', 'Existing value',
    'Source record', 'CMM Dim No.', 'Element name',
    'Source Actual', 'Source Deviation', 'Source Error', 'Axis', 'Detail axis', 'Detail nominal', 'Detail Actual',
    'FAIR requirement', 'Candidate targets',
    'Source kind', 'Source annotation', 'Balloon label', 'Tooling destination',
    'Instance mapping', 'Mapping parent', 'Mapping reference', 'Group verdict', 'Group targets',
    'Article', 'Source serial', 'Source ID', 'Source role', 'Transform', 'Component value', 'Target disposition',
    'Source disposition', 'Source crop/location', 'Source characteristic', 'Source nominal',
    'Source upper tolerance', 'Source lower tolerance', 'Source raw text', 'Selected targets',
    'Raw char no.', 'Characteristic evidence', 'Requirement evidence', 'Existing tooling',
    'Proposed tooling', 'Tooling written', 'Target validation',
    'Source component', 'Source unit', 'Source verification', 'Source bbox (PDF pt)',
    'Source extraction', 'Source review reference', 'Mapping proposal',
    'Conversion factor', 'Mapping evidence',
)


@dataclass(frozen=True)
class InspectionCell:
    role: str
    cell: str
    value: object = None
    present: bool = False
    issue: str = ''


@dataclass(frozen=True)
class Target:
    char_no: str
    type_label: str
    requirement: str
    results_cell: str
    tooling_cell: str
    existing_result: object
    results_present: bool
    existing_tooling: str
    tooling_present: bool
    issue: str = ''
    requirement_evidence: str = ''
    inspection_cells: tuple[InspectionCell, ...] = ()
    raw_char_no: str = ''
    characteristic_evidence: str = ''
    shared_tooling: bool = False
    shared_results: bool = False
    requirement_format: str = ''


def inspection_fields(target):
    return (InspectionCell('tooling', target.tooling_cell, target.existing_tooling,
                           target.tooling_present, target.issue), *target.inspection_cells)


@dataclass(frozen=True)
class Form3:
    sheet_name: str
    sheet_path: str
    targets: tuple[Target, ...]
    identities: dict[str, str]
    units: str
    issues: tuple[str, ...]
    warnings: tuple[str, ...]
    sha256: str
    test_only: bool = False
    reporting_groups: bool = False


@dataclass(frozen=True)
class DraftPlan:
    sheet_path: str
    sheet_name: str
    writes: dict[str, str]
    review_rows: tuple[dict[str, object], ...]
    metadata: dict[str, str]
    messages: tuple[str, ...]
    highlights: tuple[str, ...] = ()
    packet_proof: "PacketWriteProof | None" = None


def _elements(parent, local=None):
    return [child for child in parent.childNodes if child.nodeType == Node.ELEMENT_NODE
            and child.namespaceURI == parent.namespaceURI and (local is None or child.localName == local)]


def _first(parent, local):
    return next(iter(_elements(parent, local)), None) if parent is not None else None


def _add(parent, local, before=None):
    name = f'{parent.prefix}:{local}' if parent.prefix else local
    node = parent.ownerDocument.createElementNS(parent.namespaceURI, name)
    parent.insertBefore(node, before)
    return node


def _text(node):
    if node is None:
        return ''
    return ''.join(child.data for child in node.childNodes if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def _excel_text(node):
    runs = [element for child in _elements(node)
            if (element := child if child.localName == 't' else _first(child, 't') if child.localName == 'r' else None) is not None]
    decoded = _EXCEL_ESCAPE.sub(lambda match: chr(int(match.group(1), 16)), ''.join(map(_text, runs)))
    return decoded.encode('utf-16', 'surrogatepass').decode('utf-16', 'surrogatepass')


def _normal(value):
    return re.sub(r'[^a-z0-9]', '', value.casefold()) if isinstance(value, str) else ''


def _coordinate(address):
    match = _ADDRESS.fullmatch(address)
    if not match:
        raise ValueError(f'Unsupported XLSX cell address {address!r}')
    col = 0
    for letter in match[1]:
        col = col * 26 + ord(letter) - ord('A') + 1
    row = int(match[2])
    if row > 1_048_576 or col > 16_384:
        raise ValueError(f'Unsupported XLSX cell address {address!r}')
    return row, col


def _address(coordinate):
    row, col = coordinate
    letters = ''
    while col:
        col, remainder = divmod(col - 1, 26)
        letters = chr(ord('A') + remainder) + letters
    return f'{letters}{row}'


@dataclass(frozen=True)
class _Range:
    corner: tuple[int, int]
    end: tuple[int, int]

    def covers(self, point):
        return all(start <= value <= end for start, value, end in zip(self.corner, point, self.end))

    def shares_column(self, other):
        return max(self.corner[1], other.corner[1]) <= min(self.end[1], other.end[1])


def _range(value):
    first, separator, last = value.partition(':')
    bounds = _Range(_coordinate(first), _coordinate(last) if separator else _coordinate(first))
    if not bounds.covers(bounds.corner):
        raise ValueError(f'Invalid XLSX cell range {value!r}')
    return bounds


def _document(archive, path, namespace, tag):
    try:
        doc = minidom.parseString(archive.read(path))
    except (ExpatError, KeyError) as exc:
        raise ValueError(f'Missing or invalid XLSX package part {path}') from exc
    root = doc.documentElement
    if doc.doctype or root.namespaceURI != namespace or root.localName != tag:
        raise ValueError(f'Unsupported XLSX XML in {path}')
    return root


def _first_required(parent, local):
    element = _first(parent, local)
    if element is None:
        raise ValueError(f'Missing {local} in XLSX package')
    return element


class _Sheet:
    def __init__(self, path, name, root, strings):
        self.path, self.name, self.root, self.strings = path, name, root, strings
        self.data = _first_required(root, 'sheetData')
        self.rows = {}
        self.cells = {}
        self.merges = [_range(node.getAttribute('ref')) for node in _elements(_first(root, 'mergeCells') or root, 'mergeCell')]
        self.formula_ranges = []
        self.conditional_formats = []
        for rule_set in root.getElementsByTagNameNS('*', 'conditionalFormatting'):
            refs = rule_set.getAttribute('sqref') or ' '.join(
                _text(node) for node in rule_set.getElementsByTagNameNS('*', 'sqref')
            )
            areas = []
            try:
                if not refs:
                    raise ValueError('Unverified conditional range')
                for ref in refs.upper().replace('$', '').split():
                    if re.fullmatch(r'[A-Z]+:[A-Z]+', ref):
                        left, right = ref.split(':')
                        ref = f'{left}1:{right}1048576'
                    elif re.fullmatch(r'[0-9]+:[0-9]+', ref):
                        first, last = ref.split(':')
                        ref = f'A{first}:XFD{last}'
                    areas.append(_range(ref))
            except ValueError:
                areas = None  # Unknown scope cannot establish a literal display.
            self.conditional_formats.append((areas, rule_set))
        for row in _elements(self.data, 'row'):
            index = int(row.getAttribute('r'))
            if index in self.rows or not 1 <= index <= 1_048_576:
                raise ValueError(f'Invalid or repeated row in {name}')
            self.rows[index] = row
            for cell in _elements(row, 'c'):
                point = _coordinate(cell.getAttribute('r'))
                if point[0] != index or point in self.cells:
                    raise ValueError(f'Invalid or repeated cell in {name}: {_address(point)}')
                self.cells[point] = cell
                formula = _first(cell, 'f')
                if formula is not None and formula.hasAttribute('ref'):
                    self.formula_ranges.append(_range(formula.getAttribute('ref')))

    def bounds(self, point):
        matches = [merge for merge in self.merges if merge.covers(point)]
        if len(matches) > 1:
            raise ValueError(f'Overlapping merge ranges at {self.name}!{_address(point)}')
        return matches[0] if matches else _Range(point, point)

    def value(self, point):
        cell = self.cells.get(point)
        if cell is None:
            return None
        formula = _first(cell, 'f')
        if formula is not None:
            return '=' + _text(formula)
        kind = cell.getAttribute('t')
        if kind == 'inlineStr':
            inline = _first(cell, 'is')
            return _excel_text(inline) if inline is not None else None
        value = _first(cell, 'v')
        raw = _text(value)
        if kind == 'str' and value is not None:
            return raw
        if raw == '':
            return None
        if kind == 's':
            if not raw.isascii() or not raw.isdecimal() or int(raw) >= len(self.strings):
                raise ValueError(f'Invalid shared string at {self.name}!{_address(point)}')
            return self.strings[int(raw)]
        if kind == 'b':
            return raw == '1' if raw in {'0', '1'} else raw
        if kind in {'', 'n'}:
            try:
                return int(raw) if re.fullmatch(r'-?[0-9]+', raw) else Decimal(raw)
            except (InvalidOperation, ValueError):
                pass
        return raw


def _related_path(parent, relationship):
    if relationship.getAttribute('TargetMode').casefold() == 'external':
        raise ValueError('Unsupported external XLSX document part')
    target = relationship.getAttribute('Target')
    path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(parent), target))
    if not target or '\\' in target or ':' in target or path.startswith('../'):
        raise ValueError(f'Unsupported XLSX relationship target {target!r}')
    return path


def _format_definition(node):
    """Namespace-aware font meaning, independent of XML prefixes/table order."""
    attributes = sorted((a.namespaceURI or '', a.localName, a.value)
                        for a in node.attributes.values() if a.namespaceURI != 'http://www.w3.org/2000/xmlns/')
    children = sorted(_format_definition(child) for child in _elements(node))
    text = ''.join(child.data for child in node.childNodes
                   if child.nodeType in {Node.TEXT_NODE, Node.CDATA_SECTION_NODE}
                   and (child.data.strip() or node.localName == 't'))
    return node.namespaceURI or '', node.localName, attributes, children, text


class _Package:
    def __init__(self, archive):
        files = archive.infolist()
        self.names = {entry.filename.casefold() for entry in files}
        if len(files) != len(self.names) or any(entry.flag_bits & 1 for entry in files):
            raise ValueError('Unsupported XLSX package with duplicate or encrypted members')
        if any('_xmlsignatures/' in name or name.endswith('/vbaproject.bin') for name in self.names):
            raise ValueError('Digitally signed and macro-enabled XLSX packages are unsupported')
        self.content_types = _document(archive, _CONTENT_TYPES, _CONTENT, 'Types')
        overrides = _elements(self.content_types, 'Override')
        self.types = {element.getAttribute('PartName'): element.getAttribute('ContentType') for element in overrides}
        if len(self.types) != len(overrides) or self.types.get(f'/{_WORKBOOK}') != _WORKBOOK_TYPE:
            raise ValueError('Unsupported XLSX workbook content type')
        if any('macroenabled' in value.casefold() or 'digital-signature' in value.casefold() for value in self.types.values()):
            raise ValueError('Digitally signed and macro-enabled XLSX packages are unsupported')
        package_rels = _document(archive, '_rels/.rels', _PKG_REL, 'Relationships')
        office_docs = [node for node in _elements(package_rels, 'Relationship')
                       if node.getAttribute('Type') == f'{_DOC_REL}/officeDocument']
        if len(office_docs) != 1 or _related_path('', office_docs[0]) != _WORKBOOK:
            raise ValueError('Unsupported XLSX office document structure')
        self.workbook = _document(archive, _WORKBOOK, _MAIN, 'workbook')
        self.rels = _document(archive, _RELATIONSHIPS, _PKG_REL, 'Relationships')
        relationships = _elements(self.rels, 'Relationship')
        self.rel_ids = {node.getAttribute('Id'): node for node in relationships}
        if len(self.rel_ids) != len(relationships) or '' in self.rel_ids:
            raise ValueError('Invalid XLSX workbook relationships')
        strings = []
        self.number_formats = [0]
        self.style_fonts = ['']
        self.style_font_definitions = ['']
        self.rich_strings = set()
        self.rich_string_definitions = {}
        self.dxf_display_changes = []
        self.styles_root = self.styles_path = None
        for rel in relationships:
            kind = rel.getAttribute('Type')
            if kind == f'{_DOC_REL}/sharedStrings':
                node = _document(archive, _related_path(_WORKBOOK, rel), _MAIN, 'sst')
                entries = _elements(node, 'si')
                strings = [_excel_text(entry) for entry in entries]
                self.rich_strings = {index for index, entry in enumerate(entries) if _first(entry, 'r') is not None}
                self.rich_string_definitions = {
                    index: [_format_definition(child) for child in _elements(entries[index])]
                    for index in self.rich_strings
                }
            elif kind == f'{_DOC_REL}/styles':
                if self.styles_root is not None:
                    raise ValueError('Multiple XLSX style parts are unsupported')
                self.styles_path = _related_path(_WORKBOOK, rel)
                node = _document(archive, self.styles_path, _MAIN, 'styleSheet')
                self.styles_root = node
                dxfs = _first(node, 'dxfs')
                if dxfs is not None:
                    self.dxf_display_changes = [
                        _first(dxf, 'numFmt') is not None
                        or _first(_first(dxf, 'font'), 'name') is not None
                        for dxf in _elements(dxfs, 'dxf')
                    ]
                xfs = _first(node, 'cellXfs')
                if xfs is not None:
                    styles = _elements(xfs, 'xf')
                    base_node = _first(node, 'cellStyleXfs')
                    base_formats = [int(xf.getAttribute('numFmtId') or 0)
                                    for xf in _elements(base_node, 'xf')] if base_node is not None else [0]
                    self.number_formats = []
                    for xf in styles:
                        own = int(xf.getAttribute('numFmtId') or 0)
                        base_index = int(xf.getAttribute('xfId') or 0)
                        base = base_formats[base_index] if 0 <= base_index < len(base_formats) else -1
                        if xf.getAttribute('applyNumberFormat').casefold() in {'0', 'false'}:
                            self.number_formats.append(own if own == base else -1)
                        else:
                            # Do not call a format literal when its inherited
                            # number-format semantics have not been verified.
                            self.number_formats.append(own if base in {0, 49} else -1)
                    fonts_node = _first(node, 'fonts')
                    fonts = _elements(fonts_node, 'font') if fonts_node is not None else []
                    names = [name.getAttribute('val') if (name := _first(font, 'name')) is not None else ''
                             for font in fonts]
                    self.style_fonts = []
                    self.style_font_definitions = []
                    for style in styles:
                        index = int(style.getAttribute('fontId') or 0)
                        applies_font = style.getAttribute('applyFont').casefold() not in {'0', 'false'}
                        self.style_fonts.append(names[index] if applies_font and 0 <= index < len(names) else '')
                        definition = _format_definition(fonts[index]) if self.style_fonts[-1] else None
                        self.style_font_definitions.append(
                            sha256(json.dumps(definition, ensure_ascii=True).encode()).hexdigest() if definition else '')
        self.worksheet_list = _first_required(self.workbook, 'sheets')
        self.sheet_nodes = _elements(self.worksheet_list, 'sheet')
        self.sheets = {}
        names = set()
        paths = set()
        for sheet in self.sheet_nodes:
            rel = self.rel_ids.get(sheet.getAttributeNS(_DOC_REL, 'id'))
            name = sheet.getAttribute('name')
            if rel is None or not name or name.casefold() in names:
                raise ValueError('Invalid or repeated worksheet in XLSX workbook')
            names.add(name.casefold())
            if rel.getAttribute('Type') == f'{_DOC_REL}/chartsheet':
                continue
            path = _related_path(_WORKBOOK, rel)
            if (rel.getAttribute('Type') != f'{_DOC_REL}/worksheet' or path in paths
                    or self.types.get(f'/{path}') != _WORKSHEET_TYPE):
                raise ValueError(f'Missing or unsupported XLSX worksheet {name!r}')
            paths.add(path)
            root = _document(archive, path, _MAIN, 'worksheet')
            self.sheets[name.casefold()] = _Sheet(path, name, root, strings)


def _is_review(sheet):
    return (re.fullmatch(r'cmm review(?: [1-9][0-9]*)?', sheet.name.casefold()) is not None
            and sheet.value((1, 1)) in (_REVIEW_TITLE, _TEST_REVIEW_TITLE) and sheet.value((8, 1)) == _REVIEW_HEADERS[0])


def _metadata_label(value):
    if isinstance(value, str) and not value.startswith('='):
        return _METADATA_LABELS.get(re.sub(r'^\d+', '', _normal(value)))
    return None


def _effective_style(sheet, point):
    """Resolve cell/row/column style; ambiguous inheritance is unverified."""
    cell = sheet.cells.get(point)
    row = sheet.rows.get(point[0])
    for field in (cell, row):
        if field is not None and field.hasAttribute('s'):
            if field is row and field.getAttribute('customFormat').casefold() not in {'1', 'true'}:
                return -1
            return int(field.getAttribute('s'))
    columns = _first(sheet.root, 'cols')
    styles = set()
    if columns is not None:
        for column in _elements(columns, 'col'):
            if int(column.getAttribute('min')) <= point[1] <= int(column.getAttribute('max')):
                styles.add(int(column.getAttribute('style') or 0))
    return next(iter(styles)) if len(styles) == 1 else (-1 if styles else 0)


def _plain_integer_format(package, cell, style=None):
    style = int(cell.getAttribute('s') or 0) if style is None else style
    return 0 <= style < len(package.number_formats) and package.number_formats[style] in {0, 1}


def _integer_identifier(package, cell, value, *, style=None):
    raw = _text(_first(cell, 'v'))
    if not _EXCEL_NUMBER.fullmatch(raw) or not _plain_integer_format(package, cell, style):
        return ''
    if type(value) is int:
        return str(value) if abs(value) < 10**15 else ''
    if (type(value) is Decimal and value.is_finite()
            and -10**15 < value < 10**15 and value == value.to_integral_value()):
        # Excel retains at most 15 significant decimal digits. A longer
        # identifier must be text so rounding cannot conceal a duplicate key.
        return str(int(value))
    return ''


def _reference_at(package, sheet, cell):
    formula = _first(cell, 'f')
    if formula is None or formula.getAttribute('t') not in {'', 'normal'}:
        return None
    match = _SIMPLE_REFERENCE.fullmatch(_text(formula).strip())
    if match is None:
        return None
    named_sheet = (match[1] or match[2] or '').replace("''", "'")
    if named_sheet:
        sheet = package.sheets.get(named_sheet.casefold())
        if sheet is None or '[' in named_sheet or ']' in named_sheet:
            return None
    try:
        point = _coordinate(match[3].replace('$', '').upper())
    except ValueError:
        return None
    # Excel references to non-anchor cells do not inherit a merged label's value.
    return (sheet, point) if sheet.bounds(point).corner == point else None


def _identity_at(package, sheet, point):
    seen = set()
    plain_integer = True
    while point in sheet.cells and (sheet.path, point) not in seen:
        seen.add((sheet.path, point))
        cell = sheet.cells[point]
        style = _effective_style(sheet, point)
        if (not (0 <= style < len(package.number_formats) and package.number_formats[style] in {0, 1, 49})
                or _conditional_display_issue(package, sheet, point)):
            break
        formula = _first(cell, 'f')
        if formula is None:
            value = sheet.value(point)
            kind = cell.getAttribute('t')
            if kind in {'inlineStr', 's', 'str'} and isinstance(value, str) and value.strip():
                return value.strip()
            if kind in {'', 'n'} and plain_integer:
                return _integer_identifier(package, cell, value, style=style)
            break
        reference = _reference_at(package, sheet, cell)
        if reference is None:
            break
        plain_integer = plain_integer and _plain_integer_format(package, cell, style)
        sheet, point = reference
    return ''


def _linked_identity_fields(sheet):
    """Find the stacked identity fields in a supported, explicitly referenced form."""
    anchors = (
        (_normal(value), point) for point in sorted(sheet.cells)
        if isinstance(value := sheet.value(point), str) and not value.startswith('=')
        and sheet.bounds(point).corner == point
    )
    title = next(((label, point) for label, point in anchors if label in _LINKED_HEADERS), None)
    if title is None:
        return {}
    title_label, (title_row, _) = title
    boundary, rows = _LINKED_HEADERS[title_label]
    labels = defaultdict(list)
    for label, point in anchors:
        if label == boundary and point[0] > title_row:
            end = point[0]
            break
        if label in _LINKED_HEADERS:
            return {}
        labels[label].append(point)
    else:
        return {}
    fields = {}
    previous_row = title_row
    for row_schema in rows:
        headings = []
        for label, _ in row_schema:
            points = [point for point in labels[label] if title_row < point[0] < end]
            if len(points) != 1:
                return {}
            headings.append(sheet.bounds(points[0]))
        row = headings[0].corner[0]
        if (row <= previous_row or any(heading.corner[0] != row for heading in headings)
                or any(left.end[1] + 1 != right.corner[1] for left, right in zip(headings, headings[1:]))):
            return {}
        previous_row = row
        for (_, key), heading in zip(row_schema, headings):
            if not key:
                continue
            point = (heading.end[0] + 1, heading.corner[1])
            value = sheet.bounds(point)
            if value.corner != point or value.end[0] >= end or value.end[1] != heading.end[1]:
                return {}
            fields[point] = key
    return fields


def _metadata_slots(sheet, header):
    """Discover the Form 3 labels, including units declared below the header."""
    for point in sorted(sheet.cells):
        row, col = point
        key = _metadata_label(sheet.value(point))
        if key is None:
            continue
        header_only = key != 'units'
        if header_only and row >= header:
            continue
        bounds = sheet.bounds(point)
        if bounds.corner != point or (header_only and bounds.end[0] >= header):
            continue
        for adjacent in ((row, bounds.end[1] + 1), (bounds.end[0] + 1, col)):
            if header_only and adjacent[0] >= header:
                continue
            value_bounds = sheet.bounds(adjacent)
            if header_only and value_bounds.end[0] >= header:
                continue
            anchor = value_bounds.corner
            value = sheet.value(anchor)
            if value is None or not str(value).strip() or _metadata_label(value) is not None:
                continue
            if header_only and isinstance(value, str) and not value.startswith('='):
                label = _normal(value)
                if label in _FORM3_HEADER_LABELS or (label in _FORM3_SECTIONS and value_bounds.end != anchor):
                    continue
            yield sheet, anchor, key


def _read_metadata(package, sheet, header):
    candidates = defaultdict(dict)
    slots = list(_metadata_slots(sheet, header))
    profiles = {}
    seen = set()
    for owner, point, key in slots:
        slot = (owner.path, point, key)
        if slot in seen:
            continue
        seen.add(slot)
        value = owner.value(point)
        if value is None or not str(value).strip():
            continue
        reference = _reference_at(package, owner, owner.cells.get(point)) if key != 'units' else None
        if reference is not None and reference[0] is not owner:
            linked, anchor = reference
            if linked.path not in profiles:
                profiles[linked.path] = _linked_identity_fields(linked)
            fields = profiles[linked.path]
            source_key = fields.get(anchor)
            # A Part Number formula may explicitly use a source slot labelled Drawing No.
            if source_key == key or (key, source_key) == ('part', 'drawing'):
                slots.extend((linked, field, role) for field, role in fields.items())
                linked_value = linked.value(anchor)
                if key in {'revision', 'serial'} and (linked_value is None or not str(linked_value).strip()):
                    continue
        identity = _identity_at(package, owner, point)
        if key == 'units' and identity.casefold() in {'mm', 'millimeters', 'millimetres'}:
            identity = 'mm'
        candidates[key][f'{owner.name}!{_address(point)}'] = identity
    identities = {}
    issues = []
    for key, choices in candidates.items():
        unverified = [location for location, value in choices.items() if not value]
        if unverified:
            issues.append(f'WORKBOOK_METADATA_UNVERIFIED: {key} at {", ".join(unverified)}')
        elif len(set(choices.values())) > 1:
            evidence = ', '.join(f'{location} = {value!r}' for location, value in choices.items())
            issues.append(f'WORKBOOK_METADATA_AMBIGUOUS: competing values for {key} at {evidence}')
        else:
            identities[key] = next(iter(choices.values()))
    units = identities.pop('units', '')
    return identities, units, issues


def _conditional_display_issue(package, sheet, point):
    for areas, rules in sheet.conditional_formats:
        if areas is None:
            return True
        if not any(area.covers(point) for area in areas):
            continue
        if rules.namespaceURI != _MAIN:
            return True
        for rule in _elements(rules, 'cfRule'):
            if rule.getElementsByTagNameNS('*', 'numFmt'):
                return True
            if rule.hasAttribute('dxfId'):
                index = rule.getAttribute('dxfId')
                if not re.fullmatch(r'[0-9]+', index) or int(index) >= len(package.dxf_display_changes):
                    return True
                if package.dxf_display_changes[int(index)]:
                    return True
    return False


def _numeric_requirement(package, sheet, point):
    cell = sheet.cells.get(point)
    if cell is None or cell.getAttribute('t') not in {'', 'n'} or _first(cell, 'f') is not None:
        return None
    raw = _text(_first(cell, 'v'))
    if not raw:
        return None
    error = f'UNVERIFIED_NUMERIC_REQUIREMENT: {sheet.name}!{_address(point)} '
    if not _EXCEL_NUMBER.fullmatch(raw):
        return raw, '', error + 'is not a supported numeric token'
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        return raw, '', error + 'has an unsupported numeric exponent or representation'
    if (not value.is_finite() or value.copy_abs() > Decimal('1.79769313486232e308')
            or (value and value.copy_abs() < Decimal('2.2250738585072e-308'))):
        return raw, '', error + 'is outside the verified Excel numeric range'
    binary = float(value)
    if not math.isfinite(binary) or (value and abs(binary) < 2.2250738585072014e-308):
        return raw, '', error + 'has no verified finite normal binary64 representation'
    if value.is_zero():
        return '0', '', ''  # Never expand a scaled zero; scalar nominals must be positive.
    digits = value.as_tuple().digits
    end = len(digits)
    while end > 1 and digits[end - 1] == 0:
        end -= 1
    if end <= 15:
        return format(value, 'f'), '', ''
    style = _effective_style(sheet, point)
    if not (0 <= style < len(package.number_formats) and package.number_formats[style] == 0):
        return raw, '', error + 'precision normalization requires literal General format'
    canonical = Context(prec=15, rounding=ROUND_DOWN).create_decimal(value)
    # Binary conversion is solely a representation-equivalence guard. Measured
    # values and all specification arithmetic remain exact Decimal/string data.
    if struct.pack('!d', binary) != struct.pack('!d', float(canonical)):
        return raw, '', error + 'exceeds verified precision and is not an identical binary64 serialization artifact'
    text = format(canonical, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    evidence = (f'NUMERIC_SERIALIZATION_CANONICALIZED: {sheet.name}!{_address(point)} raw {raw!r} '
                f'to {text!r}; truncate-15-significant-digits-toward-zero with identical finite binary64; input unchanged')
    return text, evidence, ''


def _requirement_format(package, sheet, point):
    style = _effective_style(sheet, point)
    if not (0 <= style < len(package.number_formats) and package.number_formats[style] in {0, 49}
            and package.style_font_definitions[style]):
        return ''
    cell = sheet.cells.get(point)
    rich = None
    if cell is not None:
        if cell.getAttribute('t') == 's':
            raw = _text(_first(cell, 'v'))
            if not raw:
                return ''
            rich = package.rich_string_definitions.get(int(raw))
        elif _first(_first(cell, 'is'), 'r') is not None:
            rich = [_format_definition(child) for child in _elements(_first(cell, 'is'))]
    return json.dumps((package.number_formats[style], package.style_font_definitions[style], rich))


def _requirement(package, sheet, point, type_label):
    cell = sheet.cells.get(point)
    style = _effective_style(sheet, point)
    font = package.style_fonts[style] if 0 <= style < len(package.style_fonts) else ''
    value = sheet.value(point)
    text = '' if value is None else str(value)
    origin = (f'FAIR_REQUIREMENT_SOURCE: {sheet.name}!{_address(point)}; '
              f'style {style}; font {font or "unverified"!r}; raw {text!r}')
    numeric = _numeric_requirement(package, sheet, point)
    if numeric is not None:
        normalized, evidence, issue = numeric
        return normalized, '; '.join(item for item in (evidence, origin) if item), issue
    if type_label.strip().casefold() != 'diameter' or not text.lstrip().startswith('¡'):
        return text, origin, ''
    cell = sheet.cells[point]
    style = _effective_style(sheet, point)
    if not 0 <= style < len(package.style_fonts) or package.style_fonts[style].casefold() != 'ims':
        return text, origin, ''
    kind = cell.getAttribute('t')
    if ((kind == 's' and int(_text(_first(cell, 'v'))) in package.rich_strings)
            or (kind == 'inlineStr' and _first(_first(cell, 'is'), 'r') is not None)):
        return text, origin, ''
    evidence = f'{sheet.name}!{_address(point)} uses the IMS diameter glyph {text!r}; {origin}'
    return text.replace('¡', 'Ø', 1), evidence, ''


def _find_header(sheets):
    complete, incomplete, duplicate = [], [], []
    for sheet in sheets:
        labels = []
        for point in sorted(sheet.cells):
            role = _HEADINGS.get(_normal(sheet.value(point)))
            if role:
                bounds = sheet.bounds(point)
                if bounds.corner == point:
                    labels.append((role, bounds))
        for row in sorted({bounds.corner[0] for _, bounds in labels}):
            hits = defaultdict(list)
            for role, bounds in labels:
                if bounds.corner[0] <= row <= bounds.end[0]:
                    hits[role].append(bounds.corner[1])
            where = f'{sheet.name} row {row}'
            if len(hits) >= len(_ROLES) - 1 and any(len(columns) > 1 for columns in hits.values()):
                duplicate.append(where)
            elif len(hits) == len(_ROLES):
                complete.append((sheet, row, {role: columns[0] for role, columns in hits.items()}))
            elif len(hits) >= len(_ROLES) - 1:
                incomplete.append(f'{where} missing {", ".join(role for role in _ROLES if role not in hits)}')
    if duplicate:
        return None, f'DUPLICATE_FORM3_HEADINGS: {", ".join(duplicate)}'
    if len(complete) > 1:
        return None, 'AMBIGUOUS_FORM3_TABLE: ' + ', '.join(f'{sheet.name} row {row}' for sheet, row, _ in complete)
    if not complete or incomplete:
        detail = ', '.join(incomplete) or 'required numbered headings 5, 7, 8, 9 and 10'
        return None, f'FORM3_HEADINGS_MISSING: {detail}'
    return complete[0], ''


def _targets(package, sheet, header, columns, *, reporting_groups=False):
    targets, issues = [], []
    characteristic_rows = []
    seen_char_cells = set()
    char_column = columns['char']
    formula_char_cells = set()
    # A formula range may supply a Char No. even if its cell has no stored value.
    for area in sheet.formula_ranges:
        point = max(header + 1, area.corner[0]), char_column
        if area.covers(point):
            formula_char_cells.add(point)
    header_ranges = {role: sheet.bounds((header, col)) for role, col in columns.items()}
    header_cells = {bounds.corner for bounds in header_ranges.values()}
    for point in sheet.cells:
        if point not in header_cells and point[0] <= header and _NUMBERED_FIELD.match(_normal(sheet.value(point))):
            bounds = sheet.bounds(point)
            if bounds.corner == point and header <= bounds.end[0]:
                header_ranges[_address(point)] = bounds
    neighboring_fields = {
        role: [bounds for field, bounds in header_ranges.items() if field != role]
        for role in ('char', 'results', 'tooling')
    }
    parent = None
    previous_row = header
    for row in sorted(sheet.rows):
        if row <= header:
            continue
        if row != previous_row + 1:
            parent = None
        previous_row = row
        ranges = {role: sheet.bounds((row, col)) for role, col in columns.items()}
        points = {role: bounds.corner for role, bounds in ranges.items()}
        char_cell = points['char']
        if char_cell in header_cells or char_cell in seen_char_cells:
            parent = None
            continue
        has_formula = _first(sheet.cells.get(char_cell), 'f') is not None
        if has_formula or any(area.covers(char_cell) for area in sheet.formula_ranges):
            formula_char_cells.add(char_cell)
            char = sheet.value(char_cell) if has_formula else '(formula-controlled)'
        else:
            char = sheet.value(char_cell)
        if char is None or not str(char).strip():
            parent = None
            continue
        seen_char_cells.add(char_cell)
        raw_code = str(char).strip()
        numeric = char_cell not in formula_char_cells and sheet.cells[char_cell].getAttribute('t') in {'', 'n'}
        key_style = _effective_style(sheet, char_cell)
        code = _integer_identifier(package, sheet.cells[char_cell], char, style=key_style) if numeric else raw_code.upper()
        result, tooling = (sheet.value(points[role]) for role in ('results', 'tooling'))
        issues_for_row = []
        if (not (0 <= key_style < len(package.number_formats)
                 and package.number_formats[key_style] in {0, 1, 49})
                or _conditional_display_issue(package, sheet, char_cell)):
            key_issue = (f'UNVERIFIED_CHAR_NO_DISPLAY: {sheet.name}!{_address(char_cell)} '
                         'characteristic formatting could conceal a suffix or duplicate key')
            issues.append(key_issue)
            issues_for_row.append(key_issue)
        spanning_char = ranges['char'].corner[0] != ranges['char'].end[0]
        char_crosses_field = reporting_groups and any(
            ranges['char'].shares_column(field) for field in neighboring_fields['char']
        )
        verified_group_label = (reporting_groups and not issues_for_row and not spanning_char and not char_crosses_field
                                and char_cell not in formula_char_cells and type(char) in {str, int, Decimal})
        raw_char_no = (_text(_first(sheet.cells[char_cell], 'v')) if numeric else str(char)) if reporting_groups else ''
        characteristic_evidence = ''
        if reporting_groups:
            characteristic_evidence = f'FAIR_CHAR_NO_SOURCE: {sheet.name}!{_address(char_cell)} raw {raw_char_no!r}'
        if verified_group_label and code and _CHAR_NO.fullmatch(code):
            parent_code = code[:-1] if code[-1].isalpha() else code
            if parent is None or parent[0] != parent_code:
                parent = parent_code, char_cell
        elif verified_group_label and parent and re.fullmatch(r'[A-Z]', code):
            parent_code, parent_cell = parent
            code = parent_code + code
            characteristic_evidence += (
                f'; FAIR_SUFFIX_PARENT: {sheet.name}!{_address(parent_cell)} established {parent_code!r}; resolved {code!r}'
            )
        else:
            parent = None
        if not code:
            code = f'{raw_code} (display unverified)'
            issues.append(
                f'UNVERIFIED_CHAR_NO_FORMAT: {sheet.name}!{_address(char_cell)} '
                'cannot be verified as an integer in General or 0 format'
            )
        elif type(char) not in {str, int, Decimal} or not _CHAR_NO.fullmatch(code):
            code = raw_code
            issues_for_row.append('UNSUPPORTED_CHAR_NO: unable to verify the characteristic label')
        if spanning_char or (not reporting_groups and any(
                ranges[role].corner[0] != ranges[role].end[0] for role in ('type', 'requirement'))):
            issues_for_row.append('AMBIGUOUS_FORM3_ROW: characteristic fields span multiple rows')
        if (char_crosses_field or len(set(points.values())) != len(points)
                or any(point in header_cells for point in points.values())):
            issues_for_row.append('AMBIGUOUS_FORM3_ROW: overlapping characteristic fields or headings')
        if any(ranges[role].shares_column(field) for role in ('results', 'tooling') for field in neighboring_fields[role]):
            issues_for_row.append('AMBIGUOUS_FORM3_ROW: a Result or Tooling merge crosses another numbered field')
        if any(area.covers(points[role]) for area in sheet.formula_ranges for role in ('results', 'tooling')):
            issues_for_row.append('FORMULA_DESTINATION: an existing formula controls a destination')
        result_field = sheet.cells.get(points['results'])
        result_formula = _first(result_field, 'f')
        if reporting_groups and result_formula is not None and (
            result_formula.getAttribute('t') not in {'', 'normal'}
            or result_field.hasAttribute('cm') or result_field.hasAttribute('vm')
        ):
            issues_for_row.append('FORMULA_DESTINATION: shared, array or metadata-controlled Result formula ownership is unverified')
        for role in ('type', 'requirement'):
            point = points[role]
            field = sheet.cells.get(point)
            if (_first(field, 'f') is not None
                    or any(area.covers(point) for area in sheet.formula_ranges)):
                issues_for_row.append(
                    f'FORMULA_CHARACTERISTIC_FIELD: {sheet.name}!{_address(point)} '
                    f'has a formula-controlled {role}; cached values cannot establish the requirement'
                )
            if _conditional_display_issue(package, sheet, point):
                issues_for_row.append(
                    f'CONDITIONAL_REQUIREMENT_FORMAT: {sheet.name}!{_address(point)} '
                    f'conditional formatting can change the displayed {role}; literal meaning is unverified'
                )
            if field is not None:
                if field.getAttribute('t') not in {'', 'n', 'inlineStr', 's', 'str'}:
                    issues_for_row.append(
                        f'UNVERIFIED_CHARACTERISTIC_VALUE_TYPE: {sheet.name}!{_address(point)} '
                        f'{role} is not a verified literal text/number'
                    )
                style = _effective_style(sheet, point)
                if not (0 <= style < len(package.number_formats)
                        and package.number_formats[style] in {0, 49}):
                    issues_for_row.append(
                        f'UNVERIFIED_REQUIREMENT_FORMAT: {sheet.name}!{_address(point)} '
                        f'{role} display is not verified as literal General/Text; formatting may change its meaning'
                    )
        type_label = str(sheet.value(points['type']) or '')
        requirement, requirement_evidence, requirement_issue = _requirement(package, sheet, points['requirement'], type_label)
        if reporting_groups and points['type'][0] != row:
            characteristic_evidence += f'; FAIR_TYPE_INHERITED: {sheet.name}!{_address(points["type"])} raw {type_label!r}'
        if reporting_groups and points['requirement'][0] != row:
            requirement_evidence += f'; FAIR_REQUIREMENT_INHERITED: {sheet.name}!{_address(points["requirement"])}'
        if requirement_issue:
            issues_for_row.append(requirement_issue)
        targets.append(Target(
            code, type_label, requirement,
            _address(points['results']), _address(points['tooling']), result, result is not None,
            '' if tooling is None else str(tooling), tooling is not None, ' | '.join(issues_for_row), requirement_evidence,
            raw_char_no=raw_char_no, characteristic_evidence=characteristic_evidence,
            requirement_format=_requirement_format(package, sheet, points['requirement']),
        ))
        characteristic_rows.append(row)
    for point in sorted(formula_char_cells):
        issues.append(
            f'UNVERIFIED_CHAR_NO_FORMULA: {sheet.name}!{_address(point)} '
            'has a formula-based Char No. that could conceal a duplicate key'
        )
    char_counts = Counter(target.char_no for target in targets if _CHAR_NO.fullmatch(target.char_no))
    duplicates = [value for value, count in char_counts.items() if count > 1]
    if duplicates:
        issues.append(f'DUPLICATE_CHAR_NO: {", ".join(duplicates)}')
    result_counts = Counter(target.results_cell for target in targets)
    shared_results = [value for value, count in result_counts.items() if count > 1]
    if shared_results and not reporting_groups:
        issues.append(f'SHARED_RESULTS_DESTINATION: {", ".join(shared_results)}')
    tooling_counts = Counter(target.tooling_cell for target in targets)
    overlaps = sorted(set(tooling_counts).intersection(target.results_cell for target in targets))
    if overlaps:
        issues.append(f'OVERLAPPING_RESULTS_TOOLING: {", ".join(overlaps)}')
    if reporting_groups:
        merged_heights = {_address(area.corner): area.end[0] - area.corner[0] + 1
                          for area in sheet.merges if area.corner[0] != area.end[0]}
        for index, target in enumerate(targets):
            shared_tooling = tooling_counts[target.tooling_cell] > 1
            shared_result = result_counts[target.results_cell] > 1
            holds = [target.issue] if target.issue else []
            if shared_result:
                holds.append('SHARED_RESULTS_DESTINATION: multiple characteristics share a Result')
            for role, cell, owners in (('Result', target.results_cell, result_counts),
                                       ('Tooling', target.tooling_cell, tooling_counts)):
                if owners[cell] < merged_heights.get(cell, 1):
                    holds.append(f'UNOWNED_MERGED_DESTINATION: {role} at {cell} spans a row without a characteristic')
            targets[index] = replace(target, issue=' | '.join(holds), shared_tooling=shared_tooling,
                                     shared_results=shared_result)
    else:
        targets = [replace(target, issue=target.issue or 'SHARED_TOOLING_DESTINATION: multiple characteristics share Tooling')
                   if tooling_counts[target.tooling_cell] > 1 else target for target in targets]
    rows = characteristic_rows if reporting_groups else (_coordinate(target.results_cell)[0] for target in targets)
    return _optional_inspection_fields(package, sheet, header, targets, rows), issues



def _optional_inspection_fields(package, sheet, header, targets, rows):
    """Auxiliary fields never establish or invalidate the core Form 3 layout."""
    headings = defaultdict(list)
    boundaries, numbered_fields = [], []
    for point in sorted(sheet.cells):
        value = sheet.value(point)
        bounds = sheet.bounds(point)
        if point != bounds.corner or not (point[0] <= header <= bounds.end[0]):
            continue
        label = _normal(value)
        if _NUMBERED_FIELD.match(label):
            boundaries.append(bounds)
            numbered_fields.append((int(re.match(r'[0-9]+', label)[0]), bounds))
        role = _OPTIONAL_HEADINGS.get(label)
        if role:
            headings[role].append((point, bounds))
    heading_issues = {}
    for role, number in (('nonconformance', 11), ('comments', 12)):
        if len(headings[role]) != 1:
            continue
        _, area = headings[role][0]
        # A recognized label cannot relocate an inspection field into the
        # accountability columns or reverse the numbered inspection order.
        if any((other_number < number and other.end[1] >= area.corner[1])
               or (other_number > number and other.corner[1] <= area.end[1])
               or (other_number == number and other != area)
               for other_number, other in numbered_fields if other != area):
            heading_issues[role] = f'INSPECTION_DESTINATION_UNVERIFIED: {role} heading is outside verified numbered inspection order'
    fields = []
    for target, row in zip(targets, rows, strict=True):
        optional = []
        for role in ('nonconformance', 'comments'):
            choices = headings[role]
            issue = heading_issues.get(role, '')
            if len(choices) != 1:
                issue = f'INSPECTION_DESTINATION_UNVERIFIED: {role} heading missing or ambiguous'
                optional.append(InspectionCell(role, '', issue=issue))
                continue
            heading, heading_range = choices[0]
            style = _effective_style(sheet, heading)
            if (_first(sheet.cells.get(heading), 'f') is not None
                    or any(area.covers(heading) for area in sheet.formula_ranges)
                    or not (0 <= style < len(package.number_formats) and package.number_formats[style] in {0, 49})
                    or _conditional_display_issue(package, sheet, heading)):
                issue = f'INSPECTION_DESTINATION_UNVERIFIED: {role} heading display is unverified'
            point = (row, heading[1])
            area = sheet.bounds(point)
            if (area.corner != point or area.end[0] != row or heading_range.end[0] >= row
                    or any(area.shares_column(other) for other in boundaries if other != heading_range)
                    or any(control.covers(area.corner) for control in sheet.formula_ranges)):
                issue = f'INSPECTION_DESTINATION_UNVERIFIED: {role} destination overlaps or is shared/formula-controlled'
            value = sheet.value(area.corner)
            optional.append(InspectionCell(role, _address(area.corner), value, value is not None, issue))
        fields.append(replace(target, inspection_cells=tuple(optional)))
    owners = Counter(field.cell for target in fields for field in target.inspection_cells if field.cell)
    core = {cell for target in targets for cell in (target.results_cell, target.tooling_cell)}
    return tuple(replace(target, inspection_cells=tuple(
        replace(field, issue=field.issue or 'INSPECTION_DESTINATION_UNVERIFIED: shared destination')
        if field.cell and (owners[field.cell] > 1 or field.cell in core) else field
        for field in target.inspection_cells)) for target in fields)


def _discover(package, digest, *, reporting_groups=False):
    test_only = any(_is_review(sheet) and sheet.value((1, 1)) == _TEST_REVIEW_TITLE
                    for sheet in package.sheets.values())
    sheets = [sheet for sheet in package.sheets.values() if not _is_review(sheet)]
    header, heading_issue = _find_header(sheets)
    if header is None:
        return Form3('', '', (), {}, '', (heading_issue,), (), digest, test_only, reporting_groups)
    sheet, row, columns = header
    for column in columns.values():
        point = sheet.bounds((row, column)).corner
        cell = sheet.cells[point]
        style = _effective_style(sheet, point)
        if (_first(cell, 'f') is not None
                or any(area.covers(point) for area in sheet.formula_ranges)
                or not (0 <= style < len(package.number_formats) and package.number_formats[style] in {0, 49})
                or _conditional_display_issue(package, sheet, point)):
            issue = (f'UNVERIFIED_FORM3_HEADINGS: {sheet.name}!{_address(point)} '
                     'display/formula provenance cannot establish one verified destination layout')
            return Form3(sheet.name, '', (), {}, '', (issue,), (), digest, test_only, reporting_groups)
    identities, units, issues = _read_metadata(package, sheet, row)
    targets, destination_issues = _targets(package, sheet, row, columns, reporting_groups=reporting_groups)
    return Form3(sheet.name, '' if destination_issues else sheet.path, targets, identities, units,
                 tuple(issues + destination_issues), (), digest, test_only, reporting_groups)


def _source_bytes(path):
    if path.suffix.casefold() != '.xlsx':
        raise ValueError('A standard .xlsx workbook is required')
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f'Cannot read XLSX workbook {path.name}: {exc.strerror}') from exc


def read_form3(path: Path, *, reporting_groups=False) -> Form3:
    """Read the source package, with optional reporting-group inventories."""
    source = _source_bytes(Path(path))
    try:
        with ZipFile(BytesIO(source)) as archive:
            return _discover(_Package(archive), sha256(source).hexdigest(), reporting_groups=reporting_groups)
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError('Unreadable or unsupported XLSX package, including encrypted workbooks') from exc


def _with_text(cell, value):
    if len(value.encode('utf-16-le', 'surrogatepass')) // 2 > 32_767:
        raise ValueError('Draft text exceeds the Excel cell limit')
    cell.setAttribute('t', 'inlineStr')
    for child in _elements(cell):
        if child.localName in {'v', 'is', 'f'}:
            cell.removeChild(child)
    inline = _add(cell, 'is', _first(cell, 'extLst'))
    text = _add(inline, 't')
    text.setAttributeNS(_XML, 'xml:space', 'preserve')
    escaped = _EXCEL_ESCAPE.sub(lambda match: '_x005F_' + match[0][1:], value)
    escaped = _INVALID_TEXT.sub(lambda match: f'_x{ord(match[0]):04X}_', escaped)
    text.appendChild(cell.ownerDocument.createTextNode(escaped))


def _ordered_insert(parent, local, field, rank, new_rank):
    before = next((node for node in _elements(parent, local) if rank(node.getAttribute(field)) > new_rank), None)
    return _add(parent, local, before)


def _write_cells(sheet, writes):
    for point, value in sorted((_coordinate(address), value) for address, value in writes.items()):
        row_no, col = point
        row = sheet.rows.get(row_no)
        if row is None:
            row = _ordered_insert(sheet.data, 'row', 'r', int, row_no)
            row.setAttribute('r', str(row_no))
            sheet.rows[row_no] = row
        cell = sheet.cells.get(point)
        if cell is None:
            cell = _ordered_insert(row, 'c', 'r', lambda address: _coordinate(address)[1], col)
            cell.setAttribute('r', _address(point))
            sheet.cells[point] = cell
        _with_text(cell, value)


def _invalidate_replaced_formula_chain(package, archive, sheet, writes):
    """Drop an optional calculation cache only when a formula is being removed.

    Excel rebuilds the chain on the full recalculation already requested by
    _append_review. Other worksheets, formulas and cached cell values stay intact.
    """
    if not any(_first(sheet.cells.get(_coordinate(address)), 'f') is not None for address in writes):
        return set()
    removed = set()
    for relationship in list(_elements(package.rels, 'Relationship')):
        if relationship.getAttribute('Type') != f'{_DOC_REL}/calcChain':
            continue
        path = _related_path(_WORKBOOK, relationship)
        _document(archive, path, _MAIN, 'calcChain')
        removed.add(path)
        package.rels.removeChild(relationship)
        for entry in list(_elements(package.content_types, 'Override')):
            if entry.getAttribute('PartName').lstrip('/').casefold() == path.casefold():
                package.content_types.removeChild(entry)
    return removed


def _mapped_assignment(plan, target, row):
    suffix = re.fullmatch(r'([0-9]+)[A-Z]', target.char_no)
    if not suffix or row.get('Mapping parent') != suffix[1]:
        return False
    if (row.get('Status') not in {'TRANSFERRED', 'TRANSFERRED_REVIEW_REQUIRED'}
            or row.get('Char No.') != target.char_no
            or row.get('Report SHA256') != plan.metadata.get('report_sha256')
            or row.get('Value written') != plan.writes.get(target.results_cell)):
        return False
    kind = row.get('Source kind')
    source_kind = {'Balloon text': 'balloon-text', 'Machine record': 'machine'}.get(kind)
    source_index = row.get('Source annotation' if kind == 'Balloon text' else 'Source record')
    if source_kind is None or type(source_index) is not int or source_index < 1:
        return False
    if kind == 'Balloon text' and row.get('Balloon label') != '#BUB_' + suffix[1]:
        return False
    if kind == 'Machine record' and row.get('CMM Dim No.') != suffix[1]:
        return False
    if (row.get('Instance mapping') not in {'explicit', 'report-order'}
            or not isinstance(row.get('Mapping reference'), str) or not row['Mapping reference'].strip()):
        return False
    try:
        assignments = json.loads(plan.metadata.get('instance_mapping_assignments', '[]'))
    except (ValueError, TypeError):
        return False
    if not isinstance(assignments, list):
        return False
    expected = {'target': target.char_no, 'source_index': source_index,
                'source_kind': source_kind, 'parent': suffix[1],
                'policy': row['Instance mapping'], 'reference': row['Mapping reference']}
    matches = [assignment for assignment in assignments
               if isinstance(assignment, dict) and assignment.get('target') == target.char_no]
    return matches == [expected] and type(matches[0].get('source_index')) is int


def _group_writes(plan, form):
    """Authorize shared annotation ownership only with complete group proof."""
    def reject():
        raise ValueError('The draft plan contains invalid group PASS proof or a write outside a verified blank Result or Tooling cell')

    try:
        groups = json.loads(plan.metadata.get('group_pass_assignments', '[]'))
    except (ValueError, TypeError):
        reject()
    if not isinstance(groups, list):
        reject()
    if groups:
        from .verdicts import group_target_keys
    allowed, highlightable, grouped = set(), set(), set()
    parents, sources = set(), set()
    prefix = "'" + form.sheet_name.replace("'", "''") + "'!"
    trace_fields = ('Report', 'Report SHA256', 'Source annotation', 'Balloon label',
                    'PDF page', 'Visual lines', 'Source column', 'Source value', 'Source kind')
    for group in groups:
        if (not isinstance(group, dict)
                or set(group) != {'parent', 'source_index', 'targets', 'policy'}
                or not isinstance(group['parent'], str) or not re.fullmatch(r'[0-9]+', group['parent'])
                or type(group['source_index']) is not int or group['source_index'] < 1
                or group['policy'] != 'reported-group-pass'
                or not isinstance(group['targets'], list) or not group['targets']
                or any(not isinstance(key, str) for key in group['targets'])):
            reject()
        parent, index, keys = group['parent'], group['source_index'], tuple(group['targets'])
        if (keys != group_target_keys(form, parent) or parent in parents or index in sources
                or grouped.intersection(keys)):
            reject()
        parents.add(parent)
        sources.add(index)
        grouped.update(keys)
        label = '#BUB_' + parent
        raw = [row for row in plan.review_rows if row.get('Status') == 'ANNOTATION'
               and row.get('Balloon label') == label]
        label_rows = [row for row in raw if row.get('Source value') == label]
        payload_rows = [row for row in raw if row.get('Source value') == 'PASS']
        if len(raw) != 2 or len(label_rows) != 1 or len(payload_rows) != 1:
            reject()
        payload, label_row = payload_rows[0], label_rows[0]
        for row in (payload, label_row):
            if (row.get('Source kind') != 'Balloon text' or row.get('Source column') != 'Balloon text'
                    or type(row.get('Source annotation')) is not int or row['Source annotation'] < 1
                    or type(row.get('PDF page')) is not int or row['PDF page'] < 1
                    or not isinstance(row.get('Visual lines'), str) or not row['Visual lines'].strip()
                    or row.get('Report') != plan.metadata.get('report') or not row.get('Report')
                    or row.get('Report SHA256') != plan.metadata.get('report_sha256')
                    or not re.fullmatch(r'[a-fA-F0-9]{64}', str(row.get('Report SHA256', '')))
                    or row.get('CMM line')):
                reject()
        def visual_bounds(row):
            match = re.fullmatch(r'([1-9][0-9]*)[–-]([1-9][0-9]*)', row['Visual lines'])
            return tuple(map(int, match.groups())) if match and int(match[1]) <= int(match[2]) else None
        label_lines, payload_lines = visual_bounds(label_row), visual_bounds(payload)
        if (not label_lines or not payload_lines or label_row['PDF page'] != payload['PDF page']
                or label_lines[1] >= payload_lines[0]
                or payload['Source annotation'] != index or label_row['Source annotation'] == index
                or any(row.get('Status') == 'ANNOTATION' and row.get('Source annotation') in
                       {index, label_row['Source annotation']} and row not in raw for row in plan.review_rows)
                or any(row.get('Source kind') == 'Machine record' and row.get('CMM Dim No.') == parent
                       for row in plan.review_rows)):
            reject()
        new_targets = [target for target in form.targets if target.char_no in keys and not target.results_present]
        for target in new_targets:
            traces = [row for row in plan.review_rows if row.get('Destination') == prefix + target.results_cell]
            if len(traces) != 1:
                reject()
            row = traces[0]
            if (target.issue or plan.writes.get(target.results_cell) != 'PASS'
                    or row.get('Status') != 'TRANSFERRED_REVIEW_REQUIRED'
                    or row.get('Char No.') != target.char_no
                    or row.get('Group verdict') != 'PASS'
                    or not isinstance(row.get('Group targets'), str)
                    or tuple(part.strip() for part in row['Group targets'].split(',')) != keys
                    or row.get('Value written') != 'PASS'
                    or type(row.get('Source annotation')) is not int
                    or type(row.get('PDF page')) is not int
                    or row.get('Tooling destination') != prefix + target.tooling_cell
                    or row.get('CMM line')
                    or any(row.get(field) != payload.get(field) for field in trace_fields)
                    or any(row.get(field) for field in ('Instance mapping', 'Mapping parent', 'Mapping reference'))):
                reject()
            allowed.add(target.results_cell)
            highlightable.add(target.results_cell)
            for field in inspection_fields(target):
                if field.issue or not field.cell:
                    continue
                if not field.present:
                    if plan.writes.get(field.cell) != 'N/A':
                        reject()
                    allowed.add(field.cell)
                    highlightable.add(field.cell)
                elif field.present and field.value == 'N/A':
                    highlightable.add(field.cell)
        # Every transferred claim for this source must be one of the new destinations.
        expected = {prefix + target.results_cell for target in new_targets}
        claims = [row for row in plan.review_rows if row.get('Source kind') == 'Balloon text'
                  and row.get('Source annotation') == index
                  and str(row.get('Status', '')).startswith('TRANSFERRED')]
        if len(claims) != len(expected) or {row.get('Destination') for row in claims} != expected:
            reject()
    if (any(not isinstance(cell, str) for cell in plan.highlights)
            or len(plan.highlights) != len(set(plan.highlights))
            or set(plan.highlights) != highlightable
            or any(row.get('Group verdict') or row.get('Group targets') for row in plan.review_rows
                   if row.get('Status') == 'TRANSFERRED_REVIEW_REQUIRED'
                   and row.get('Char No.') not in grouped)):
        reject()
    return allowed, grouped, sources


def _highlight_cells(package, sheet, highlights):
    """Append fill-only styles, retaining all original style definitions."""
    if not highlights:
        return
    root = package.styles_root
    if root is None:
        raise ValueError('Cannot safely highlight a workbook without verified styles')
    fills, cell_xfs = _first(root, 'fills'), _first(root, 'cellXfs')
    if fills is None or cell_xfs is None:
        raise ValueError('Cannot safely highlight unsupported workbook styles')
    styles = _elements(cell_xfs, 'xf')
    old_fills = _elements(fills, 'fill')
    if not styles or not old_fills:
        raise ValueError('Cannot safely highlight unsupported workbook styles')
    fill_id = len(old_fills)
    fill = _add(fills, 'fill')
    pattern = _add(fill, 'patternFill')
    pattern.setAttribute('patternType', 'solid')
    _add(pattern, 'fgColor').setAttribute('rgb', _HIGHLIGHT)
    _add(pattern, 'bgColor').setAttribute('indexed', '64')
    fills.setAttribute('count', str(fill_id + 1))
    cloned = {}
    for address in highlights:
        area = sheet.bounds(_coordinate(address))
        if area.corner != _coordinate(address) or area.corner[0] != area.end[0]:
            raise ValueError('Cannot safely highlight an unverified merged destination')
        for col in range(area.corner[1], area.end[1] + 1):
            point = (area.corner[0], col)
            if any(areas is None or any(bounds.covers(point) for bounds in areas)
                   for areas, _ in sheet.conditional_formats):
                raise ValueError('Cannot safely highlight a conditionally formatted destination')
            style = _effective_style(sheet, point)
            if not 0 <= style < len(styles):
                raise ValueError('Cannot safely highlight an unsupported inherited style')
            if style not in cloned:
                xf = styles[style].cloneNode(deep=True)
                try:
                    if not 0 <= int(xf.getAttribute('fillId') or 0) < len(old_fills):
                        raise ValueError('Unsupported fill')
                except ValueError as exc:
                    raise ValueError('Cannot safely highlight an unsupported fill style') from exc
                xf.setAttribute('fillId', str(fill_id))
                xf.setAttribute('applyFill', '1')
                cloned[style] = len(_elements(cell_xfs, 'xf'))
                cell_xfs.appendChild(xf)
            row = sheet.rows.get(point[0])
            if row is None:
                row = _ordered_insert(sheet.data, 'row', 'r', int, point[0])
                row.setAttribute('r', str(point[0]))
                sheet.rows[point[0]] = row
            cell = sheet.cells.get(point)
            if cell is None:
                cell = _ordered_insert(row, 'c', 'r', lambda address: _coordinate(address)[1], col)
                cell.setAttribute('r', _address(point))
                sheet.cells[point] = cell
            cell.setAttribute('s', str(cloned[style]))
    cell_xfs.setAttribute('count', str(len(_elements(cell_xfs, 'xf'))))


def _validate_highlights(package, sheet, highlights):
    styles = _elements(_first(package.styles_root, 'cellXfs'), 'xf')
    fills = _elements(_first(package.styles_root, 'fills'), 'fill')
    for address in highlights:
        area = sheet.bounds(_coordinate(address))
        for col in range(area.corner[1], area.end[1] + 1):
            style = _effective_style(sheet, (area.corner[0], col))
            try:
                fill = fills[int(styles[style].getAttribute('fillId'))]
                pattern = _first(fill, 'patternFill')
                if pattern.getAttribute('patternType') != 'solid' or _first(pattern, 'fgColor').getAttribute('rgb') != _HIGHLIGHT:
                    raise ValueError('Incorrect fill')
            except (IndexError, ValueError, AttributeError) as exc:
                raise ValueError(f'Draft validation failed for highlighted destination {address}') from exc


def _validate_writes(plan, form):
    if not plan.writes and not plan.highlights:
        return
    if (form.issues or plan.metadata.get('status') == 'BLOCKED' or not form.sheet_path
            or (plan.sheet_path, plan.sheet_name) != (form.sheet_path, form.sheet_name)):
        raise ValueError('The draft plan cannot write to an unresolved or blocked Form 3')
    try:
        assignments = json.loads(plan.metadata.get('instance_mapping_assignments', '[]'))
    except (ValueError, TypeError) as error:
        raise ValueError('The draft plan contains invalid instance mapping evidence') from error
    if not isinstance(assignments, list) or any(not isinstance(item, dict) for item in assignments):
        raise ValueError('The draft plan contains invalid instance mapping evidence')
    mapped_targets, mapped_sources = set(), set()
    fields = {'target', 'source_index', 'source_kind', 'parent', 'policy', 'reference'}
    for item in assignments:
        if (set(item) != fields
                or not isinstance(item['target'], str) or not re.fullmatch(r'[0-9]+[A-Z]', item['target'])
                or item['parent'] != item['target'][:-1]
                or type(item['source_index']) is not int or item['source_index'] < 1
                or item['source_kind'] not in ('machine', 'balloon-text')
                or item['policy'] not in ('explicit', 'report-order')
                or not isinstance(item['reference'], str) or not item['reference'].strip()):
            raise ValueError('The draft plan contains invalid instance mapping evidence')
        source = (item['source_kind'], item['source_index'])
        if item['target'] in mapped_targets or source in mapped_sources:
            raise ValueError('The draft plan contains conflicting instance mapping evidence')
        mapped_targets.add(item['target'])
        mapped_sources.add(source)
    allowed, grouped, group_sources = _group_writes(plan, form)
    if mapped_targets.intersection(grouped) or any(('balloon-text', index) in mapped_sources for index in group_sources):
        raise ValueError('The draft plan contains conflicting group PASS and instance mapping evidence')
    group_allowed = set(allowed)
    for target in form.targets:
        if target.char_no in grouped or target.issue or target.results_present or target.results_cell not in plan.writes:
            continue
        prefix = "'" + form.sheet_name.replace("'", "''") + "'!"
        destination_rows = [row for row in plan.review_rows if row.get('Destination') == prefix + target.results_cell]
        mapped_rows = [row for row in destination_rows
                       if any(row.get(field) for field in ('Instance mapping', 'Mapping parent', 'Mapping reference'))]
        if target.char_no in mapped_targets and len(mapped_rows) != 1:
            continue
        if mapped_rows and (len(mapped_rows) != 1 or not _mapped_assignment(plan, target, mapped_rows[0])):
            continue
        if (re.fullmatch(r'[0-9]+[A-Z]', target.char_no) and not mapped_rows
                and (len(destination_rows) != 1
                     or destination_rows[0].get('Source kind') != 'Machine record'
                     or str(destination_rows[0].get('Element name', '')).casefold() != target.char_no.casefold())):
            continue
        text_rows = [row for row in plan.review_rows
                     if row.get('Source kind') == 'Balloon text'
                     and row.get('Destination') == prefix + target.results_cell]
        if text_rows:
            if len(text_rows) != 1:
                continue
            row = text_rows[0]
            raw_rows = [entry for entry in plan.review_rows
                        if entry.get('Status') == 'ANNOTATION'
                        and entry.get('Source kind') == 'Balloon text'
                        and entry.get('Source annotation') == row.get('Source annotation')]
            trace_fields = ('Report', 'Report SHA256', 'Source annotation', 'Balloon label',
                            'PDF page', 'Visual lines', 'Source column', 'Source value')
            if not (row.get('Status') == 'TRANSFERRED_REVIEW_REQUIRED'
                    and len(raw_rows) == 1
                    and all(row.get(field) == raw_rows[0].get(field) for field in trace_fields)
                    and row.get('Char No.') == target.char_no
                    and row.get('Source column') == 'Balloon text'
                    and type(row.get('Source annotation')) is int and row['Source annotation'] > 0
                    and (row.get('Balloon label') == '#BUB_' + target.char_no
                         or _mapped_assignment(plan, target, row))
                    and row.get('Source value') == row.get('Value written') == plan.writes[target.results_cell]
                    and row.get('Report SHA256') == plan.metadata.get('report_sha256')
                    and row.get('Tooling destination') == prefix + target.tooling_cell
                    and not row.get('CMM line')
                    and target.tooling_cell not in plan.writes):
                continue
            # Report text establishes no tooling method: allow only this blank
            # Result, with a matching trace, and preserve all existing Tooling.
            allowed.add(target.results_cell)
            continue
        if target.tooling_present and target.existing_tooling.strip().casefold() != 'cmm':
            continue
        allowed.add(target.results_cell)
        if not target.tooling_present and plan.writes.get(target.tooling_cell) == 'CMM':
            allowed.add(target.tooling_cell)
    if (not plan.writes.keys() <= allowed
            or any(not isinstance(value, str) or not value.strip() for value in plan.writes.values())
            or any(value in {'PASS', 'N/A'} and cell not in group_allowed for cell, value in plan.writes.items())):
        raise ValueError('The draft plan contains a write outside a verified blank Result or Tooling cell')


def _serialize(root):
    return root.ownerDocument.toxml(encoding='UTF-8')


def _review_xml(plan, source_name):
    doc = minidom.getDOMImplementation().createDocument(_MAIN, 'worksheet', None)
    worksheet = doc.documentElement
    worksheet.setAttributeNS(_XMLNS, 'xmlns', _MAIN)
    cols = _add(worksheet, 'cols')
    for index, width in enumerate((24, 12, 32, 18, 60, 30, 12, 12, 14, 14, 18, 14, 52, 18, 28, 20, 12, 14, 24,
                                   18, 18, 18, 12, 12, 18, 18, 48, 36, 20, 16, 16, 32, 18, 16, 40, 18, 36,
                                   16, 16, 32, 16, 14, 18, 20, 20, 26, 22, 16, 16, 16, 45, 32, 16, 36,
                                   36, 22, 22, 22, 52), 1):
        col = _add(cols, 'col')
        col.setAttribute('min', str(index))
        col.setAttribute('max', str(index))
        col.setAttribute('width', str(width))
        col.setAttribute('customWidth', '1')
    data = _add(worksheet, 'sheetData')
    metadata = plan.metadata
    source_rows = [
        (_TEST_REVIEW_TITLE if metadata.get('test_only') == 'true' else _REVIEW_TITLE,),
        ((f'Source PDFs — {metadata["packet_reports"]}' if 'packet_reports' in metadata else
          f'Source PDF — {metadata.get("report", "")} | SHA-256 {metadata.get("report_sha256", "")}'),),
        (f'Source workbook — {source_name} | SHA-256 {metadata.get("workbook_sha256", "")}',),
        (f'Rule — {metadata.get("rule", "")}',),
        (f'Identity — {metadata.get("identity", "")}',),
        (f'{metadata.get("status", "DRAFT")} — {metadata.get("summary", "")}',),
        ((f"Coverage {metadata['coverage_status']} — {metadata['coverage_source_copied']}/{metadata['coverage_source_total']} source items copied; "
          f"{metadata['coverage_target_written']}/{metadata['coverage_target_total']} measurement targets newly written; "
          f"{metadata['coverage_target_existing']} existing populated, unverified. "
          + ('TEST ONLY — Quality confirmation PENDING.' if metadata.get('test_only') == 'true' else ''),)
         if metadata.get('coverage_status') else
         (('TEST ONLY — input-bound assumptions; A&M Quality confirmation is PENDING.',)
          if metadata.get('test_only') == 'true' else ())), _REVIEW_HEADERS,
    ]
    if 'packet_coverage' in metadata:
        coverage = metadata['packet_coverage']
        if metadata.get('test_only') == 'true':
            coverage += ' | TEST ONLY — A&M Quality confirmation pending.'
        source_rows[6] = (coverage,)
    audit = list(plan.review_rows)
    existing_messages = {str(entry.get('Reason', '')) for entry in audit}
    audit.extend({'Status': 'NOTE', 'Reason': message} for message in plan.messages if message not in existing_messages)
    source_rows.extend(tuple(entry.get(header, '') for header in _REVIEW_HEADERS) for entry in audit)
    if len(source_rows) > 1_048_576:
        raise ValueError('Draft review exceeds the Excel row limit')
    for row_no, values in enumerate(source_rows, 1):
        if not values:
            continue
        row = _add(data, 'row')
        row.setAttribute('r', str(row_no))
        for col, value in enumerate(values, 1):
            if value is not None and value != '':
                cell = _add(row, 'c')
                cell.setAttribute('r', _address((row_no, col)))
                _with_text(cell, str(value))
    return _serialize(worksheet)


def _unused(used, name):
    index = 1
    while name(index) in used:
        index += 1
    return name(index)


def _append_review(package):
    existing_names = {sheet.getAttribute('name').casefold() for sheet in package.sheet_nodes}
    name = _unused(existing_names, lambda index: 'cmm review' if index == 1 else f'cmm review {index}').title()
    paths = package.names | {part.lstrip('/').casefold() for part in package.types}
    path = _unused(paths, lambda index: f'xl/worksheets/sheet{index}.xml')
    rel_id = _unused(package.rel_ids, lambda index: f'rId{index}')
    sheet_ids = [int(sheet.getAttribute('sheetId')) for sheet in package.sheet_nodes]
    if len(set(sheet_ids)) != len(sheet_ids) or any(not 1 <= index < 4_294_967_295 for index in sheet_ids):
        raise ValueError('Invalid or exhausted XLSX sheet IDs')
    sheet = _add(package.worksheet_list, 'sheet')
    sheet.setAttribute('name', name.replace('Cmm', 'CMM'))
    name = sheet.getAttribute('name')
    sheet.setAttribute('sheetId', str(1 + max(sheet_ids, default=0)))
    sheet.setAttributeNS(_XMLNS, 'xmlns:r', _DOC_REL)
    sheet.setAttributeNS(_DOC_REL, 'r:id', rel_id)
    rel = _add(package.rels, 'Relationship')
    rel.setAttribute('Id', rel_id)
    rel.setAttribute('Type', f'{_DOC_REL}/worksheet')
    rel.setAttribute('Target', path.removeprefix('xl/'))
    override = _add(package.content_types, 'Override')
    override.setAttribute('PartName', '/' + path)
    override.setAttribute('ContentType', _WORKSHEET_TYPE)
    calc = _first(package.workbook, 'calcPr')
    if calc is None:
        following = {'oleSize', 'customWorkbookViews', 'pivotCaches', 'smartTagPr', 'smartTagTypes',
                     'webPublishing', 'fileRecoveryPr', 'webPublishObjects', 'extLst'}
        before = next((node for node in _elements(package.workbook) if node.localName in following), None)
        calc = _add(package.workbook, 'calcPr', before)
    calc.setAttribute('calcMode', 'auto')
    calc.setAttribute('fullCalcOnLoad', '1')
    calc.setAttribute('forceFullCalc', '1')
    return name, path


def _reopen(path, review_name, plan):
    with ZipFile(path) as archive:
        broken = archive.testzip()
        if broken:
            raise ValueError(f'Draft validation failed for package part {broken}')
        package = _Package(archive)
        review = package.sheets.get(review_name.casefold())
        if review is None or not _is_review(review):
            raise ValueError('Draft validation could not find the appended review worksheet')
        if plan.writes or plan.highlights:
            form = package.sheets[plan.sheet_name.casefold()]
            for address, value in plan.writes.items():
                point = _coordinate(address)
                if form.value(point) != value or form.cells[point].getAttribute('t') != 'inlineStr':
                    raise ValueError(f'Draft validation failed for destination {address}')
            if plan.highlights:
                _validate_highlights(package, form, plan.highlights)


def write_draft(input_path: Path, plan: DraftPlan, output_path: Path) -> Path:
    """Patch a package snapshot and publish only a validated, non-colliding draft."""
    input_path, output_path = Path(input_path), Path(output_path)
    packet = plan.packet_proof is not None
    if packet:
        from .packet_writer import (
            PacketWriteProof, packet_output_path, prepare_packet_crops, validate_packet_inputs,
            validate_packet_proof,
        )

        if type(plan.packet_proof) is not PacketWriteProof:
            raise ValueError('Invalid packet write proof')
        output_path = packet_output_path(output_path, getattr(plan.packet_proof.packet_plan, 'options', None))
    if output_path.suffix.casefold() != '.xlsx':
        raise ValueError('Draft output must use the .xlsx extension')
    if (output_path.resolve() == input_path.resolve() or os.path.lexists(output_path)):
        raise ValueError('Draft output must be a new path and cannot overwrite a file')
    source = _source_bytes(input_path)
    digest = sha256(source).hexdigest()
    expected = plan.metadata.get('workbook_sha256')
    if expected and expected != digest:
        raise ValueError('Workbook changed during transfer; no draft was published')
    if not packet:
        if ('packet_version' in plan.metadata
              or any('Source ID' in row or 'Target disposition' in row for row in plan.review_rows)):
            raise ValueError('Missing packet write proof')
        plan = replace(plan, metadata={**plan.metadata, 'workbook_sha256': digest})
    temporary = None
    crops = None
    published = False
    try:
        with ZipFile(BytesIO(source)) as original:
            package = _Package(original)
            form = _discover(package, digest, reporting_groups=packet)
            if packet:
                with TemporaryDirectory(prefix='am-cmm-proof-') as directory:
                    plan = validate_packet_proof(plan, form, evidence_dir=Path(directory))
                    crops = prepare_packet_crops(Path(directory), output_path, plan.packet_proof.packet_plan.sources)
            else:
                _validate_writes(plan, form)
            removed_parts = set()
            if packet and plan.writes:
                sheet = package.sheets[form.sheet_name.casefold()]
                removed_parts = _invalidate_replaced_formula_chain(package, original, sheet, plan.writes)
            review_name, review_path = _append_review(package)
            changes = {
                _WORKBOOK: _serialize(package.workbook),
                _RELATIONSHIPS: _serialize(package.rels),
                _CONTENT_TYPES: _serialize(package.content_types),
            }
            if plan.writes or plan.highlights:
                sheet = package.sheets[form.sheet_name.casefold()]
                _write_cells(sheet, plan.writes)
                _highlight_cells(package, sheet, plan.highlights)
                changes[sheet.path] = _serialize(sheet.root)
                if plan.highlights:
                    changes[package.styles_path] = _serialize(package.styles_root)
            review = _review_xml(plan, input_path.name)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(prefix='.cmm-draft-', suffix='.xlsx', dir=output_path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                with ZipFile(handle, 'w', compression=ZIP_DEFLATED) as draft:
                    draft.comment = original.comment
                    for info in original.infolist():
                        if info.filename in removed_parts:
                            continue
                        payload = changes[info.filename] if info.filename in changes else original.read(info)
                        draft.writestr(copy(info), payload)
                    draft.writestr(review_path, review)
        _reopen(temporary, review_name, plan)
        if sha256(_source_bytes(input_path)).hexdigest() != digest:
            raise ValueError('Workbook changed during transfer; no draft was published')
        if packet:
            validate_packet_inputs(plan.packet_proof, output_path)
        if crops is not None:
            crops.verify()
        # Publishing a hard link is atomic and refuses to replace a racing destination.
        try:
            os.link(temporary, output_path)
            published = True
        except FileExistsError as exc:
            raise ValueError('Draft output was created by another process') from exc
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError('Unreadable or unsupported XLSX package, including encrypted workbooks') from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if crops is not None and not published:
            crops.discard()
    return output_path
