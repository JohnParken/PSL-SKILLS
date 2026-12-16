# SPDX-License-Identifier: MIT
"""Protect the original workbook layout before publishing a native edit."""
from types import SimpleNamespace

from stdlib_xlsx import NS, address, relation_target, xml
from xlsx_content_guard import ContentError
from xlsx_tabular import column_name

STYLES = 'xl/styles.xml'
DATA = NS + 'sheetData'
ROW = NS + 'row'
CELL = NS + 'c'


class FormatError(ContentError):
    """A workbook failed the pre-publication comparison with its input snapshot."""

    def __init__(self, message):
        super().__init__('format_mismatch', message)
        self.receipt.update(format_preservation={'required': True, 'verified': False},
                            recovery_action='inspect_original_format')


def _signature(node):
    return node.tag, node.attrib, node.text, tuple(_signature(child) for child in node)


def _layout(root):
    # The used-range cache can legitimately be removed by an edit.
    return root.attrib, [_signature(node) for node in root if node.tag not in (DATA, NS + 'dimension')]


def _reject(condition, message):
    if condition:
        raise FormatError(message)


def _new_cells(book, sheets):
    return [(item['name'], ref.upper()) for item in sheets if item['name'] in book.cells
            for ref, entry in item['cells'].items() if ref.upper() not in book.cells[item['name']] and 'style' not in entry]


def _extensions(book, missing):
    """Only infer a left neighbour for a new contiguous column, never over an existing template cell."""
    edges = {}
    for sheet in {sheet for sheet, _ in missing}:
        edges[sheet] = max((address(ref)[1] for ref in book.cells[sheet]), default=0)
    keys = set(missing)
    for sheet, ref in missing:
        row, col = address(ref)
        if col != edges[sheet] + 1 or col == 1:
            continue
        letter = column_name(col)
        if not any((sheet, letter + str(i)) in keys for i in (row - 1, row + 1)):
            continue
        neighbour = book.cells[sheet].get(column_name(col - 1) + str(row))
        if neighbour and neighbour['style'] != '0':
            yield (sheet, ref), int(neighbour['style'])


def prepare_patch(book, sheets):
    """Record explicit style changes and resolve new cells against pre-edit defaults."""
    from tl_openpyxl_write import inherited_number_format_bases
    missing = _new_cells(book, sheets)
    defaults = inherited_number_format_bases(book, missing)
    adjacent = dict(_extensions(book, missing)) if getattr(book, 'extend_columns', False) else {}
    xfs = None
    if adjacent:
        xfs = xml(book.parts[STYLES]).find(NS + 'cellXfs')
    for item in sheets:
        name = item['name']
        if name not in book.cells:
            continue
        for raw_ref, value in list(item['cells'].items()):
            ref = raw_ref.upper()
            key = name, ref
            entry = dict(value)
            item['cells'][raw_ref] = entry
            if 'style' not in entry and (defaults.get(key) or key in adjacent):
                base = defaults.get(key) or adjacent[key]
                entry['style'] = base
                book.inherited_cells.add(key)
                if not defaults.get(key) and 'number_format' not in entry:
                    _reject(xfs is None or not 0 <= base < len(xfs), 'Invalid neighbouring style at ' + ref)
                    # A calculated amount must not silently acquire a date/percentage/text mask.
                    if xfs[base].get('numFmtId', '0') != '0':
                        entry['number_format'] = 'General'
            if 'style' in entry:
                book.requested_styles[key] = entry['style']
                book.requested_formats.pop(key, None)
            if 'number_format' in entry:
                book.requested_formats[key] = entry['number_format']


def _style_tables(book, candidate):
    before = book.original_parts
    if not book.requested_formats:
        _reject(before.get(STYLES) != candidate.parts.get(STYLES), 'Unexpected workbook style definition change')
        return
    from tl_openpyxl_write import verify_cell_number_formats
    # Only the number-format fields of the authorized base style may change.
    bases = {sheet: {} for sheet in book.original_sheets}
    for sheet, ref in book.requested_formats:
        style = book.requested_styles.get((sheet, ref))
        if style is None:
            style = book.content_before[sheet].get(ref, {}).get('style', '0')
        bases[sheet][ref] = {'style': str(style)}
    original = SimpleNamespace(parts=before, cells=bases, sheets=book.original_sheets)
    try:
        verify_cell_number_formats(original, candidate, book.requested_formats)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise FormatError('Number format or original style definitions changed unexpectedly') from exc


def _row_attributes(root, mapping):
    attributes = {}
    for row in root.findall(DATA + '/' + ROW):
        number = int(row.get('r', '0'))
        dest = mapping.get(number, number)
        if dest is None:
            continue
        attrs = {key: value for key, value in row.attrib.items() if key not in ('r', 'spans')}
        if attrs:
            attributes[dest] = attrs
    return attributes


def _rich_text(cell, shared):
    if cell.get('t') == 's':
        index = cell.findtext(NS + 'v')
        if index is not None and int(index) in shared:
            return 'shared', index
    inline = cell.find(NS + 'is')
    if inline is not None and inline.find(NS + 'r') is not None:
        return 'inline', _signature(inline)
    return None


def _check_sheet(book, candidate, sheet, part, shared):
    mapped_sheet, mapping = getattr(book, 'format_rows', (None, {}))
    if mapped_sheet != sheet:
        mapping = {}
    if not mapping and candidate.parts[part] == book.original_parts[part] and sheet not in getattr(book, 'content_targets', {}):
        # A byte-identical worksheet needs no second XML tree. Style tables are checked separately.
        return len(candidate.cells[sheet])
    before = xml(book.original_parts[part])
    after = xml(candidate.parts[part])
    _reject(_layout(before) != _layout(after), 'Worksheet layout changed: ' + sheet)
    _reject(_row_attributes(before, mapping) != _row_attributes(after, {}), 'Row layout changed: ' + sheet)
    styles = {}
    rich = {}
    for cell in before.iterfind(DATA + '/' + ROW + '/' + CELL):
        ref = cell.get('r').upper()
        row = address(ref)[0]
        dest = mapping.get(row, row)
        if dest is None:
            continue
        target = ref.rstrip('0123456789') + str(dest)
        styles[target] = cell.get('s')
        text = _rich_text(cell, shared)
        if text is not None:
            rich[target] = text
    count = len(styles)
    for cell in after.iterfind(DATA + '/' + ROW + '/' + CELL):
        ref = cell.get('r').upper()
        key = sheet, ref
        expected = styles.pop(ref, None)
        if key in book.requested_styles:
            expected = str(book.requested_styles[key])
        if key not in book.requested_formats:
            _reject(cell.get('s') != expected, 'Cell style changed: ' + sheet + '!' + ref)
        if ref in rich:
            _reject(rich[ref] != _rich_text(cell, shared), 'Cannot replace rich text while retaining formatting: ' + sheet + '!' + ref)
    _reject(bool(styles), 'Missing original cells in ' + sheet)
    return count


def _check_resources(book, candidate):
    """Protect related parts, including themes, charts, images and custom shared-string paths."""
    relationships = 'xl/_rels/workbook.xml.rels'
    editable = {'[Content_Types].xml', 'xl/workbook.xml', relationships, STYLES, *book.original_sheets.values()}
    rels = {node.get('Id'): node.attrib for node in xml(candidate.parts[relationships])}
    shared = set()
    for node in xml(book.original_parts[relationships]):
        kind = node.get('Type', '')
        if kind.endswith('/calcChain'):
            editable.add(relation_target('xl/workbook.xml', node.get('Target')))
            continue
        _reject(rels.get(node.get('Id')) != node.attrib, 'Workbook relationship changed')
        if kind.endswith('/sharedStrings'):
            part = relation_target('xl/workbook.xml', node.get('Target'))
            shared.update(i for i, item in enumerate(xml(book.original_parts[part])) if item.find(NS + 'r') is not None)
    for name, data in book.original_parts.items():
        if name not in editable:
            _reject(candidate.parts.get(name) != data, 'Unexpected change to a workbook resource')
    return shared


def verify_format(book, candidate, notice):
    """Compare a reparsed ZIP with immutable input bytes, allowing only the declared changes."""
    original = book.original_sheets
    names = list(original)
    if notice and notice['sheet'] not in original:
        names.append(notice['sheet'])
    _reject(list(candidate.sheets) != names, 'Unexpected worksheet addition, removal or reordering')
    _reject(any(candidate.sheets[name] != part for name, part in original.items()), 'Worksheet mapping changed')
    before = xml(book.original_parts['xl/workbook.xml'])
    after = xml(candidate.parts['xl/workbook.xml'])
    if len(names) != len(original):
        sheets = after.find(NS + 'sheets')
        sheets.remove(sheets[-1])
    for root in (before, after):
        calc = root.find(NS + 'calcPr')
        if calc is not None:
            root.remove(calc)
    _reject(_signature(before) != _signature(after), 'Workbook layout or sheet visibility changed')
    _style_tables(book, candidate)
    shared = _check_resources(book, candidate)
    for sheet, ref in book.requested_styles.keys() | book.requested_formats.keys():
        _reject(ref not in candidate.cells[sheet], 'Missing style target: ' + sheet + '!' + ref)
    checked = sum(_check_sheet(book, candidate, sheet, part, shared) for sheet, part in original.items())
    return {'required': True, 'verified': True, 'sheets_checked': len(original), 'cells_checked': checked,
            'inherited_cells': len(book.inherited_cells), 'unexpected_style_changes': 0}
