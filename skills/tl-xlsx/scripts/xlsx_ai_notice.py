# SPDX-License-Identifier: MIT
"""Opt-in AI notice placement for native XLSX/XLSM publication."""
import io
import json
import os
from pathlib import Path
import re
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

NOTICE_TEXT = '本内容由AI生成，仅供参考。'
NOTICE_SHEET = 'AI生成声明'
NOTICE_MAX_SUFFIX = 1000
RUNNER_OPTIONS_ENV = 'PSL_TL_XLSX_INTERNAL_AI_NOTICE'
RUNNER_TARGET_ENV = 'PSL_TL_XLSX_INTERNAL_AI_NOTICE_TARGET'


def normalize_options(ai_notice=False, ai_notice_cell=None):
    if type(ai_notice) is not bool:
        raise ValueError('--ai-notice must be a boolean option')
    if ai_notice_cell is None:
        return {'cell': None} if ai_notice else None
    if (not isinstance(ai_notice_cell, (list, tuple)) or len(ai_notice_cell) != 2
            or any(not isinstance(value, str) or not value for value in ai_notice_cell)):
        raise ValueError('--ai-notice-cell requires a sheet name and cell address')
    sheet, ref = ai_notice_cell
    if len(sheet) > 31:
        raise ValueError('AI notice sheet name exceeds the Excel 31-character limit')
    import stdlib_xlsx as core
    core.address(ref)
    return {'cell': [sheet, ref.upper()]}


def normalize_context(value):
    if not isinstance(value, dict) or set(value) != {'cell'}:
        raise ValueError('Invalid internal AI notice context')
    cell = value['cell']
    if cell is None:
        return {'cell': None}
    normalized = normalize_options(ai_notice_cell=cell)
    return normalized


def options_for_save(path, ai_notice=False, ai_notice_cell=None):
    direct = normalize_options(ai_notice, ai_notice_cell)
    if direct is not None:
        return direct
    raw = os.environ.get(RUNNER_OPTIONS_ENV)
    target = os.environ.get(RUNNER_TARGET_ENV)
    if not raw or not target:
        return None
    if Path(path).resolve(strict=False) != Path(target).resolve(strict=False):
        return None
    try:
        return normalize_context(json.loads(raw))
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid runner-scoped AI notice context') from exc


def require_xlsx_output(path, options):
    if options is not None and Path(path).suffix.lower() not in ('.xlsx', '.xlsm'):
        raise ValueError('AI notice is supported only for .xlsx and .xlsm outputs')


def _workbook_sheet_node(book, name):
    import stdlib_xlsx as core
    root = core.xml(book.parts['xl/workbook.xml'])
    matches = [node for node in root.findall(core.NS + 'sheets/' + core.NS + 'sheet')
               if node.get('name', '').casefold() == name.casefold()]
    if len(matches) != 1:
        raise ValueError('AI notice target sheet is missing or ambiguous: ' + name)
    node = matches[0]
    if node.get('state', 'visible') != 'visible':
        raise ValueError('AI notice target sheet must be visible: ' + name)
    return node


def _merge_anchor(book, sheet, ref):
    import stdlib_xlsx as core
    tree = core.xml(book.parts[book.sheets[sheet]])
    row, col = core.address(ref)
    for node in tree.findall(core.NS + 'mergeCells/' + core.NS + 'mergeCell'):
        merged = node.get('ref', '')
        pieces = merged.split(':')
        if len(pieces) not in (1, 2):
            raise ValueError('Invalid merged-cell range in ' + sheet)
        first = pieces[0].upper()
        last = pieces[-1].upper()
        r1, c1 = core.address(first)
        r2, c2 = core.address(last)
        if r1 > r2 or c1 > c2:
            raise ValueError('Invalid merged-cell range in ' + sheet)
        if r1 <= row <= r2 and c1 <= col <= c2 and ref != first:
            raise ValueError('AI notice cell must be the merged-cell origin: ' + sheet + '!' + first)


def _ensure_cell_visible(book, sheet, ref):
    import stdlib_xlsx as core
    tree = core.xml(book.parts[book.sheets[sheet]])
    row_number, col_number = core.address(ref)
    sheet_format = tree.find(core.NS + 'sheetFormatPr')
    if sheet_format is not None:
        default_height = sheet_format.get('defaultRowHeight')
        if default_height is not None:
            try:
                if Decimal(default_height) == 0:
                    raise ValueError('AI notice target rows are hidden by the sheet default: ' + sheet)
            except InvalidOperation as exc:
                raise ValueError('Invalid default row visibility metadata in ' + sheet) from exc
        default_width = sheet_format.get('defaultColWidth')
        if default_width is not None:
            try:
                if Decimal(default_width) == 0:
                    raise ValueError('AI notice target columns are hidden by the sheet default: ' + sheet)
            except InvalidOperation as exc:
                raise ValueError('Invalid default column visibility metadata in ' + sheet) from exc
    for row in tree.findall(core.NS + 'sheetData/' + core.NS + 'row'):
        if row.get('r') == str(row_number):
            if row.get('hidden', '').casefold() not in ('', '0', 'false'):
                raise ValueError('AI notice target row is hidden: ' + sheet + '!' + ref)
            height = row.get('ht')
            if height is not None:
                try:
                    if Decimal(height) == 0:
                        raise ValueError('AI notice target row is hidden: ' + sheet + '!' + ref)
                except InvalidOperation as exc:
                    raise ValueError('Invalid row visibility metadata in ' + sheet) from exc
            break
    for column in tree.findall(core.NS + 'cols/' + core.NS + 'col'):
        hidden = column.get('hidden', '').casefold() not in ('', '0', 'false')
        zero_width = False
        if column.get('width') is not None:
            try:
                zero_width = Decimal(column.get('width')) == 0
            except InvalidOperation as exc:
                raise ValueError('Invalid column visibility metadata in ' + sheet) from exc
        if not hidden and not zero_width:
            continue
        try:
            first = int(column.get('min', ''))
            last = int(column.get('max', ''))
        except ValueError as exc:
            raise ValueError('Invalid column visibility metadata in ' + sheet) from exc
        if first <= col_number <= last:
            raise ValueError('AI notice target column is hidden: ' + sheet + '!' + ref)


def _raw_cell(book, sheet, ref):
    import stdlib_xlsx as core
    doc = book.document(book.sheets[sheet])
    for node in doc.getElementsByTagNameNS(core.MAIN, 'c'):
        if node.getAttribute('r').upper() == ref:
            return node
    return None


def _set_cell(book, sheet, ref):
    cell = book.cells[sheet].get(ref)
    if cell is not None:
        if cell.get('formula') is not None:
            raise ValueError('AI notice cannot overwrite a formula: ' + sheet + '!' + ref)
        if cell.get('value') == NOTICE_TEXT:
            return False
        if cell.get('value') is not None:
            raise ValueError('AI notice cell is occupied: ' + sheet + '!' + ref)
    raw = _raw_cell(book, sheet, ref)
    if raw is not None and any(child.nodeType == child.ELEMENT_NODE
                               and child.localName in ('f', 'v', 'is') for child in raw.childNodes):
        raise ValueError('AI notice cell is occupied: ' + sheet + '!' + ref)
    doc, node = book.cell_node(sheet, ref)
    book.put_value(doc, node, NOTICE_TEXT)
    return True


def _is_notice_sheet(book, name):
    try:
        _workbook_sheet_node(book, name)
    except ValueError:
        return False
    cells = book.cells.get(name, {})
    return (set(cells) == {'A1'} and cells['A1'].get('formula') is None
            and cells['A1'].get('value') == NOTICE_TEXT)


def _candidate_names():
    yield NOTICE_SHEET
    for suffix in range(2, NOTICE_MAX_SUFFIX + 1):
        yield NOTICE_SHEET + '_' + str(suffix)


def _add_notice_sheet(book):
    import stdlib_xlsx as core
    for name in book.sheets:
        if name.casefold() == NOTICE_SHEET.casefold() or re.fullmatch(
                re.escape(NOTICE_SHEET) + r'_(?:[2-9]|[1-9][0-9]+)', name, flags=re.IGNORECASE):
            if _is_notice_sheet(book, name):
                return name, 'A1'

    existing = {name.casefold() for name in book.sheets}
    name = next((candidate for candidate in _candidate_names()
                 if candidate.casefold() not in existing), None)
    if name is None:
        raise ValueError('No available AI notice worksheet name within the bounded suffix range')

    workbook_doc = book.document('xl/workbook.xml')
    rels_doc = book.document('xl/_rels/workbook.xml.rels')
    types_doc = book.document('[Content_Types].xml')
    sheets = workbook_doc.getElementsByTagNameNS(core.MAIN, 'sheets')
    if len(sheets) != 1:
        raise ValueError('Workbook must have exactly one sheets collection')
    sheet_nodes = list(sheets[0].getElementsByTagNameNS(core.MAIN, 'sheet'))
    sheet_ids = []
    for node in sheet_nodes:
        try:
            value = int(node.getAttribute('sheetId'))
        except ValueError as exc:
            raise ValueError('Invalid worksheet sheetId') from exc
        if value < 1 or value in sheet_ids:
            raise ValueError('Duplicate or invalid worksheet sheetId')
        sheet_ids.append(value)
    sheet_id = max(sheet_ids, default=0) + 1

    relations = list(rels_doc.getElementsByTagNameNS(core.PKG, 'Relationship'))
    relation_ids = [node.getAttribute('Id') for node in relations]
    if len(set(relation_ids)) != len(relation_ids) or any(not value for value in relation_ids):
        raise ValueError('Duplicate or missing workbook relationship id')
    relation_id = next(('rId' + str(index) for index in range(1, core.MAX_MEMBERS + 2)
                        if 'rId' + str(index) not in relation_ids), None)
    if relation_id is None:
        raise ValueError('No available workbook relationship id')
    targets = set()
    for relation in relations:
        if relation.getAttribute('Type').endswith('/worksheet'):
            targets.add(core.relation_target('xl/workbook.xml', relation.getAttribute('Target')))
    type_parts = {node.getAttribute('PartName').lstrip('/')
                  for node in types_doc.getElementsByTagNameNS(core.CT, 'Override')}
    part_number = next((index for index in range(1, core.MAX_MEMBERS + 2)
                        if 'xl/worksheets/sheet%d.xml' % index not in book.parts
                        and 'xl/worksheets/sheet%d.xml' % index not in targets
                        and 'xl/worksheets/sheet%d.xml' % index not in type_parts), None)
    if part_number is None:
        raise ValueError('No available worksheet package part')
    part = 'xl/worksheets/sheet%d.xml' % part_number

    sheet_prefix = sheets[0].prefix
    sheet_node = workbook_doc.createElementNS(core.MAIN, (sheet_prefix + ':' if sheet_prefix else '') + 'sheet')
    sheet_node.setAttribute('name', name)
    sheet_node.setAttribute('sheetId', str(sheet_id))
    sheet_node.setAttributeNS('http://www.w3.org/2000/xmlns/', 'xmlns:r', core.REL)
    sheet_node.setAttributeNS(core.REL, 'r:id', relation_id)
    sheets[0].appendChild(sheet_node)

    rel_prefix = rels_doc.documentElement.prefix
    relation = rels_doc.createElementNS(core.PKG, (rel_prefix + ':' if rel_prefix else '') + 'Relationship')
    relation.setAttribute('Id', relation_id)
    relation.setAttribute('Type', core.REL + '/worksheet')
    relation.setAttribute('Target', 'worksheets/sheet%d.xml' % part_number)
    rels_doc.documentElement.appendChild(relation)

    type_prefix = types_doc.documentElement.prefix
    override = types_doc.createElementNS(core.CT, (type_prefix + ':' if type_prefix else '') + 'Override')
    override.setAttribute('PartName', '/' + part)
    override.setAttribute('ContentType', 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
    types_doc.documentElement.appendChild(override)

    worksheet = ET.Element(core.NS + 'worksheet')
    data = ET.SubElement(worksheet, core.NS + 'sheetData')
    row = ET.SubElement(data, core.NS + 'row', {'r': '1'})
    cell = ET.SubElement(row, core.NS + 'c', {'r': 'A1', 't': 'inlineStr'})
    inline = ET.SubElement(cell, core.NS + 'is')
    text = ET.SubElement(inline, core.NS + 't', {'{http://www.w3.org/XML/1998/namespace}space': 'preserve'})
    text.text = NOTICE_TEXT
    book.parts[part] = core.encoded_xml(worksheet)

    if getattr(book, '_created_here', False):
        views = workbook_doc.getElementsByTagNameNS(core.MAIN, 'bookViews')
        if len(views) > 1:
            raise ValueError('Workbook has multiple bookViews collections')
        if views:
            view = next(iter(views[0].getElementsByTagNameNS(core.MAIN, 'workbookView')), None)
            if view is None:
                view_prefix = views[0].prefix
                view = workbook_doc.createElementNS(core.MAIN, (view_prefix + ':' if view_prefix else '') + 'workbookView')
                views[0].appendChild(view)
        else:
            views_node = workbook_doc.createElementNS(core.MAIN,
                (sheets[0].prefix + ':' if sheets[0].prefix else '') + 'bookViews')
            view = workbook_doc.createElementNS(core.MAIN,
                (sheets[0].prefix + ':' if sheets[0].prefix else '') + 'workbookView')
            views_node.appendChild(view)
            workbook_doc.documentElement.insertBefore(views_node, sheets[0])
        view.setAttribute('activeTab', str(len(sheet_nodes)))

    book.changed.update({part, 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', '[Content_Types].xml'})
    return name, 'A1'


def _existing_notice(book):
    """Find a unique standalone literal, excluding formula caches. Never move user data."""
    existing = None
    for sheet, cells in book.cells.items():
        for ref, cell in cells.items():
            if cell.get('formula') is None and cell.get('value') == NOTICE_TEXT:
                if existing is not None:
                    raise ValueError('Multiple AI notice cells already exist; choose how to resolve them before publishing')
                existing = sheet, ref
    if existing:
        _workbook_sheet_node(book, existing[0])
        _merge_anchor(book, *existing)
        _ensure_cell_visible(book, *existing)
    return existing


def apply_notice(book, options):
    if options is None:
        return None
    cell = options.get('cell')
    existing = _existing_notice(book)
    if cell is None:
        sheet, ref = existing or _add_notice_sheet(book)
    else:
        sheet, ref = cell
        if sheet not in book.sheets:
            canonical = next((name for name in book.sheets if name.casefold() == sheet.casefold()), None)
            if canonical is None:
                raise ValueError('Unknown AI notice target sheet: ' + sheet)
            sheet = canonical
        if existing and existing != (sheet, ref.upper()):
            raise ValueError('AI notice already exists at ' + '!'.join(existing) +
                             '; reuse that position or explicitly resolve the conflict before publishing')
        _workbook_sheet_node(book, sheet)
        core_ref = ref.upper()
        _merge_anchor(book, sheet, core_ref)
        _ensure_cell_visible(book, sheet, core_ref)
        _set_cell(book, sheet, core_ref)
        ref = core_ref
    book.flush()
    book._index()
    return {'status': 'applied', 'sheet': sheet, 'cell': ref}


def _verify(book, receipt):
    sheet, ref = receipt['sheet'], receipt['cell']
    if sheet not in book.sheets:
        raise ValueError('Serialized workbook is missing the AI notice sheet')
    _workbook_sheet_node(book, sheet)
    _merge_anchor(book, sheet, ref)
    _ensure_cell_visible(book, sheet, ref)
    cell = book.cells[sheet].get(ref)
    if cell is None or cell.get('formula') is not None or cell.get('value') != NOTICE_TEXT:
        raise ValueError('Serialized workbook does not contain the expected AI notice literal')


def verify_serialized_notice(payload, receipt):
    import stdlib_xlsx as core
    candidate = core.Workbook._load_archive(io.BytesIO(payload))
    _verify(candidate, receipt)


def verify_file_notice(path, options):
    import stdlib_xlsx as core
    book = core.Workbook.load(path)
    cell = options.get('cell')
    if cell is not None:
        sheet, ref = cell
        canonical = next((name for name in book.sheets if name.casefold() == sheet.casefold()), None)
        if canonical is None:
            raise ValueError('Serialized workbook is missing the AI notice target sheet')
        receipt = {'status': 'applied', 'sheet': canonical, 'cell': ref.upper()}
        _verify(book, receipt)
        return receipt
    existing = _existing_notice(book)
    if existing is None:
        raise ValueError('Serialized workbook is missing its AI notice')
    receipt = {'status': 'applied', 'sheet': existing[0], 'cell': existing[1]}
    _verify(book, receipt)
    return receipt
