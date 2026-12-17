#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bounded, read-only OOXML worksheet chart & drawing textbox extractor for tll-xlsx.

Traverses only worksheet -> drawing (-> chart) internal relationships in one pass.
Orphan parts are ignored, external targets are never followed, hidden chart/shape
objects are omitted with diagnostics, and sparse/missing chart caches are never
zero-filled or recalculated.
"""
from decimal import Decimal, InvalidOperation
import posixpath

from tabular_drawing import chart_references, multi_category, table_rows, walk_shapes
from xlsx_xml import parse_xml

MAIN_NS = {
    'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
    'http://purl.oclc.org/ooxml/spreadsheetml/main',
}
CHART_NS = frozenset({
    'http://schemas.openxmlformats.org/drawingml/2006/chart',
    'http://purl.oclc.org/ooxml/drawingml/chart',
})
DRAW_NS = {
    'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
    'http://purl.oclc.org/ooxml/drawingml/spreadsheetDrawing',
}
TEXT_NS = {
    'http://schemas.openxmlformats.org/drawingml/2006/main',
    'http://purl.oclc.org/ooxml/drawingml/main',
}
REL_NS = {
    'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'http://purl.oclc.org/ooxml/officeDocument/relationships',
}
PKG_REL_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
MC_NS = 'http://schemas.openxmlformats.org/markup-compatibility/2006'
SUPPORTED_MC_REQUIRE_URIS = {'http://schemas.microsoft.com/office/drawing/2010/main'}
SAVED_WORKBOOK_ERRORS = {
    '#NULL!', '#DIV/0!', '#VALUE!', '#REF!', '#NAME?', '#NUM!', '#N/A',
    '#GETTING_DATA', '#SPILL!', '#CALC!', '#FIELD!', '#BLOCKED!',
    '#UNKNOWN!', '#CONNECT!',
}

MAX_CHARTS = 256
MAX_SHAPES = 512
MAX_POINTS = 100000
MAX_RECORDS = 100000
MAX_TEXT = 2 * 1024 * 1024


def _split_tag(tag):
    if isinstance(tag, str) and tag.startswith('{') and '}' in tag:
        ns, local = tag[1:].split('}', 1)
        return ns, local
    return '', str(tag)


def _is_tag(node, local_name, namespaces=CHART_NS):
    ns, local = _split_tag(node.tag)
    return local == local_name and ns in namespaces


def _children(node, local_name, namespaces=CHART_NS):
    return [child for child in node if _is_tag(child, local_name, namespaces)]


def _rel_id(node):
    for ns in REL_NS:
        value = node.get('{' + ns + '}id')
        if value is not None:
            return value
    return None


def _rels_path(part_path):
    dirname, basename = posixpath.split(part_path)
    return posixpath.join(dirname, '_rels', basename + '.rels') if dirname else '_rels/' + basename + '.rels'


def _resolve_target(base_part, target):
    if not target or '\\' in target:
        return None
    joined = target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(base_part), target)
    normalized = posixpath.normpath(joined)
    if normalized.startswith('../') or normalized in ('', '.', '..'):
        return None
    return normalized


def _column_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _anchor_cell(anchor):
    starts = [n for n in anchor if _is_tag(n, 'from', DRAW_NS)]
    if not starts:
        return None
    coords = {
        _split_tag(n.tag)[1]: (n.text or '')
        for n in starts[0]
        if _split_tag(n.tag)[0] in DRAW_NS
    }
    row_str = coords.get('row', '')
    col_str = coords.get('col', '')
    if (row_str.isascii() and col_str.isascii()
            and row_str.isdigit() and col_str.isdigit()
            and len(row_str) <= 7 and len(col_str) <= 5
            and int(row_str) < 1048576 and int(col_str) < 16384):
        return _column_name(int(col_str) + 1) + str(int(row_str) + 1)
    return None


def _namespace_context(element):
    """Return in-scope namespace declarations for a minidom element."""
    context = {}
    node = element
    while node is not None and node.nodeType == node.ELEMENT_NODE:
        attributes = node.attributes
        for index in range(attributes.length):
            attribute = attributes.item(index)
            if attribute.name == 'xmlns':
                context.setdefault('', attribute.value)
            elif attribute.name.startswith('xmlns:'):
                context.setdefault(attribute.name.split(':', 1)[1], attribute.value)
        node = node.parentNode
    return context


def _drawing_choice_scopes(raw):
    """Read in-scope namespace bindings for drawing mc:Choice Requires tokens."""
    document = parse_xml(raw, dom=True)
    scopes = []
    for wrapper in document.documentElement.childNodes:
        if (wrapper.nodeType != wrapper.ELEMENT_NODE or wrapper.namespaceURI != MC_NS
                or wrapper.localName != 'AlternateContent'):
            continue
        scopes.append([
            _namespace_context(choice)
            for choice in wrapper.childNodes
            if choice.nodeType == choice.ELEMENT_NODE
            and choice.namespaceURI == MC_NS
            and choice.localName == 'Choice'
        ])
    return scopes


class _DrawingExtractor:
    """Package-wide bounded chart & textbox extractor shared across worksheets."""

    def __init__(self, parts, issues):
        self.parts = parts
        self.issues = issues
        self.charts = 0
        self.shapes = 0
        self.points = 0
        self.records = 0
        self.text = 0

    def _add_issue(self, code, sheet, message=None, **extra):
        entry = {'code': code, 'sheet': sheet}
        if message:
            entry['message'] = message
        entry.update(extra)
        self.issues.append(entry)

    def _allocate(self):
        self.records += 1
        if self.records > MAX_RECORDS:
            raise ValueError('Drawing/chart content record limit exceeded')

    def _text(self, value):
        text = value or ''
        self.text += len(text)
        if self.text > MAX_TEXT:
            raise ValueError('Drawing/chart text limit exceeded')
        return text

    def _check_duplicates(self, items, field, sheet):
        if len(items) > 1:
            self._add_issue(
                'chart_duplicate_content_field',
                sheet,
                'Repeated chart content field: first retained, later fields omitted',
                field=field,
            )
        return items

    def _load_xml(self, part_path, sheet):
        raw = self.parts.get(part_path)
        if raw is None:
            self._add_issue('drawing_part_missing', sheet, 'Referenced chart or drawing part is missing')
            return None
        try:
            return parse_xml(raw)
        except ValueError as exc:
            message = str(exc)
            if 'DTD/entity' in message or 'limit' in message.lower():
                raise
            self._add_issue('drawing_content_not_read', sheet, message[:160])
            return None

    def _load_rels(self, part_path, sheet):
        rels_member = _rels_path(part_path)
        raw = self.parts.get(rels_member)
        if raw is None:
            return {}
        root = self._load_xml(rels_member, sheet)
        if root is None:
            return {}
        relations = {}
        for rel in root:
            ns, local = _split_tag(rel.tag)
            if local != 'Relationship' or ns not in (PKG_REL_NS, ''):
                continue
            rid = rel.get('Id')
            rel_type = rel.get('Type', '')
            target = rel.get('Target', '')
            external = rel.get('TargetMode') == 'External'
            if not rid:
                continue
            kind = rel_type.rsplit('/', 1)[-1] if '/' in rel_type else rel_type
            resolved = None if external else _resolve_target(part_path, target)
            relations[rid] = {'kind': kind, 'external': external, 'path': resolved}
        return relations

    def _relation_path(self, relation, expected_kind, sheet):
        if (not relation or relation.get('kind') != expected_kind
                or relation.get('external') or not relation.get('path')):
            self._add_issue(
                'chart_relationship_not_followed',
                sheet,
                'Missing, unsupported or external chart/drawing target',
            )
            return None
        return relation['path']

    def _cached(self, node, sheet):
        self._allocate()
        output = {}
        refs = [item for item in node.iter() if _is_tag(item, 'f')]
        self._check_duplicates(refs, 'source_reference', sheet)
        if refs:
            output['source_reference'] = self._text(refs[0].text)
        categories, used = multi_category(node, CHART_NS, self._text, MAX_POINTS-self.points, lambda code: self._add_issue(code, sheet))
        if categories:
            self.points += used
            output.update(categories)
            return output
        caches = [
            item for item in node.iter()
            if _split_tag(item.tag)[0] in CHART_NS
            and _split_tag(item.tag)[1] in ('strCache', 'numCache', 'strLit', 'numLit')
        ]
        if not caches:
            output['cache_status'] = 'missing'
            self._add_issue(
                'chart_cache_missing',
                sheet,
                'Chart source is not evaluated; saved points unavailable',
            )
            return output
        if len(caches) != 1:
            output['cache_status'] = 'unsupported'
            self._add_issue('chart_cache_structure_unsupported', sheet)
            return output
        cache = caches[0]
        cache_tag = _split_tag(cache.tag)[1]
        output['type'] = 'number' if cache_tag.startswith('num') else 'text'
        output['cache_status'] = 'unverified_saved_cache' if refs else 'saved_literal'
        output['points'] = []
        formats = self._check_duplicates(_children(cache, 'formatCode'), 'formatCode', sheet)
        if formats:
            output['format_code'] = self._text(formats[0].text)
        count_nodes = self._check_duplicates(_children(cache, 'ptCount'), 'ptCount', sheet)
        raw_count = count_nodes[0].get('val') if count_nodes else None
        declared = (
            int(raw_count)
            if raw_count and raw_count.isascii() and raw_count.isdigit() and len(raw_count) <= 8
            else None
        )
        if declared is not None:
            output['declared_count'] = declared
        seen = set()
        for point in _children(cache, 'pt'):
            raw_idx = point.get('idx', '')
            values = _children(point, 'v')
            if (not raw_idx.isascii() or not raw_idx.isdigit() or len(raw_idx) > 8
                    or int(raw_idx) in seen or len(values) != 1):
                output['cache_status'] = 'incomplete'
                self._add_issue('chart_point_not_read', sheet)
                continue
            index = int(raw_idx)
            seen.add(index)
            self.points += 1
            if self.points > MAX_POINTS:
                raise ValueError('Chart point limit exceeded')
            value = self._text(values[0].text)
            point_entry = {'index': index, 'value': value}
            if output['type'] == 'number':
                if value in SAVED_WORKBOOK_ERRORS:
                    point_entry['numeric_status'] = 'saved_error'
                else:
                    try:
                        valid_num = len(value) <= 1024 and Decimal(value).is_finite()
                    except InvalidOperation:
                        valid_num = False
                    if not valid_num:
                        point_entry['numeric_status'] = 'invalid_saved_number'
                        output['cache_status'] = 'incomplete'
                        self._add_issue('chart_numeric_point_invalid', sheet)
            output['points'].append(point_entry)
        if declared is not None and (len(seen) != declared or any(idx >= declared for idx in seen)):
            output['cache_status'] = 'incomplete'
            self._add_issue(
                'chart_cache_incomplete',
                sheet,
                'Saved chart points are sparse or differ from declared count',
            )
        return output

    def _label(self, node, sheet):
        self._allocate()
        runs = [item for item in node.iter() if _is_tag(item, 't', TEXT_NS)]
        if runs:
            return {'text': self._text(''.join(item.text or '' for item in runs))}
        direct = self._check_duplicates(_children(node, 'v'), 'label_value', sheet)
        if direct:
            return {'text': self._text(direct[0].text)}
        if any(_is_tag(item, 'strRef') for item in node.iter()):
            return self._cached(node, sheet)
        return {}

    def _parse_chart(self, chart_path, sheet):
        self.charts += 1
        if self.charts > MAX_CHARTS:
            raise ValueError('Chart count limit exceeded')
        root = self._load_xml(chart_path, sheet)
        if root is None:
            return {'status': 'not_read'}
        if not _is_tag(root, 'chartSpace'):
            self._add_issue('chart_format_not_supported', sheet)
            return {'status': 'unsupported'}
        result = {'status': 'saved_content_subset', 'series': [], 'cache_freshness': 'unverified'}
        chart_nodes = _children(root, 'chart')
        if len(chart_nodes) != 1:
            self._add_issue('chart_structure_not_read', sheet)
            return {'status': 'not_read'}
        chart = chart_nodes[0]
        titles = self._check_duplicates(_children(chart, 'title'), 'title', sheet)
        if titles:
            result['title'] = self._label(titles[0], sheet)
        result['types'] = []
        result['axis_titles'] = []
        for plot in _children(chart, 'plotArea'):
            for group in plot:
                self._allocate()
                ns, kind = _split_tag(group.tag)
                if ns not in CHART_NS:
                    self._add_issue('chart_extension_not_read', sheet)
                    continue
                if kind.endswith('Ax'):
                    for axis_title in _children(group, 'title'):
                        result['axis_titles'].append(self._label(axis_title, sheet))
                if not kind.endswith('Chart'):
                    continue
                result['types'].append(kind)
                for series in _children(group, 'ser'):
                    self._allocate()
                    item = {}
                    names = self._check_duplicates(_children(series, 'tx'), 'series_name', sheet)
                    if names:
                        item['name'] = self._label(names[0], sheet)
                    for key in ('cat', 'val', 'xVal', 'yVal', 'bubbleSize'):
                        data = self._check_duplicates(_children(series, key), key, sheet)
                        if data:
                            item[key] = self._cached(data[0], sheet)
                    result['series'].append(item)
        if not result['types']:
            self._add_issue('chart_type_not_read', sheet)
        return result

    def _extract_shapes_in_anchor(self, anchor, anchor_ref, sheet, textboxes):
        """Extract visible shape/textbox text (<xdr:sp> with <xdr:txBody>) inside a drawing anchor."""
        def issue(code):
            self._add_issue(code, sheet)

        for node, hidden, groups in walk_shapes(anchor, DRAW_NS, issue):
            if _is_tag(node, 'graphicFrame', DRAW_NS):
                for number, text in table_rows(node, TEXT_NS, issue):
                    if hidden:
                        issue('hidden_shape_omitted')
                        break
                    self.shapes += 1
                    if self.shapes > MAX_SHAPES:
                        raise ValueError('Drawing shape/textbox count limit exceeded')
                    self._allocate()
                    entry = dict(position=len(textboxes)+1, text=self._text(text), shape_table_row=number)
                    if groups:
                        entry['group_path'] = list(groups)
                    if anchor_ref:
                        entry['anchor_cell'] = anchor_ref
                    textboxes.append(entry)
                continue
            if not _is_tag(node, 'sp', DRAW_NS):
                continue
            cnv = next((c for c in node.iter() if _is_tag(c, 'cNvPr', DRAW_NS)), None)
            if hidden:
                self._add_issue('hidden_shape_omitted', sheet)
                continue
            tx_bodies = [child for child in node if _is_tag(child, 'txBody', DRAW_NS)]
            if not tx_bodies:
                continue
            paragraphs = []
            for para in _children(tx_bodies[0], 'p', TEXT_NS):
                runs = []
                for child in para.iter():
                    if _is_tag(child, 't', TEXT_NS):
                        runs.append(child.text or '')
                    elif _is_tag(child, 'br', TEXT_NS):
                        runs.append('\n')
                    elif _is_tag(child, 'tab', TEXT_NS):
                        runs.append('\t')
                paragraphs.append(''.join(runs))
            joined = '\n'.join(paragraphs)
            if not joined.strip():
                continue
            self.shapes += 1
            if self.shapes > MAX_SHAPES:
                raise ValueError('Drawing shape/textbox count limit exceeded')
            self._allocate()
            entry = {
                'position': len(textboxes) + 1,
                'text': self._text(joined),
            }
            if cnv is not None and cnv.get('name'):
                entry['name'] = cnv.get('name')[:120]
            if anchor_ref:
                entry['anchor_cell'] = anchor_ref
            if groups:
                entry['group_path'] = list(groups)
            textboxes.append(entry)

    def _extract_images_in_anchor(self, anchor, anchor_ref, sheet, images):
        """Extract visible embedded image metadata (<xdr:pic>) without dumping binary blobs."""
        for node, hidden, _ in walk_shapes(anchor, DRAW_NS, lambda code: self._add_issue(code, sheet)):
            if not _is_tag(node, 'pic', DRAW_NS):
                continue
            cnv = next((c for c in node.iter() if _is_tag(c, 'cNvPr', DRAW_NS)), None)
            if hidden:
                self._add_issue('hidden_image_omitted', sheet)
                continue
            entry = {'position': len(images) + 1}
            if anchor_ref:
                entry['anchor_cell'] = anchor_ref
            if cnv is not None:
                if cnv.get('name'):
                    entry['name'] = cnv.get('name')[:120]
                if cnv.get('descr'):
                    entry['description'] = cnv.get('descr')[:256]
            images.append(entry)

    def _alternate_content_anchors(self, wrapper, sheet, choice_scopes=()):
        """Select one supported MCE branch and return its normal drawing anchors."""
        self._allocate()
        choices = []
        fallbacks = []
        malformed = False
        for child in wrapper:
            ns, local = _split_tag(child.tag)
            if ns != MC_NS:
                malformed = True
            elif local == 'Choice':
                choices.append(child)
            elif local == 'Fallback':
                fallbacks.append(child)
            else:
                malformed = True

        if len(fallbacks) > 1:
            malformed = True
        selected = None
        saw_unknown_choice = False
        if len(choices) != len(choice_scopes):
            malformed = True
        for index, choice in enumerate(choices):
            prefixes = (choice.get('Requires') or '').split()
            namespace_scope = choice_scopes[index] if index < len(choice_scopes) else {}
            if prefixes and all(
                namespace_scope.get(prefix) in SUPPORTED_MC_REQUIRE_URIS
                for prefix in prefixes
            ):
                selected = choice
                break
            saw_unknown_choice = True

        if selected is None and fallbacks:
            selected = fallbacks[0]
        issue_needed = malformed or (
            saw_unknown_choice and selected is not None
            and _split_tag(selected.tag)[1] == 'Fallback'
        )
        if selected is None:
            self._add_issue('chart_alternate_content_not_read', sheet)
            return []

        anchors = []
        for child in selected:
            ns, local = _split_tag(child.tag)
            if ns in DRAW_NS and local in ('twoCellAnchor', 'oneCellAnchor', 'absoluteAnchor'):
                anchors.append(child)
            else:
                issue_needed = True
        if not anchors:
            issue_needed = True
        if issue_needed:
            self._add_issue('chart_alternate_content_not_read', sheet)
        return anchors

    def extract_sheet(self, sheet_name, sheet_part):
        root = self._load_xml(sheet_part, sheet_name)
        if root is None:
            return [], [], []
        sheet_rels = self._load_rels(sheet_part, sheet_name)
        charts = []
        textboxes = []
        images = []
        for node in root:
            if not _is_tag(node, 'drawing', MAIN_NS):
                continue
            drawing_path = self._relation_path(sheet_rels.get(_rel_id(node)), 'drawing', sheet_name)
            if not drawing_path:
                continue
            drawing = self._load_xml(drawing_path, sheet_name)
            if drawing is None:
                continue
            if not _is_tag(drawing, 'wsDr', DRAW_NS):
                self._add_issue('chart_drawing_not_read', sheet_name)
                continue
            drawing_rels = self._load_rels(drawing_path, sheet_name)
            choice_scopes_by_wrapper = None
            alternate_index = 0
            anchors = []
            for node in drawing:
                ns, local = _split_tag(node.tag)
                if ns in DRAW_NS and local in ('twoCellAnchor', 'oneCellAnchor', 'absoluteAnchor'):
                    anchors.append(node)
                elif ns == MC_NS and local == 'AlternateContent':
                    if choice_scopes_by_wrapper is None:
                        choice_scopes_by_wrapper = _drawing_choice_scopes(self.parts[drawing_path])
                    scopes = (
                        choice_scopes_by_wrapper[alternate_index]
                        if alternate_index < len(choice_scopes_by_wrapper) else ()
                    )
                    anchors.extend(self._alternate_content_anchors(node, sheet_name, scopes))
                    alternate_index += 1
                else:
                    self._add_issue('chart_anchor_not_read', sheet_name)

            for anchor in anchors:
                anchor_ref = _anchor_cell(anchor)
                self._extract_shapes_in_anchor(anchor, anchor_ref, sheet_name, textboxes)
                self._extract_images_in_anchor(anchor, anchor_ref, sheet_name, images)
                for ref, hidden, groups in chart_references(anchor, DRAW_NS, CHART_NS, lambda code: self._add_issue(code, sheet_name)):
                    if hidden:
                        self._add_issue('hidden_chart_omitted', sheet_name)
                        continue
                    chart_path = self._relation_path(drawing_rels.get(_rel_id(ref)), 'chart', sheet_name)
                    if not chart_path:
                        continue
                    entry = self._parse_chart(chart_path, sheet_name)
                    if groups:
                        entry['group_path'] = list(groups)
                    entry['position'] = len(charts) + 1
                    if anchor_ref:
                        entry['anchor_cell'] = anchor_ref
                    charts.append(entry)
        return charts, textboxes, images


def extract_workbook_drawings_all(book):
    """Extract referenced visible charts, drawing textboxes, and embedded image metadata."""
    issues = []
    extractor = _DrawingExtractor(book.parts, issues)
    charts_by_sheet = {}
    textboxes_by_sheet = {}
    images_by_sheet = {}
    for sheet_name, sheet_part in book.sheets.items():
        charts, textboxes, images = extractor.extract_sheet(sheet_name, sheet_part)
        charts_by_sheet[sheet_name] = charts
        textboxes_by_sheet[sheet_name] = textboxes
        images_by_sheet[sheet_name] = images
    return charts_by_sheet, textboxes_by_sheet, images_by_sheet, issues


def extract_workbook_drawings(book):
    """Extract referenced visible charts and drawing textboxes per worksheet."""
    charts_by_sheet, textboxes_by_sheet, _, issues = extract_workbook_drawings_all(book)
    return charts_by_sheet, textboxes_by_sheet, issues


def extract_workbook_charts(book):
    """Backward-compatible wrapper returning (charts_by_sheet, issues)."""
    charts_by_sheet, _, issues = extract_workbook_drawings(book)
    return charts_by_sheet, issues
