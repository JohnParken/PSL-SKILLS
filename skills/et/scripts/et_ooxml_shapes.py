# SPDX-License-Identifier: MIT
"""Bounded extraction of saved spreadsheet DrawingML shape text."""

from tabular_drawing import table_rows, walk_shapes
from wps_biff8_headers import column_name
from wps_ooxml import split_tag

DRAW_NS = {
    'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
    'http://purl.oclc.org/ooxml/drawingml/spreadsheetDrawing',
}
TEXT_NS = {
    'http://schemas.openxmlformats.org/drawingml/2006/main',
    'http://purl.oclc.org/ooxml/drawingml/main',
}
MAX_TEXT_BOXES = 4096
MAX_TOTAL_TEXT_CHARS = 1024 * 1024
MAX_TEXT_BOX_CHARS = 32767
MAX_NAME_CHARS = 256
LINK_ELEMENTS = frozenset((
    'cellformula', 'fmla', 'formula', 'formulalink', 'formularef',
    'linkedcell', 'linkedformula', 'textlink',
))


def _is(node, name, namespaces):
    namespace, local = split_tag(node.tag)
    return namespace in namespaces and local == name


def _children(node, name, namespaces):
    return [child for child in node if _is(child, name, namespaces)]


def _identifier(shape):
    """Return bounded object id/name metadata from the shape's own properties."""
    properties = _children(shape, 'nvSpPr', DRAW_NS)
    if len(properties) != 1:
        return None, None
    names = _children(properties[0], 'cNvPr', DRAW_NS)
    if len(names) != 1:
        return None, None
    raw_id = names[0].get('id')
    object_id = None
    if isinstance(raw_id, str) and raw_id:
        if raw_id.isascii() and raw_id.isdigit() and len(raw_id) <= 18:
            object_id = int(raw_id)
        elif len(raw_id) <= 128:
            object_id = raw_id
    name = names[0].get('name')
    if not isinstance(name, str) or len(name) > MAX_NAME_CHARS:
        name = None
    return object_id, name


def _is_formula_linked(shape, body):
    """Reject shape-level cell/formula links before reading cached text."""
    for node in shape.iter():
        if node is body:
            continue
        _namespace, local = split_tag(node.tag)
        if local.lower() in LINK_ELEMENTS:
            return True
        for attribute in node.attrib:
            _attr_namespace, attr_name = split_tag(attribute)
            if attr_name.lower() in LINK_ELEMENTS:
                return True
    return False


class ShapeContent:
    """One package-wide object/text budget for referenced spreadsheet shapes."""

    def __init__(self, report):
        self.report = report
        self.objects = 0
        self.total_text = 0
        self.object_limit_reached = False
        self.total_limit_reached = False

    def _issue(self, code, sheet, part, message=None, **detail):
        self.report.add(code, message, sheet=sheet, part=part, **detail)

    def _anchor_cell(self, anchor, sheet, part):
        starts = _children(anchor, 'from', DRAW_NS)
        if len(starts) != 1:
            self._issue('drawing_text_anchor_not_resolved', sheet, part)
            return None
        values = {}
        for child in starts[0]:
            namespace, local = split_tag(child.tag)
            if namespace not in DRAW_NS or local not in ('row', 'col'):
                continue
            if local in values:
                self._issue('drawing_text_anchor_not_resolved', sheet, part)
                return None
            values[local] = child.text or ''
        row, column = values.get('row', ''), values.get('col', '')
        if (not row.isascii() or not row.isdigit() or len(row) > 7
                or not column.isascii() or not column.isdigit() or len(column) > 5):
            self._issue('drawing_text_anchor_not_resolved', sheet, part)
            return None
        row_number, column_number = int(row), int(column)
        if row_number >= 1048576 or column_number >= 16384:
            self._issue('drawing_text_anchor_not_resolved', sheet, part)
            return None
        return column_name(column_number + 1) + str(row_number + 1)

    def _append(self, value, chunks, state):
        if not value:
            return
        box_remaining = MAX_TEXT_BOX_CHARS - state['box_chars']
        kept = min(len(value), max(0, box_remaining))
        if kept:
            chunks.append(value[:kept])
            state['box_chars'] += kept
        if len(value) > box_remaining:
            state['text_truncated'] = True
            state['box_overflow'] = True
            state['overflow_nonspace'] = state['overflow_nonspace'] or bool(value[kept:].strip())
            state['stop'] = True

    def _run_text(self, run, chunks, state, sheet, part, object_id):
        for child in run:
            if _is(child, 'rPr', TEXT_NS):
                continue
            if _is(child, 't', TEXT_NS):
                self._append(child.text or '', chunks, state)
                if state['stop']:
                    return
            else:
                self._issue('drawing_text_element_not_interpreted', sheet, part,
                            object_id=object_id, element=split_tag(child.tag)[1][:80])

    def _paragraph(self, paragraph, chunks, state, sheet, part, object_id):
        if paragraph.text and paragraph.text.strip():
            self._issue('drawing_text_raw_content_not_interpreted', sheet, part,
                        object_id=object_id)
        for child in paragraph:
            if _is(child, 'pPr', TEXT_NS) or _is(child, 'endParaRPr', TEXT_NS):
                continue
            if _is(child, 'r', TEXT_NS):
                self._run_text(child, chunks, state, sheet, part, object_id)
            elif _is(child, 'br', TEXT_NS):
                self._append('\n', chunks, state)
                for item in child:
                    if not _is(item, 'rPr', TEXT_NS):
                        self._issue('drawing_text_element_not_interpreted', sheet, part,
                                    object_id=object_id,
                                    element=split_tag(item.tag)[1][:80])
            elif _is(child, 'tab', TEXT_NS):
                self._append('\t', chunks, state)
            elif _is(child, 'fld', TEXT_NS):
                self._issue('drawing_text_field_not_read', sheet, part,
                            object_id=object_id,
                            message='DrawingML field text may contain linked or computed content')
            else:
                self._issue('drawing_text_element_not_interpreted', sheet, part,
                            object_id=object_id, element=split_tag(child.tag)[1][:80])
            if state['stop']:
                return
            if child.tail and child.tail.strip():
                self._issue('drawing_text_raw_content_not_interpreted', sheet, part,
                            object_id=object_id)

    def _body_text(self, body, sheet, part, object_id):
        paragraphs = _children(body, 'p', TEXT_NS)
        chunks = []
        state = {
            'box_chars': 0,
            'stop': False,
            'text_truncated': False,
            'box_overflow': False,
            'overflow_nonspace': False,
        }
        paragraph_count = 0
        for child in body:
            if _is(child, 'bodyPr', TEXT_NS) or _is(child, 'lstStyle', TEXT_NS):
                continue
            if not _is(child, 'p', TEXT_NS):
                self._issue('drawing_text_element_not_interpreted', sheet, part,
                            object_id=object_id, element=split_tag(child.tag)[1][:80])
                continue
            if paragraph_count:
                self._append('\n', chunks, state)
            paragraph_count += 1
            self._paragraph(child, chunks, state, sheet, part, object_id)
            if state['stop']:
                break
        if not paragraphs and len(body):
            self._issue('drawing_text_body_not_interpreted', sheet, part,
                        object_id=object_id)
        return ''.join(chunks), state

    def anchor(self, anchor, part, sheet):
        """Extract supported xdr:sp text within one already-loaded drawing anchor."""
        results = []
        if self.object_limit_reached or self.total_limit_reached:
            return results
        cell = None
        anchor_checked = False
        def issue(code):
            self._issue(code, sheet, part)

        for shape, hidden, groups in walk_shapes(anchor, DRAW_NS, issue):
            if _is(shape, 'graphicFrame', DRAW_NS):
                for number, text in table_rows(shape, TEXT_NS, issue):
                    if hidden:
                        issue('hidden_drawing_text_omitted')
                        break
                    if not anchor_checked:
                        cell = self._anchor_cell(anchor, sheet, part)
                        anchor_checked = True
                    self.objects += 1
                    if self.objects > MAX_TEXT_BOXES or self.total_text + len(text) > MAX_TOTAL_TEXT_CHARS:
                        self.total_limit_reached = True
                        issue('drawing_table_limit')
                        return results
                    item = dict(shape_table_row=number, text=text[:MAX_TEXT_BOX_CHARS], source={'part': part})
                    self.total_text += len(item['text'])
                    if len(text) > MAX_TEXT_BOX_CHARS:
                        item['text_truncated'] = True
                        issue('drawing_table_limit')
                    if groups:
                        item['group_path'] = list(groups)
                    if cell:
                        item['anchor_cell'] = cell
                    results.append(item)
                continue
            if not _is(shape, 'sp', DRAW_NS):
                continue
            bodies = _children(shape, 'txBody', DRAW_NS)
            if not bodies:
                continue
            self.objects += 1
            if self.objects > MAX_TEXT_BOXES:
                self.object_limit_reached = True
                self._issue('drawing_text_object_limit_reached', sheet, part,
                            limit=MAX_TEXT_BOXES, kept=MAX_TEXT_BOXES)
                break
            object_id, name = _identifier(shape)
            if hidden:
                self._issue('hidden_drawing_text_omitted', sheet, part,
                            object_id=object_id)
                continue
            if _is_formula_linked(shape, bodies[0]):
                self._issue('drawing_text_formula_link_not_read', sheet, part,
                            object_id=object_id)
                continue
            if not anchor_checked:
                cell = self._anchor_cell(anchor, sheet, part)
                anchor_checked = True
            if len(bodies) > 1:
                self._issue('drawing_text_duplicate_body_not_read', sheet, part,
                            object_id=object_id, count=len(bodies))
            text, state = self._body_text(bodies[0], sheet, part, object_id)
            if state['box_overflow'] and (text.strip() or state['overflow_nonspace']):
                self._issue('drawing_text_box_length_limit_reached', sheet, part,
                            object_id=object_id, limit=MAX_TEXT_BOX_CHARS,
                            kept_chars=state['box_chars'])
            if not text.strip():
                continue
            total_remaining = MAX_TOTAL_TEXT_CHARS - self.total_text
            if len(text) > total_remaining:
                text = text[:max(0, total_remaining)]
                state['text_truncated'] = True
                self._issue('drawing_text_total_limit_reached', sheet, part,
                            object_id=object_id, limit=MAX_TOTAL_TEXT_CHARS,
                            kept_total=self.total_text + len(text))
                self.total_limit_reached = True
            if not text.strip():
                break
            self.total_text += len(text)
            item = {'text': text, 'source': {'part': part}}
            if groups:
                item['group_path'] = list(groups)
            if state['text_truncated']:
                item['text_truncated'] = True
            if object_id is not None:
                item['source']['object_id'] = object_id
            if name is not None:
                item['name'] = name
            if cell is not None:
                item['anchor_cell'] = cell
            results.append(item)
            if self.total_limit_reached:
                break
        return results
