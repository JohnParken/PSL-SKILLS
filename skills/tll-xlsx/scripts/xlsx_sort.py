# SPDX-License-Identifier: MIT
"""Stable whole-row permutations of existing XLSX sheets with pre-publication readback."""
import re

from formula_parser import _tokenize
from stdlib_xlsx import MAIN, NS, address, xml
from xlsx_ai_notice import NOTICE_TEXT
from xlsx_analysis import is_blank, region_from_book
from xlsx_content_guard import ContentError, validate
from xlsx_rows import select_records, sorted_rows, validate_config
from xlsx_tabular import column_name

TOTAL_LABELS = {'合计', '总计', '小计', '总合计', '汇总', 'total', 'grandtotal', 'subtotal'}
CELL = re.compile(r'(\$?[A-Za-z]{1,3})(\$?)([0-9]+)')


def _bounds(value):
    if not isinstance(value, str) or value.count(':') != 1:
        raise ValueError('Specify the full rectangular range including headers, e.g. A1:D100')
    start, end = value.split(':')
    top, left = address(start)
    bottom, right = address(end)
    if bottom < top or right < left:
        raise ValueError('Reversed worksheet range')
    return top, left, bottom, right


def _is_total(row):
    label = next((value for kind, value in row if kind == 'text' and value.strip()), '')
    return ''.join(label.split()).casefold().rstrip(':：') in TOTAL_LABELS


def _detail_rows(rows, plan, policy, has_title, check_counts=True):
    validate(policy)
    if policy.get('allow_clear') or policy.get('allow_empty_data'):
        raise ValueError('Sort does not clear cells or create empty templates')
    # A short unmerged title can otherwise make the actual column labels move as data.
    if not has_title and len(rows) >= 2:
        first = [kind for kind, value in rows[0][1] if not is_blank((kind, value))]
        second = [kind for kind, value in rows[1][1] if not is_blank((kind, value))]
        if first == ['text'] and len(second) >= 2 and set(second) == {'text'}:
            has_title = True
    headers = plan.get('header_rows', policy.get('header_rows', 2 if has_title else 1))
    footers = plan.get('footer_rows', 0)
    if any(type(n) is not int or n < 0 for n in (headers, footers)) or policy.get('header_rows', headers) != headers:
        raise ValueError('Set consistent nonnegative header_rows and footer_rows counts')
    data = rows[headers:len(rows) - footers] if headers + footers < len(rows) else []
    while data and _is_total(data[-1][1]):
        data.pop()
    if any(_is_total(row) for _, row in data):
        raise ValueError('Interior subtotal detected. Select a single continuous detail block')
    if not data or any(all(is_blank(item) for item in row) for _, row in data):
        raise ValueError('Select a continuous nonempty detail block without blank separator rows')
    if check_counts and (len(data) < policy.get('min_data_rows', 1)
                         or len(data) != policy.get('expected_data_rows', len(data))):
        raise ContentError('row_count_mismatch', 'Unexpected detail row count for sorting')
    return headers, data


def _sort_keys(keys, columns, header):
    if not isinstance(keys, list) or not 1 <= len(keys) <= 16:
        raise ValueError('Specify 1..16 sort keys')
    resolved = []
    for key in keys:
        if not isinstance(key, dict) or ('column' in key) == ('header' in key):
            raise ValueError('Each sort key needs exactly one column letter or header')
        item = dict(key)
        if 'header' in item:
            label = item.pop('header')
            matches = [col for col, cell in zip(columns, header) if cell == ('text', label)]
            if not isinstance(label, str) or not label.strip() or len(matches) != 1:
                raise ValueError('Header must match one column exactly. Use a column letter for duplicate or missing headers')
            item['column'] = matches[0]
        resolved.append(item)
    return validate_config({'sort': resolved}, columns)[2]


def _check_layout(book, root, first, last, left, right):
    for feature in ('sheetProtection', 'tableParts', 'drawing', 'legacyDrawing', 'oleObjects', 'controls',
                    'sortState', 'customSheetViews', 'scenarios', 'protectedRanges', 'extLst'):
        if root.find('.//' + NS + feature) is not None:
            raise ValueError('Cannot safely sort a worksheet containing ' + feature)
    if any(name.startswith(('xl/pivotTables/', 'xl/pivotCache/', 'xl/charts/')) for name in book.parts):
        raise ValueError('Sort cannot refresh chart or pivot caches')
    for feature in ('mergeCell', 'hyperlink', 'conditionalFormatting', 'dataValidation'):
        for node in root.iter(NS + feature):
            refs = node.get('sqref') or node.get('ref')
            if not refs:
                raise ValueError('Missing range on ' + feature)
            for ref in refs.split():
                top, _, bottom, _ = _bounds(ref if ':' in ref else ref + ':' + ref)
                if top <= last and bottom >= first:
                    raise ValueError('Detail rows intersect ' + feature)
    for auto in root.iter(NS + 'autoFilter'):
        top, start, bottom, end = _bounds(auto.get('ref'))
        if len(auto) or top != first - 1 or bottom != last or start != left or end != right:
            raise ValueError('Only an unapplied AutoFilter matching the header and detail rows is supported')
    defaults = root.find(NS + 'sheetFormatPr')
    if defaults is not None and defaults.get('zeroHeight') in ('1', 'true'):
        raise ValueError('Default-hidden rows are unsupported')


def _translate(formula, source, target):
    """Only rewrite row-relative A1 tokens, never strings, functions or sheet names."""
    tokens = _tokenize(formula)
    changes = []
    for index, token in enumerate(tokens):
        if token.kind != 'ATOM' or tokens[index + 1].kind in ('!', '('):
            continue
        match = CELL.fullmatch(token.value)
        if not match or match[2]:
            continue
        if int(match[3]) != source:
            raise ValueError('Relative references across rows cannot be safely sorted. Check row ' + str(source))
        changes.append((token.position + len(match[1]), token.position + len(token.value)))
    for start, end in reversed(changes):
        formula = formula[:start] + str(target) + formula[end:]
    return formula


def _row_index(data, mapping, left, right):
    indexed = {}
    previous = 0
    for node in data.childNodes:
        if node.nodeType != node.ELEMENT_NODE:
            continue
        if node.namespaceURI != MAIN or node.localName != 'row':
            raise ValueError('Unexpected sheetData child')
        number = int(node.getAttribute('r'))
        if not previous < number <= 1048576:
            raise ValueError('Invalid or out-of-order worksheet row')
        previous = number
        indexed[number] = node
        if number not in mapping:
            continue
        if (node.getAttribute('hidden') in ('1', 'true') or node.getAttribute('collapsed') in ('1', 'true')
                or node.getAttribute('outlineLevel') not in ('', '0') or float(node.getAttribute('ht') or '1') <= 0):
            raise ValueError('Hidden or grouped detail row ' + str(number))
        for cell in node.getElementsByTagNameNS(MAIN, 'c'):
            row, col = address(cell.getAttribute('r'))
            if row != number or not left <= col <= right:
                raise ValueError('Sort must include every cell of each detail row, including ' + cell.getAttribute('r'))
    if not mapping.keys() <= indexed.keys():
        raise ValueError('Missing physical rows')
    return indexed


def _ref_at(ref, number):
    return ref.rstrip('0123456789') + str(number)


def _permute(book, sheet, mapping, left, right):
    part = book.sheets[sheet]
    doc = book.document(part)
    blocks = doc.getElementsByTagNameNS(MAIN, 'sheetData')
    if len(blocks) != 1:
        raise ValueError('Expected exactly one sheetData block')
    data = blocks[0]
    indexed = _row_index(data, mapping, left, right)
    replacement = data.cloneNode(False)
    for node in data.childNodes:
        if node.nodeType != node.ELEMENT_NODE:
            replacement.appendChild(node.cloneNode(True))
            continue
        target = int(node.getAttribute('r'))
        source = mapping.get(target, target)
        moved = indexed[source].cloneNode(True)
        if target in mapping:
            moved.setAttribute('r', str(target))
            for cell in moved.getElementsByTagNameNS(MAIN, 'c'):
                ref = cell.getAttribute('r').upper()
                cell.setAttribute('r', _ref_at(ref, target))
                for formula in cell.getElementsByTagNameNS(MAIN, 'f'):
                    text = _translate(book.cells[sheet][ref]['formula'], source, target)
                    while formula.firstChild:
                        formula.removeChild(formula.firstChild)
                    formula.appendChild(doc.createTextNode(text))
        replacement.appendChild(moved)
    data.parentNode.replaceChild(replacement, data)
    data.unlink()
    book.changed.add(part)
    book.flush()
    book._index()


def _check_removal_layout(book, root, first, last, left, right):
    """Require a closed, formula-free table before rows are physically removed."""
    _check_layout(book, root, first, last, left, right)
    if root.find('.//' + NS + 'autoFilter') is not None:
        raise ValueError('Cannot remove rows from a worksheet with an AutoFilter')
    if any(cell['formula'] is not None for cells in book.cells.values() for cell in cells.values()):
        raise ValueError('Cannot remove rows from a workbook containing formulas')
    workbook_root = xml(book.parts['xl/workbook.xml'])
    defined_names = workbook_root.find(NS + 'definedNames')
    if defined_names is not None and len(defined_names):
        raise ValueError('Cannot remove rows from a workbook with defined names')
    for row in root.iter(NS + 'row'):
        if int(row.get('r', '0')) > last:
            raise ValueError('Cannot remove rows when subsequent worksheet rows exist')


def _move_row(doc, book, sheet, node, source, target):
    """Clone one complete source row and translate its references for its destination."""
    moved = node.cloneNode(True)
    if source == target:
        return moved
    moved.setAttribute('r', str(target))
    for cell in moved.getElementsByTagNameNS(MAIN, 'c'):
        ref = cell.getAttribute('r').upper()
        cell.setAttribute('r', _ref_at(ref, target))
        for formula in cell.getElementsByTagNameNS(MAIN, 'f'):
            text = _translate(book.cells[sheet][ref]['formula'], source, target)
            while formula.firstChild:
                formula.removeChild(formula.firstChild)
            formula.appendChild(doc.createTextNode(text))
    return moved


def _update_dimension(doc):
    """Recompute the worksheet extent after trailing detail rows are removed."""
    dimensions = doc.getElementsByTagNameNS(MAIN, 'dimension')
    if len(dimensions) > 1:
        raise ValueError('Unexpected multiple worksheet dimensions')
    if not dimensions:
        return
    positions = []
    row_numbers = []
    for cell in doc.getElementsByTagNameNS(MAIN, 'c'):
        positions.append(address(cell.getAttribute('r').upper()))
    for row in doc.getElementsByTagNameNS(MAIN, 'row'):
        row_numbers.append(int(row.getAttribute('r')))
    for merged in doc.getElementsByTagNameNS(MAIN, 'mergeCell'):
        top, left, bottom, right = _bounds(merged.getAttribute('ref'))
        positions.extend(((top, left), (bottom, right)))
    if not positions and not row_numbers:
        dimensions[0].setAttribute('ref', 'A1')
        return
    rows = [position[0] for position in positions] + row_numbers
    top = min(rows)
    left = min((position[1] for position in positions), default=1)
    bottom = max(rows)
    right = max((position[1] for position in positions), default=1)
    start = column_name(left) + str(top)
    end = column_name(right) + str(bottom)
    dimensions[0].setAttribute('ref', start if start == end else start + ':' + end)


def _compact(book, sheet, mapping, left, right):
    """Compact retained source rows into the detail region and remove trailing rows."""
    part = book.sheets[sheet]
    doc = book.document(part)
    blocks = doc.getElementsByTagNameNS(MAIN, 'sheetData')
    if len(blocks) != 1:
        raise ValueError('Expected exactly one sheetData block')
    data = blocks[0]
    indexed = _row_index(data, mapping, left, right)
    source_by_target = {target: source for source, target in mapping.items() if target is not None}
    if source_by_target and sorted(source_by_target) != list(
            range(min(mapping), min(mapping) + len(source_by_target))):
        raise ValueError('Retained detail rows must compact into one continuous region')
    replacement = data.cloneNode(False)
    for node in data.childNodes:
        if node.nodeType != node.ELEMENT_NODE:
            replacement.appendChild(node.cloneNode(True))
            continue
        number = int(node.getAttribute('r'))
        if number in source_by_target:
            source = source_by_target[number]
            replacement.appendChild(_move_row(doc, book, sheet, indexed[source], source, number))
            continue
        if number not in mapping:
            replacement.appendChild(node.cloneNode(True))
    data.parentNode.replaceChild(replacement, data)
    data.unlink()
    _update_dimension(doc)
    book.changed.add(part)
    book.flush()
    book._index()


def _format(row):
    return {key: value for key, value in row.attrib.items() if key != 'r'}


def _selection_plan(plan, columns, header, details):
    """Validate row operations and return shared typed-query results with lineage."""
    allowed = {'sheet', 'range', 'header_rows', 'footer_rows', 'filters',
               'deduplicate', 'delete_rows', 'sort'}
    if set(plan) - allowed:
        raise ValueError('Expected sheet, range and filters, deduplicate, delete_rows or sort')
    filters = plan.get('filters', [])
    deduplicate = plan.get('deduplicate')
    delete_rows = plan.get('delete_rows', [])
    if not isinstance(delete_rows, list):
        raise ValueError('delete_rows must be a list of distinct physical detail row numbers')
    if any(type(number) is not int or number < 1 for number in delete_rows):
        raise ValueError('delete_rows must contain positive physical row numbers')
    if len(delete_rows) != len(set(delete_rows)):
        raise ValueError('delete_rows must contain distinct physical row numbers')
    sort_keys = plan.get('sort', [])
    if 'sort' in plan and not isinstance(sort_keys, list):
        raise ValueError('sort must be a list')
    sorting = _sort_keys(sort_keys, columns, header) if sort_keys else []
    if not filters and deduplicate is None and not delete_rows and not sort_keys:
        raise ValueError('Specify at least one nonempty row operation')
    query = {'filters': filters, 'deduplicate': deduplicate, 'sort': sorting}
    validate_config(query, columns)
    source_numbers = {number for number, _ in details}
    if set(delete_rows) - source_numbers:
        raise ValueError('delete_rows must identify physical detail rows inside the selected range')
    deleted_numbers = set(delete_rows)
    remaining = [record for record in details if record[0] not in deleted_numbers]
    selected, diagnostics = select_records(remaining, columns, query)
    if not selected:
        raise ContentError('row_count_mismatch', 'Row selection cannot publish zero detail rows')
    mapping = {number: None for number, _ in details}
    first = details[0][0]
    for offset, (number, _) in enumerate(selected):
        mapping[number] = first + offset
    return mapping, selected, diagnostics, sorting, len(delete_rows)


class SortCheck:
    """Check the source permutation and the serialized workbook before any file is published."""

    def __init__(self, book, sheet, mapping, summary, root, *, selection=False):
        self.before = book.cells
        self.sheet = sheet
        self.mapping = mapping
        self.summary = summary
        self.styles = book.parts.get('xl/styles.xml')
        original_formats = {int(row.get('r', '0')): _format(row) for row in root.iter(NS + 'row')}
        self.selection = selection
        if selection:
            self.row_formats = {target: original_formats[source] for source, target in mapping.items()
                                if target is not None}
            self.all_row_formats = {number: value for number, value in original_formats.items()
                                    if number not in mapping}
            self.all_row_formats.update(self.row_formats)
        else:
            self.row_formats = {mapping[number]: _format(row) for row in root.iter(NS + 'row')
                                if (number := int(row.get('r', '0'))) in mapping}

    def __call__(self, candidate, notice):
        if candidate.parts.get('xl/styles.xml') != self.styles:
            raise ValueError('Unexpected change to workbook styles')
        root = xml(candidate.parts[candidate.sheets[self.sheet]])
        if self.selection:
            formats = {int(row.get('r', '0')): _format(row) for row in root.iter(NS + 'row')}
            expected = dict(self.all_row_formats)
            if notice and notice['sheet'] == self.sheet:
                notice_row = address(notice['cell'])[0]
                if notice_row not in expected and notice_row in formats:
                    expected[notice_row] = formats[notice_row]
            valid_formats = formats == expected
        else:
            formats = {number: _format(row) for row in root.iter(NS + 'row')
                       if (number := int(row.get('r', '0'))) in self.mapping}
            valid_formats = formats == self.row_formats
        if not valid_formats:
            raise ValueError('Row heights or formats changed during sorting')
        for sheet, cells in self.before.items():
            after = candidate.cells[sheet]
            extra = set(after)
            for ref, original in cells.items():
                number = address(ref)[0]
                moving = sheet == self.sheet and number in self.mapping
                target = self.mapping[number] if moving else number
                if moving and target is None:
                    continue
                dest = _ref_at(ref, target) if moving else ref
                if dest not in after:
                    raise ValueError('Missing sorted cell ' + dest)
                extra.remove(dest)
                cell = after[dest]
                if (notice and notice['sheet'] == sheet and notice['cell'] == dest and
                        original['value'] is None and original['formula'] is None and not moving):
                    continue
                formula = original['formula']
                if moving and formula is not None:
                    formula = _translate(formula, number, target)
                if cell['style'] != original['style'] or cell['formula'] != formula:
                    raise ValueError('Unexpected formula or style change at ' + dest)
                if (moving or formula is None) and (original['type'], original['value']) != (cell['type'], cell['value']):
                    raise ValueError('Cell result changed after sorting at ' + dest)
            if notice and notice['sheet'] == sheet:
                if sheet == self.sheet and address(notice['cell'])[0] in self.mapping:
                    raise ValueError('Place the AI notice outside the sorted detail rows')
                extra.discard(notice['cell'])
            if extra:
                raise ValueError('Unexpected cells after sorting')


def sort_workbook(book, plan, *, select=False):
    """Prepare one guarded edit. The normal writer recalculates and verifies before publication."""
    sort_fields = {'sheet', 'range', 'header_rows', 'footer_rows', 'sort'}
    selection_fields = sort_fields | {'filters', 'deduplicate', 'delete_rows'}
    allowed = selection_fields if select else sort_fields
    if not isinstance(plan, dict) or set(plan) - allowed:
        raise ValueError('Expected sheet, range, sort and optional header_rows / footer_rows')
    sheet = plan.get('sheet')
    if not isinstance(sheet, str) or sheet not in book.cells:
        raise ValueError('Specify an existing worksheet for sorting')
    top, left, _, right = _bounds(plan.get('range'))
    root = xml(book.parts[book.sheets[sheet]])
    has_title = left < right and any(_bounds(node.get('ref')) == (top, left, top, right) for node in root.iter(NS + 'mergeCell'))
    if any(cell['formula'] is not None for cells in book.cells.values() for cell in cells.values()):
        result = book.calculate()
        if result['status'] != 'calculated_subset':
            issue = result['issues'][0]
            raise ValueError('Sort needs calculable formulas. Check ' + issue['sheet'] + '!' + issue['cell'] + ': ' + issue['message'])
    columns, _, rows, metadata = region_from_book(book, sheet, plan['range'], header=False, formulas='cached')
    headers, details = _detail_rows(rows, plan, book.content_policy, has_title, check_counts=not select)
    first, last = details[0][0], details[-1][0]
    if any(value == NOTICE_TEXT for _, row in details for _, value in row):
        raise ValueError('Select only business rows, excluding the AI notice')
    if select:
        header = rows[headers - 1][1] if headers else []
        mapping, ordered, diagnostics, sorting, deleted_count = _selection_plan(
            plan, columns, header, details)
        removed_count = len(details) - len(ordered)
        footer_count = len(rows) - headers - len(details)
        if removed_count:
            if footer_count:
                raise ValueError('Cannot remove rows when totals or footer rows are present')
            _check_removal_layout(book, root, first, last, left, right)
        else:
            _check_layout(book, root, first, last, left, right)
        if (len(ordered) < book.content_policy.get('min_data_rows', 1)
                or len(ordered) != book.content_policy.get('expected_data_rows', len(ordered))):
            raise ContentError('row_count_mismatch', 'Unexpected retained detail row count after selection')
        retained = {number for number, _ in ordered}
        cleared_cells = sum(not is_blank(value) for number, row in details if number not in retained for value in row)
        summary = dict(
            sheet=sheet, range=metadata['range'], header_rows=headers, footer_rows=footer_count,
            source_data_rows=len(details), output_data_rows=len(ordered), removed_rows=removed_count,
            filtered_out_rows=diagnostics['filtered_out_rows'],
            removed_duplicate_rows=diagnostics['removed_duplicate_rows'], deleted_rows=deleted_count,
            moved_rows=sum(target is not None and source != target for source, target in mapping.items()),
            nonempty_writes=sum(not is_blank(value) for _, row in ordered for value in row),
            cleared_cells=cleared_cells, sort_columns=[item['column'] for item in sorting],
            duplicate_key_groups=diagnostics['duplicate_key_groups'], header_only=False, sheets_checked=1)
        check = SortCheck(book, sheet, mapping, summary, root, selection=True)
        _compact(book, sheet, mapping, left, right)
        return check
    _check_layout(book, root, first, last, left, right)
    sorting = _sort_keys(plan.get('sort'), columns, rows[headers - 1][1] if headers else [])
    ordered = sorted_rows(details, columns, sorting)
    mapping = {dest: source for (dest, _), (source, _) in zip(details, ordered)}
    inverse = {source: dest for dest, source in mapping.items()}
    summary = dict(sheet=sheet, range=metadata['range'], header_rows=headers, footer_rows=len(rows)-headers-len(details),
                   source_data_rows=len(details), output_data_rows=len(details), moved_rows=sum(a != b for a, b in mapping.items()),
                   nonempty_writes=sum(not is_blank(item) for _, row in details for item in row), cleared_cells=0,
                   sort_columns=[item['column'] for item in sorting], header_only=False, sheets_checked=1)
    check = SortCheck(book, sheet, inverse, summary, root)
    _permute(book, sheet, mapping, left, right)
    return check
