#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Streaming read-only adapter for oversized (>200k cells) workbooks and batch multi-file summaries.

Enforces the same ZIP/Expat no-DTD/no-entity security gates before invoking
openpyxl(read_only=True), then streams only requested sheets/ranges without
materializing the entire workbook in memory.
"""
import base64
from contextlib import ExitStack, closing
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
from xml.etree import ElementTree
import zipfile

from stdlib_xlsx import MAX_BYTES, MAX_MEMBERS, NS, address, numeric, read_csv
from tabular_sheet_rows import saved_text
from tabular_sumrefs import formula_group
from tl_content import _interpret_number
from tl_content_page import (
    DEFAULT_OUTPUT_BUDGET, DEFAULT_PAGE_SIZE, MAX_CELLS_PER_ROW_SLICE,
    SUMMARY_PREVIEW_COLUMNS, OutputViewError, _compact_cell_value, _validate_budgets,
    encode_compact, page_summary, summary_preview, summary_sheet,
)
from xlsx_read_view import WorksheetSelectionError, bounds as parse_range_bounds, snapshot
from xlsx_openpyxl import managed_workbook
from xlsx_xml import parse_xml, reader_bytes, reader_part, saved_boolean, spreadsheet_text

PROJECTION_REVISION = 16
MAX_BATCH_FILES = 16


def _col_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _validate_zip_and_xml_security(data, *, check_all_sheets=True, protected=None):
    """Validate ZIP limits, encrypted/strict OOXML rejection, and Expat no-DTD XML gates."""
    with io.BytesIO(data) as stream, zipfile.ZipFile(stream, 'r') as pkg:
        infos = pkg.infolist()
        if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_BYTES:
            raise ValueError('Workbook exceeds member or uncompressed byte limit')
        names = {info.filename for info in infos}
        if len(names) != len(infos):
            raise ValueError('Duplicate ZIP members')
        if 'EncryptedPackage' in names or 'EncryptionInfo' in names:
            raise ValueError('Encrypted workbooks are not supported')
        replacements = {}
        if check_all_sheets:
            for info in infos:
                if info.filename.lower().endswith(('.xml', '.rels')):
                    root = parse_xml(pkg.read(info.filename))
                    if protected is not None and root.tag == NS+'sst':
                        # openpyxl strips x005F_ even from literal strings. Keep just the affected slots.
                        if protected.get('seen'):
                            raise ValueError('Ambiguous shared string tables')
                        protected['seen'] = True
                        for index, item in enumerate(root.iterfind(NS+'si')):
                            raw = spreadsheet_text(item)
                            if 'x005F_' in raw:
                                protected[index] = raw
                    adapted = reader_part(root)
                    if adapted is not None:
                        replacements[info.filename] = adapted
        else:
            for name in infos:
                fn = name.filename
                if fn.startswith('xl/worksheets/sheet') and fn.endswith('.xml'):
                    continue
                if fn.lower().endswith(('.xml', '.rels')):
                    parse_xml(pkg.read(fn))
    return reader_bytes(data, replacements)


def _stored_rows(data, worksheet_part, min_row, max_row, min_col, max_col):
    """Yield raw values and formulas for one physical row at a time."""
    with io.BytesIO(data) as stream, zipfile.ZipFile(stream, 'r') as pkg:
        if not worksheet_part.lower().endswith('.xml'):
            # The whole-package XML gate selects members by extension.
            parse_xml(pkg.read(worksheet_part))
        with pkg.open(worksheet_part) as stream:
            sheet_data = None
            row_number = 0
            for event, node in ElementTree.iterparse(stream, events=('start', 'end')):
                if event == 'start' and node.tag == NS + 'sheetData':
                    sheet_data = node
                elif event == 'end' and node.tag == NS + 'sheetData':
                    return
                elif event == 'end' and sheet_data is not None and node.tag == NS + 'row':
                    row_number = int(node.get('r', row_number + 1))
                    if max_row is not None and row_number > max_row:
                        return
                    if row_number >= min_row:
                        stored = {}
                        column = 0
                        for cell in node.findall(NS + 'c'):
                            ref = cell.get('r')
                            if ref is not None and address(ref)[0] != row_number:
                                raise ValueError('Conflicting row coordinates: '+ref)
                            column = address(ref)[1] if ref is not None else column + 1
                            if column < min_col or (max_col is not None and column > max_col):
                                continue
                            value, formula = cell.find(NS + 'v'), cell.find(NS + 'f')
                            if formula is not None or value is not None:
                                stored[column] = (cell.get('t', 'n'), value, formula)
                        yield row_number, stored
                    sheet_data.remove(node)


def _worksheet_rows(data, ws, date1904, r1, r2, c1, c2, protected):
    """Pair openpyxl cells with raw XML before the library's type conversion loses data."""
    # Openpyxl resolves the actual ZIP member. Reuse that result so the raw
    # values and the styles always come from the same worksheet part.
    part = getattr(ws, '_worksheet_path', None)
    if not isinstance(part, str) or not part:
        raise OutputViewError('Streaming worksheet part unavailable from the openpyxl reader')
    shared_strings = getattr(ws, '_shared_strings', ())
    for index, raw in protected.items():
        if index != 'seen':
            if index >= len(shared_strings) or shared_strings[index] not in (raw, raw.replace('x005F_', '')):
                raise ValueError('Shared string reader index mismatch')
            shared_strings[index] = raw
    with ExitStack() as resources:
        raw_rows = resources.enter_context(closing(_stored_rows(data, part, r1, r2, c1, c2)))
        rows = ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2)
        if hasattr(rows, 'close'):
            resources.callback(rows.close)
        raw_row, stored = next(raw_rows, (None, {}))
        for row, cells in enumerate(rows, start=r1):
            while raw_row is not None and raw_row < row:
                raw_row, stored = next(raw_rows, (None, {}))
            converted = (
                (column, _cell_from_openpyxl(cell, date1904, stored.get(column) if raw_row == row else None,
                                             shared_strings))
                for column, cell in enumerate(cells, start=c1) if cell.value is not None
            )
            yield row, converted


def _stored_formula_cache(kind, value, shared_strings):
    if value is None or (value.text is None and kind != 'str'):
        return None, 'missing'
    if kind == 'n':
        return str(numeric(value.text)), 'unverified'
    if kind == 'b':
        return saved_boolean(value.text), 'unverified'
    if kind == 's':
        index = int(value.text)
        if not 0 <= index < len(shared_strings):
            raise ValueError('Invalid shared string index')
        return shared_strings[index], 'unverified'
    if kind in ('str', 'e', 'd'):
        return value.text or '', 'unverified'
    return None, 'missing'


def _cell_from_openpyxl(cell_obj, date1904, stored, shared_strings):
    """Convert an openpyxl ReadOnlyCell into tl_xlsx_content_v1 cell dict."""
    val = cell_obj.value
    data_type = getattr(cell_obj, 'data_type', None) or 's'
    fmt = getattr(cell_obj, 'number_format', None)

    kind, raw_value, raw_formula = stored if stored is not None else (None, None, None)
    if raw_formula is not None or data_type == 'f':
        text = raw_formula.text if raw_formula is not None else None
        if raw_formula is None and isinstance(val, str) and val.startswith('='):
            text = val[1:]
        cache_value, cache_status = _stored_formula_cache(kind, raw_value, shared_strings)
        item = {'type': kind or 'str', 'value': cache_value,
                'formula': {'text': text or '', 'cache_may_be_stale': True},
                'cache_status': cache_status}
        group = formula_group(raw_formula.attrib) if raw_formula is not None else None
        if group:
            item['formula']['group'] = group
    elif kind == 'n' and raw_value is not None and raw_value.text is not None:
        # Preserve the saved decimal, including date serials and values rounded by the library.
        item = {'type': 'n', 'value': str(numeric(raw_value.text))}
    elif val is None:
        item = {'type': 'blank', 'value': None}
    elif isinstance(val, bool) or data_type == 'b':
        item = {'type': 'b', 'value': bool(val)}
    elif isinstance(val, (int, float, Decimal)):
        try:
            dec = val if isinstance(val, Decimal) else Decimal(str(val))
            item = {'type': 'n', 'value': str(dec)}
        except InvalidOperation:
            item = {'type': 's', 'value': str(val)}
    elif isinstance(val, datetime):
        item = {'type': 's', 'value': val.isoformat(sep=' ')}
    elif isinstance(val, date):
        item = {'type': 's', 'value': val.isoformat()}
    elif isinstance(val, time):
        item = {'type': 's', 'value': val.isoformat()}
    elif data_type == 'e':
        item = {'type': 'e', 'value': str(val)}
    else:
        item = {'type': 's', 'value': str(val)}

    if item['type'] in ('s', 'str', 'inlineStr'):
        item['value'] = saved_text(item['value'])
    if isinstance(fmt, str) and fmt and fmt != 'General':
        item['number_format'] = fmt
        if item['type'] == 'n' and item['value'] is not None:
            try:
                interp = _interpret_number(Decimal(item['value']), fmt, date1904)
                if interp is not None:
                    item['numeric_interpretation'] = interp
            except InvalidOperation:
                pass
    return item


def _candidate_sheet_names(workbook, visible_only):
    return (name for name in workbook.sheetnames if not visible_only or workbook[name].sheet_state == 'visible')


def streaming_summary(data, source, *, sheet=None, cursor=None, continuation_args=None,
                      max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET,
                      preview_rows=None, visible_only=False):
    """Return bounded workbook/sheet overview using openpyxl read_only=True (handles >200k-cell workbooks)."""
    _validate_budgets(1, max_chars, max_bytes)
    if preview_rows is not None and visible_only:
        raise OutputViewError('Streaming summary previews do not support --visible-only; remove --preview-rows')
    protected = {}
    adapted = _validate_zip_and_xml_security(data, check_all_sheets=True, protected=protected)
    digest = hashlib.sha256(data).hexdigest()

    with io.BytesIO(adapted) as stream, managed_workbook(stream, read_only=True, data_only=False) as wb:
        date1904 = bool(getattr(wb, 'epoch', None) and getattr(wb.epoch, 'year', 1900) == 1904)
        if sheet is not None and sheet not in wb.sheetnames:
            raise WorksheetSelectionError(sheet, _candidate_sheet_names(wb, visible_only))
        sheets_out = []
        for sname in wb.sheetnames:
            if sheet is not None and sname != sheet:
                continue
            ws = wb[sname]
            try:
                dim = ws.calculate_dimension(force=False)
            except (AttributeError, ValueError):
                dim = None
            sheets_out.append({
                'name': sname,
                'hidden_state': getattr(ws, 'sheet_state', 'visible') or 'visible',
                'dimension': dim,
                'max_row': ws.max_row,
                'max_column': ws.max_column,
            })
        preview = None
        if preview_rows and not cursor:
            target = next((item['name'] for item in sheets_out if sheet is not None or item['hidden_state'] == 'visible'), None)
            if target is not None:
                with closing(_worksheet_rows(data, wb[target], date1904,
                                             1, preview_rows, 1, len(SUMMARY_PREVIEW_COLUMNS), protected)) as window:
                    cells = ((f'{_col_name(col)}{row}', cell)
                             for row, values in window for col, cell in values)
                    preview = summary_preview(target, preview_rows, cells)
        suffix = Path(source).suffix.lower().lstrip('.') or 'xlsx'
        view = {
            'schema_version': 'tl_xlsx_content_page_v1',
            'status': 'ok',
            'partial': False,
            'mode': 'summary',
            'parse_mode': 'streaming_readonly',
            'format': suffix,
            'date_system': '1904' if date1904 else '1900',
            'source_sha256': digest,
            'projection_revision': PROJECTION_REVISION,
            'scope': {'sheet': sheet},
            'sheets': sheets_out,
            'coverage': 'overview_only_no_cell_values',
            'has_more': False,
            'truncated': False,
            'next_arguments': None,
        }
    if continuation_args is not None:
        rows = [summary_sheet(item['name'], item['hidden_state'], item['dimension'],
                              max_row=item['max_row'], max_column=item['max_column']) for item in view.pop('sheets')]
        return page_summary(view, rows, cursor=cursor, continuation_args=continuation_args,
                            max_chars=max_chars, max_bytes=max_bytes, preview=preview)
    text = encode_compact(view) + '\n'
    if len(text) > max_chars or (max_bytes is not None and len(text.encode('utf-8')) > max_bytes):
        raise OutputViewError('Summary exceeds output budget; select one sheet or increase --max-output-chars/--max-output-bytes')
    return view


def _read_stream_cursor(cursor, digest, binding, start_row):
    if cursor is None:
        return {'next_row': start_row, 'next_cell': 0, 'fragment_offset': 0, 'record_id': None}
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError('Cursor too long')
        token = json.loads(base64.b64decode(cursor.encode('ascii'), altchars=b'-_', validate=True))
        if (not isinstance(token, dict)
                or set(token) != {'source', 'scope', 'next_row', 'next_cell', 'fragment_offset', 'record_id', 'revision', 'schema'}
                or token['schema'] != 'tl_xlsx_streaming_page_v1'
                or token['revision'] != PROJECTION_REVISION
                or token['source'] != digest
                or token['scope'] != binding
                or type(token['next_row']) is not int
                or token['next_row'] < start_row):
            raise ValueError('Cursor mismatch')
        if (type(token['next_cell']) is not int or token['next_cell'] < 0
                or type(token['fragment_offset']) is not int or token['fragment_offset'] < 0
                or (token['record_id'] is not None and not isinstance(token['record_id'], str))
                or (token['fragment_offset'] > 0 and not token['record_id'])
                or (token['fragment_offset'] == 0 and token['record_id'] is not None)):
            raise ValueError('Cursor position mismatch')
        return {key: token[key] for key in ('next_row', 'next_cell', 'fragment_offset', 'record_id')}
    except (ValueError, TypeError, UnicodeError, KeyError) as exc:
        raise OutputViewError('Invalid streaming content-page cursor or options changed') from exc


def streaming_read_sheet_page(
    data,
    source,
    *,
    sheet=None,
    cell_range=None,
    page_size=DEFAULT_PAGE_SIZE,
    cursor=None,
    max_chars=DEFAULT_OUTPUT_BUDGET,
    max_bytes=DEFAULT_OUTPUT_BUDGET,
    cell_layout='rows',
    candidate_visible_only=False,
    continuation_args,
):
    """Stream one bounded page from a single worksheet (supports >200k-cell workbooks)."""
    _validate_budgets(page_size, max_chars, max_bytes)
    if cell_layout not in ('rows', 'cells'):
        raise OutputViewError('cell_layout must be rows or cells')
    if cell_range is not None and sheet is None:
        raise OutputViewError('--range requires an explicit --sheet')
    protected = {}
    adapted = _validate_zip_and_xml_security(data, check_all_sheets=True, protected=protected)
    digest = hashlib.sha256(data).hexdigest()

    with io.BytesIO(adapted) as stream, managed_workbook(stream, read_only=True, data_only=False) as wb, ExitStack() as resources:
        if not wb.sheetnames:
            raise OutputViewError('Workbook has no worksheets')
        target_sheet = wb.sheetnames[0] if sheet is None else sheet
        if target_sheet not in wb.sheetnames:
            raise WorksheetSelectionError(target_sheet, _candidate_sheet_names(wb, candidate_visible_only))
        ws = wb[target_sheet]
        date1904 = bool(getattr(wb, 'epoch', None) and getattr(wb.epoch, 'year', 1904) == 1904)
        area = parse_range_bounds(cell_range) if cell_range is not None else None
        r1 = area[0] if area else 1
        c1 = area[1] if area else 1
        r2 = area[2] if area else ws.max_row
        c2 = area[3] if area else ws.max_column

        scope = {
            'sheet': target_sheet,
            'range': cell_range,
            'page_size': page_size,
            'cell_layout': cell_layout,
            'streaming': True,
            'max_output_chars': max_chars,
            'max_output_bytes': max_bytes,
        }
        binding = hashlib.sha256(encode_compact(scope).encode('utf-8')).hexdigest()
        cursor_position = _read_stream_cursor(cursor, digest, binding, r1)
        cur_start = cursor_position['next_row']
        if r2 is not None and cur_start > r2:
            raise OutputViewError('Cursor exceeds worksheet row range')

        sheets_meta = [{
            'name': sname,
            'hidden_state': getattr(wb[sname], 'sheet_state', 'visible') or 'visible',
            'max_row': wb[sname].max_row,
            'max_column': wb[sname].max_column,
        } for sname in wb.sheetnames]

        issues = []
        if sheet is None and len(wb.sheetnames) > 1:
            issues.append({
                'code': 'streaming_single_sheet_only',
                'count': len(wb.sheetnames) - 1,
                'message': f'Streaming mode read only first sheet "{target_sheet}"; pass --sheet to inspect others.',
            })

        is_first = cursor is None
        compact_sheets = False
        items = []
        next_row = cur_start
        next_cell = cursor_position['next_cell']
        fragment_offset = cursor_position['fragment_offset']
        fragment_record_id = cursor_position['record_id']

        def make_view(candidate_items, row, cell, offset, record_id, has_more, *, compact=None):
            return _build_streaming_view(
                source, digest, target_sheet, scope, sheets_meta, issues,
                candidate_items, row, cell, offset, record_id, has_more,
                continuation_args, is_first,
                compact_sheets=compact_sheets if compact is None else compact,
            )

        def fits(candidate_items, row, cell, offset, record_id, has_more, *, compact=None):
            probe = make_view(candidate_items, row, cell, offset, record_id, has_more, compact=compact)
            text = encode_compact(probe) + '\n'
            return len(text) <= max_chars and (max_bytes is None or len(text.encode('utf-8')) <= max_bytes)

        if not fits([], cur_start, next_cell, fragment_offset, fragment_record_id, True):
            compact_sheets = True
            if not fits([], cur_start, next_cell, fragment_offset, fragment_record_id, True):
                raise OutputViewError('Streaming page metadata exceeds output budget; select a sheet or increase --max-output-chars')

        def record_identity(text):
            return hashlib.sha256((digest + ':' + binding + ':' + text).encode('utf-8')).hexdigest()[:24]

        def position_after(row, cell_index, cell_count):
            if cell_index < cell_count:
                return row, cell_index, True
            following_row = row + 1
            return following_row, 0, (r2 is None or row < r2)

        def largest_fragment(record_text, record_kind, record_id, offset, start_cell, cell_count):
            remaining = len(record_text) - offset
            if remaining <= min(max_chars, max_bytes if max_bytes is not None else max_chars):
                terminal_item = {
                    'kind': 'record_fragment', 'record_kind': record_kind, 'record_id': record_id,
                    'offset': offset, 'total_chars': len(record_text), 'text': record_text[offset:],
                }
                terminal_row, terminal_cell, terminal_more = position_after(
                    phys_row, start_cell + cell_count, len(non_empty)
                )
                if fits([*items, terminal_item], terminal_row, terminal_cell, 0, None, terminal_more):
                    return (terminal_item, False, terminal_row, terminal_cell, 0, None)
            low, high = 1, min(remaining - 1, max_chars, max_bytes if max_bytes is not None else max_chars)
            best = None
            while low <= high:
                middle = (low + high) // 2
                chunk = record_text[offset:offset + middle]
                incomplete = offset + middle < len(record_text)
                fragment_item = {
                    'kind': 'record_fragment', 'record_kind': record_kind, 'record_id': record_id,
                    'offset': offset, 'total_chars': len(record_text), 'text': chunk,
                }
                if incomplete:
                    probe_row, probe_cell, more = phys_row, start_cell, True
                    next_offset, next_id = offset + middle, record_id
                else:
                    probe_row, probe_cell, more = position_after(phys_row, start_cell + cell_count, len(non_empty))
                    next_offset, next_id = 0, None
                probe = [*items, fragment_item]
                if fits(probe, probe_row, probe_cell, next_offset, next_id, more):
                    best = (fragment_item, incomplete, probe_row, probe_cell, next_offset, next_id)
                    low = middle + 1
                else:
                    high = middle - 1
            return best

        stopped = False
        row_iter = resources.enter_context(closing(_worksheet_rows(data, ws, date1904, cur_start, r2, c1, c2, protected)))
        for phys_row, row_cells in row_iter:
            non_empty = [(_col_name(column), cell) for column, cell in row_cells]
            cell_index = next_cell if phys_row == cur_start else 0
            if cell_index > len(non_empty):
                raise OutputViewError('Streaming cursor cell offset exceeds the saved row')
            if not non_empty:
                next_row, next_cell, fragment_offset, fragment_record_id = phys_row + 1, 0, 0, None
                continue

            while cell_index < len(non_empty):
                resume_fragment = (
                    fragment_offset > 0
                    and phys_row == cur_start
                    and cell_index == cursor_position['next_cell']
                )
                if cell_layout == 'cells' or resume_fragment:
                    raw_chunk = non_empty[cell_index:cell_index + 1]
                    if cell_layout == 'cells':
                        raw_item = {
                            'kind': 'cell', 'sheet': target_sheet,
                            'cell': f'{raw_chunk[0][0]}{phys_row}', 'data': raw_chunk[0][1],
                        }
                    else:
                        col, cell = raw_chunk[0]
                        raw_item = {'kind': 'row', 'sheet': target_sheet, 'row': phys_row,
                                    'cells': {col: _compact_cell_value(cell)}}
                        if len(non_empty) > MAX_CELLS_PER_ROW_SLICE:
                            alternative = {**raw_item, 'col_span': f'{col}:{col}'}
                            alternatives = (raw_item, alternative)
                            raw_item = next((candidate for candidate in alternatives
                                             if record_identity(encode_compact(candidate)) == fragment_record_id), None)
                            if raw_item is None:
                                raise OutputViewError('Streaming fragment cursor no longer matches its record')
                else:
                    raw_chunk = non_empty[cell_index:cell_index + MAX_CELLS_PER_ROW_SLICE]
                    compact_pairs = [(col, _compact_cell_value(cell)) for col, cell in raw_chunk]
                    raw_item = {'kind': 'row', 'sheet': target_sheet, 'row': phys_row, 'cells': dict(compact_pairs)}
                    if len(non_empty) > MAX_CELLS_PER_ROW_SLICE:
                        raw_item['col_span'] = f'{compact_pairs[0][0]}:{compact_pairs[-1][0]}'

                encoded_record = encode_compact(raw_item)
                record_id = record_identity(encoded_record)
                active_offset = fragment_offset if resume_fragment else 0
                active_record_id = fragment_record_id if active_offset else None
                if active_offset and active_record_id != record_id:
                    raise OutputViewError('Streaming fragment cursor no longer matches its record')

                def add_candidate(candidate, end_cell, row_number=phys_row, row_width=len(non_empty)):
                    probe_row, probe_cell, more = position_after(row_number, end_cell, row_width)
                    probe_items = [*items, candidate]
                    return fits(probe_items, probe_row, probe_cell, 0, None, more), probe_row, probe_cell, more

                # A first frame with a large workbook directory retries with just the selected sheet.
                if active_offset:
                    piece = largest_fragment(encoded_record, raw_item['kind'], record_id,
                                             active_offset, cell_index, len(raw_chunk))
                    if piece is None and not items and is_first and not compact_sheets:
                        compact_sheets = True
                        piece = largest_fragment(encoded_record, raw_item['kind'], record_id,
                                                 active_offset, cell_index, len(raw_chunk))
                    if piece is None:
                        raise OutputViewError('Streaming record fragment exceeds output budget; narrow --range or increase the output budget')
                    fragment_item, incomplete, probe_row, probe_cell, next_offset, next_id = piece
                    items.append(fragment_item)
                    if incomplete:
                        next_row, next_cell = phys_row, cell_index
                        fragment_offset, fragment_record_id = next_offset, next_id
                        stopped = True
                        break
                    cell_index += len(raw_chunk)
                    next_row, next_cell, fragment_offset, fragment_record_id = probe_row, probe_cell, 0, None
                else:
                    fits_candidate, probe_row, probe_cell, _ = add_candidate(raw_item, cell_index + len(raw_chunk))
                    if not fits_candidate and not items and is_first and not compact_sheets:
                        compact_sheets = True
                        fits_candidate, probe_row, probe_cell, _ = add_candidate(raw_item, cell_index + len(raw_chunk))
                    if fits_candidate:
                        items.append(raw_item)
                        cell_index += len(raw_chunk)
                        next_row, next_cell, fragment_offset, fragment_record_id = probe_row, probe_cell, 0, None
                    elif items:
                        next_row, next_cell, fragment_offset, fragment_record_id = phys_row, cell_index, 0, None
                        stopped = True
                        break
                    elif cell_layout == 'rows' and len(raw_chunk) > 1:
                        # Preserve every value while advancing by physical cell within an oversized row.
                        chunk_start = cell_index
                        for one_offset, (col, cell) in enumerate(raw_chunk):
                            one_item = {'kind': 'row', 'sheet': target_sheet, 'row': phys_row, 'cells': {col: _compact_cell_value(cell)}}
                            one_index = chunk_start + one_offset
                            one_record = encode_compact(one_item)
                            one_id = record_identity(one_record)
                            one_fits, one_row, one_cell, one_more = add_candidate(one_item, one_index + 1)
                            if not one_fits and not items and is_first and not compact_sheets:
                                compact_sheets = True
                                one_fits, one_row, one_cell, one_more = add_candidate(one_item, one_index + 1)
                            if one_fits:
                                items.append(one_item)
                                cell_index = one_index + 1
                                next_row, next_cell = one_row, one_cell
                                if len(items) >= page_size and one_more:
                                    stopped = True
                                    break
                                continue
                            if items:
                                # Retry this cell at the beginning of the next bounded page.
                                next_row, next_cell = phys_row, one_index
                                fragment_offset, fragment_record_id = 0, None
                                stopped = True
                                break
                            # The cell itself is indivisible by table structure; page its JSON text.
                            piece = largest_fragment(one_record, 'row', one_id, 0, one_index, 1)
                            if piece is None and is_first and not compact_sheets:
                                compact_sheets = True
                                piece = largest_fragment(one_record, 'row', one_id, 0, one_index, 1)
                            if piece is None:
                                raise OutputViewError('Single streaming cell exceeds output budget; narrow --range or increase the output budget')
                            fragment_item, incomplete, frag_row, frag_cell, next_offset, next_id = piece
                            items.append(fragment_item)
                            if incomplete:
                                next_row, next_cell = phys_row, one_index
                                fragment_offset, fragment_record_id = next_offset, next_id
                                stopped = True
                                break
                            cell_index = one_index + 1
                            next_row, next_cell = frag_row, frag_cell
                        if not stopped and cell_index >= len(non_empty):
                            next_row, next_cell, fragment_offset, fragment_record_id = phys_row + 1, 0, 0, None
                        if not stopped and len(items) >= page_size and (cell_index < len(non_empty) or phys_row < (r2 or phys_row)):
                            next_row, next_cell = (phys_row, cell_index) if cell_index < len(non_empty) else (phys_row + 1, 0)
                            stopped = True
                    else:
                        # One cell (or one metadata record) is too large as a normal JSON item.
                        piece = largest_fragment(encoded_record, raw_item['kind'], record_id,
                                                 0, cell_index, len(raw_chunk))
                        if piece is None and is_first and not compact_sheets:
                            compact_sheets = True
                            piece = largest_fragment(encoded_record, raw_item['kind'], record_id,
                                                     0, cell_index, len(raw_chunk))
                        if piece is None:
                            raise OutputViewError('Single streaming record exceeds output budget; narrow --range or increase the output budget')
                        fragment_item, incomplete, frag_row, frag_cell, next_offset, next_id = piece
                        items.append(fragment_item)
                        if incomplete:
                            next_row, next_cell = phys_row, cell_index
                            fragment_offset, fragment_record_id = next_offset, next_id
                            stopped = True
                            break
                        cell_index += len(raw_chunk)
                        next_row, next_cell, fragment_offset, fragment_record_id = frag_row, frag_cell, 0, None

                if stopped:
                    break
                if len(items) >= page_size:
                    more_within_row = cell_index < len(non_empty)
                    more_rows = r2 is None or phys_row < r2
                    if more_within_row or more_rows:
                        next_row, next_cell = (phys_row, cell_index) if more_within_row else (phys_row + 1, 0)
                        fragment_offset, fragment_record_id = 0, None
                        stopped = True
                        break
            if stopped:
                break
            next_row, next_cell, fragment_offset, fragment_record_id = phys_row + 1, 0, 0, None

        has_more = stopped
        final = make_view(items, next_row, next_cell, fragment_offset, fragment_record_id, has_more)
        final_text = encode_compact(final) + '\n'
        if len(final_text) > max_chars or (max_bytes is not None and len(final_text.encode('utf-8')) > max_bytes):
            raise OutputViewError('Final streaming page exceeds output budget')
        return final


def _build_streaming_view(
    source, digest, target_sheet, scope, sheets_meta, issues,
    items, next_row, next_cell, fragment_offset, record_id, has_more, continuation_args, is_first,
    compact_sheets=False,
):
    binding = hashlib.sha256(encode_compact(scope).encode('utf-8')).hexdigest()
    next_cursor = None
    if has_more:
        token = {
            'source': digest,
            'scope': binding,
            'next_row': next_row,
            'next_cell': next_cell,
            'fragment_offset': fragment_offset,
            'record_id': record_id,
            'revision': PROJECTION_REVISION,
            'schema': 'tl_xlsx_streaming_page_v1',
        }
        next_cursor = base64.urlsafe_b64encode(encode_compact(token).encode('utf-8')).decode('ascii')

    view = {
        'schema_version': 'tl_xlsx_content_page_v1',
        'status': 'partial' if issues else 'ok',
        'partial': bool(issues),
        'mode': 'content_page',
        'parse_mode': 'streaming_sheet_slice',
        'format': Path(source).suffix.lower().lstrip('.') or 'xlsx',
        'source_sha256': digest,
        'projection_revision': PROJECTION_REVISION,
        'scope': scope,
        'sheets': (sheets_meta if is_first and not compact_sheets
                   else [item for item in sheets_meta if item.get('name') == target_sheet] or [{'name': target_sheet}]),
        'cell_value_coverage': 'streaming_slice_only_not_full_workbook',
        'omissions_affect_cell_values': False,
        'issues': issues,
        'returned_items': len(items),
        'has_more': has_more,
        'truncated': has_more,
        'next_arguments': [*continuation_args, '--cursor', next_cursor] if has_more else None,
        'items': items,
    }
    if is_first and compact_sheets:
        view['sheet_count'] = len(sheets_meta)
        view['sheet_coverage'] = 'selected_sheet_only_other_sheet_metadata_omitted_to_fit_output_budget'
    return view


def streaming_preview_region(data, source, *, sheet=None, cell_range=None, max_rows=10):
    """Return tl_xlsx_table_preview_v1 using openpyxl read_only=True for >200k-cell workbooks."""
    if type(max_rows) is not int or not 1 <= max_rows <= 50:
        raise ValueError('max-rows must be 1..50')
    protected = {}
    adapted = _validate_zip_and_xml_security(data, check_all_sheets=True, protected=protected)

    with io.BytesIO(adapted) as stream, managed_workbook(stream, read_only=True, data_only=False) as wb:
        if not wb.sheetnames:
            raise ValueError('Workbook has no worksheets')
        target_sheet = wb.sheetnames[0] if sheet is None else sheet
        if target_sheet not in wb.sheetnames:
            raise WorksheetSelectionError(target_sheet, wb.sheetnames)
        ws = wb[target_sheet]
        date1904 = bool(getattr(wb, 'epoch', None) and getattr(wb.epoch, 'year', 1904) == 1904)
        if cell_range is not None:
            r1, c1, r2, c2 = parse_range_bounds(cell_range)
        else:
            r1, c1 = 1, 1
            r2 = min(ws.max_row, max_rows) if ws.max_row is not None else max_rows
            c2 = min(ws.max_column, 64) if ws.max_column is not None else 64
        truncated_rows = False
        if r2 - r1 + 1 > max_rows:
            r2 = r1 + max_rows - 1
            truncated_rows = True
        truncated_cols = False
        if c2 - c1 + 1 > 64:
            c2 = c1 + 64 - 1
            truncated_cols = True

        columns = [_col_name(c) for c in range(c1, c2 + 1)]
        rows_out = []
        formula_cells = []
        blank_count = 0
        with closing(_worksheet_rows(data, ws, date1904, r1, r2, c1, c2, protected)) as window:
            for row_idx, row_cells in window:
                row_map = {}
                for column, converted in row_cells:
                    col_let = columns[column - c1]
                    interp = converted.get('numeric_interpretation', {})
                    row_map[col_let] = interp['display_text'] if interp.get('kind') == 'duration' else converted['value']
                    if 'formula' in converted:
                        formula_cells.append({
                            'cell': f'{col_let}{row_idx}',
                            'formula': converted['formula']['text'],
                            'cached_value': converted['value'],
                            'cache_status': converted.get('cache_status', 'missing'),
                        })
                blank_count += len(columns) - len(row_map)
                rows_out.append({'row': row_idx, 'cells': row_map})
        return {
            'schema_version': 'tl_xlsx_table_preview_v1',
            'status': 'ok',
            'parse_mode': 'streaming_readonly',
            'sheet': target_sheet,
            'hidden_state': getattr(ws, 'sheet_state', 'visible') or 'visible',
            'window': f'{_col_name(c1)}{r1}:{_col_name(c2)}{r2}',
            'columns': columns,
            'rows': rows_out,
            'empty_positions_in_window': blank_count,
            'merges': [],
            'tables': [],
            'formula_cells': formula_cells,
            'frozen_panes': None,
            'truncated_rows': truncated_rows,
            'truncated_columns': truncated_cols,
            'note': 'Streaming read-only preview; merges/tables metadata omitted in oversized streaming mode.',
        }


def batch_summarize_files(
    paths,
    *,
    encoding='utf-8-sig',
    max_chars=DEFAULT_OUTPUT_BUDGET,
    max_bytes=DEFAULT_OUTPUT_BUDGET,
):
    """Summarize 1..16 spreadsheet files in a single process under bounded output budgets."""
    import csv
    _validate_budgets(1, max_chars, max_bytes)
    if not paths or len(paths) > MAX_BATCH_FILES:
        raise OutputViewError(f'batch-summary accepts 1..{MAX_BATCH_FILES} files')

    entries = []
    ok_count = 0
    partial_count = 0
    failed_count = 0

    for raw_path in paths:
        suffix = Path(raw_path).suffix.lower()
        try:
            if suffix in ('.wps', '.et', '.ett'):
                entries.append({'file': raw_path, 'status': 'unsupported',
                                'message': 'Proprietary WPS/ET format; use wps or et skill'})
                failed_count += 1
                continue
            if suffix not in ('.xlsx', '.xlsm', '.csv', '.tsv'):
                entries.append({'file': raw_path, 'status': 'failed',
                                'message': 'Only .xlsx, .xlsm, .csv and .tsv are supported'})
                failed_count += 1
                continue
            data = snapshot(raw_path)
            digest = hashlib.sha256(data).hexdigest()
            if suffix in ('.csv', '.tsv'):
                delimiter = '\t' if suffix == '.tsv' else ','
                parsed = read_csv(raw_path, encoding, delimiter)
                rows = parsed.get('rows', [])
                max_cols = max((len(r) for r in rows), default=0)
                entries.append({
                    'file': raw_path,
                    'status': 'ok',
                    'format': suffix.lstrip('.'),
                    'source_sha256': digest,
                    'sheets': [{'name': Path(raw_path).stem or 'Sheet1', 'rows': len(rows), 'columns': max_cols}],
                })
                ok_count += 1
            else:
                summary = streaming_summary(data, raw_path, max_chars=max_chars, max_bytes=max_bytes)
                entries.append({
                    'file': raw_path,
                    'status': summary['status'],
                    'format': summary['format'],
                    'source_sha256': digest,
                    'date_system': summary['date_system'],
                    'sheets': summary['sheets'],
                })
                if summary['status'] == 'ok':
                    ok_count += 1
                else:
                    partial_count += 1
        except (ValueError, csv.Error, OSError, zipfile.BadZipFile, OutputViewError) as exc:
            entries.append({'file': raw_path, 'status': 'failed', 'message': str(exc)})
            failed_count += 1

    if ok_count == len(entries):
        overall = 'ok'
    elif ok_count > 0 or partial_count > 0:
        overall = 'partial'
    else:
        overall = 'failed'

    payload = {
        'schema_version': 'tl_xlsx_batch_summary_v1',
        'status': overall,
        'partial': overall == 'partial',
        'file_count': len(entries),
        'succeeded': ok_count,
        'partial_files': partial_count,
        'failed': failed_count,
        'files': entries,
    }
    text = encode_compact(payload) + '\n'
    if len(text) > max_chars or (max_bytes is not None and len(text.encode('utf-8')) > max_bytes):
        raise OutputViewError('Batch summary exceeds output budget; split file list or increase --max-output-chars')
    return payload
