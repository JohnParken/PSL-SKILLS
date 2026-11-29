#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Streaming read-only adapter for oversized (>200k cells) workbooks and batch multi-file summaries.

Enforces the same ZIP/Expat no-DTD/no-entity security gates before invoking
openpyxl(read_only=True), then streams only requested sheets/ranges without
materializing the entire workbook in memory.
"""
import base64
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re
import warnings
import zipfile

from stdlib_xlsx import MAX_BYTES, MAX_MEMBERS, address, read_csv
from tl_content import MAX_CELLS, _interpret_number, validate_openpyxl_input
from tl_content_page import (
    DEFAULT_OUTPUT_BUDGET, DEFAULT_PAGE_SIZE, MAX_CELLS_PER_ROW_SLICE,
    SUMMARY_PREVIEW_COLUMNS, OutputViewError, _compact_cell_value, _validate_budgets,
    encode_compact, page_summary, summary_preview, summary_sheet,
)
from xlsx_read_view import bounds as parse_range_bounds, snapshot
from xlsx_xml import parse_xml

PROJECTION_REVISION = 4
MAX_BATCH_FILES = 16


def _col_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _validate_zip_and_xml_security(data, source, *, check_all_sheets=True):
    """Validate ZIP limits, encrypted/strict OOXML rejection, and Expat no-DTD XML gates."""
    with zipfile.ZipFile(io.BytesIO(data), 'r') as pkg:
        infos = pkg.infolist()
        if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_BYTES:
            raise ValueError('Workbook exceeds member or uncompressed byte limit')
        names = {info.filename for info in infos}
        if 'EncryptedPackage' in names or 'EncryptionInfo' in names:
            raise ValueError('Encrypted workbooks are not supported')
        if check_all_sheets:
            for info in infos:
                if info.filename.lower().endswith(('.xml', '.rels')):
                    parse_xml(pkg.read(info.filename))
        else:
            for name in infos:
                fn = name.filename
                if fn.startswith('xl/worksheets/sheet') and fn.endswith('.xml'):
                    continue
                if fn.lower().endswith(('.xml', '.rels')):
                    parse_xml(pkg.read(fn))


def _validate_target_sheet_xml(data, sheet_index_1based):
    """Run Expat no-DTD XML check on the specific target worksheet XML."""
    target = f'xl/worksheets/sheet{sheet_index_1based}.xml'
    with zipfile.ZipFile(io.BytesIO(data), 'r') as pkg:
        if target in pkg.namelist():
            parse_xml(pkg.read(target))


def _cell_from_openpyxl(cell_obj, date1904):
    """Convert an openpyxl ReadOnlyCell into tl_xlsx_content_v1 cell dict."""
    val = cell_obj.value
    data_type = getattr(cell_obj, 'data_type', None) or 's'
    fmt = getattr(cell_obj, 'number_format', None)

    if isinstance(val, str) and val.startswith('='):
        item = {'type': 'str', 'value': None, 'formula': {'text': val[1:], 'cache_may_be_stale': True},
                'cache_status': 'missing'}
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

    if isinstance(fmt, str) and fmt and fmt != 'General':
        item['number_format'] = fmt
        if item['type'] == 'n':
            try:
                interp = _interpret_number(Decimal(item['value']), fmt, date1904)
                if interp is not None:
                    item['numeric_interpretation'] = interp
            except InvalidOperation:
                pass
    return item


def streaming_summary(data, source, *, sheet=None, cursor=None, continuation_args=None,
                      max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET,
                      preview_rows=None, visible_only=False):
    """Return bounded workbook/sheet overview using openpyxl read_only=True (handles >200k-cell workbooks)."""
    _validate_budgets(1, max_chars, max_bytes)
    if preview_rows is not None and visible_only:
        raise OutputViewError('Streaming summary previews do not support --visible-only; remove --preview-rows')
    _validate_zip_and_xml_security(data, source, check_all_sheets=True)
    digest = hashlib.sha256(data).hexdigest()

    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        date1904 = bool(getattr(wb, 'epoch', None) and getattr(wb.epoch, 'year', 1900) == 1904)
        if sheet is not None and sheet not in wb.sheetnames:
            raise OutputViewError('Unknown worksheet: ' + sheet)
        sheets_out = []
        for sname in wb.sheetnames:
            if sheet is not None and sname != sheet:
                continue
            ws = wb[sname]
            try:
                dim = ws.calculate_dimension(force=False)
            except Exception:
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
                window = wb[target].iter_rows(min_row=1, max_row=preview_rows, min_col=1, max_col=len(SUMMARY_PREVIEW_COLUMNS))
                try:
                    cells = ((f'{col}{row}', _cell_from_openpyxl(cell, date1904))
                             for row, values in enumerate(window, 1)
                             for col, cell in zip(SUMMARY_PREVIEW_COLUMNS, values) if cell.value is not None)
                    preview = summary_preview(target, preview_rows, cells)
                finally:
                    window.close()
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
    finally:
        wb.close()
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
        return start_row
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError('Cursor too long')
        token = json.loads(base64.b64decode(cursor.encode('ascii'), altchars=b'-_', validate=True))
        if (not isinstance(token, dict)
                or set(token) != {'source', 'scope', 'next_row', 'revision', 'schema'}
                or token['schema'] != 'tl_xlsx_streaming_page_v1'
                or token['revision'] != PROJECTION_REVISION
                or token['source'] != digest
                or token['scope'] != binding
                or type(token['next_row']) is not int
                or token['next_row'] < start_row):
            raise ValueError('Cursor mismatch')
        return token['next_row']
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
    continuation_args,
):
    """Stream one bounded page from a single worksheet (supports >200k-cell workbooks)."""
    _validate_budgets(page_size, max_chars, max_bytes)
    if cell_layout not in ('rows', 'cells'):
        raise OutputViewError('cell_layout must be rows or cells')
    if cell_range is not None and sheet is None:
        raise OutputViewError('--range requires an explicit --sheet')
    _validate_zip_and_xml_security(data, source, check_all_sheets=True)
    digest = hashlib.sha256(data).hexdigest()

    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        if not wb.sheetnames:
            raise OutputViewError('Workbook has no worksheets')
        target_sheet = wb.sheetnames[0] if sheet is None else sheet
        if target_sheet not in wb.sheetnames:
            raise OutputViewError('Unknown worksheet: ' + target_sheet)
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
        }
        binding = hashlib.sha256(encode_compact(scope).encode('utf-8')).hexdigest()
        cur_start = _read_stream_cursor(cursor, digest, binding, r1)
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

        items = []
        last_emitted_row = cur_start - 1
        has_more = False
        row_iter = ws.iter_rows(min_row=cur_start, max_row=r2, min_col=c1, max_col=c2)
        for offset_row, row_cells in enumerate(row_iter):
            phys_row = cur_start + offset_row
            non_empty = []
            for offset_col, cell_obj in enumerate(row_cells):
                if cell_obj.value is None:
                    continue
                col_idx = c1 + offset_col
                col_let = _col_name(col_idx)
                converted = _cell_from_openpyxl(cell_obj, date1904)
                non_empty.append((col_let, converted))
            if not non_empty:
                last_emitted_row = phys_row
                continue

            if cell_layout == 'cells':
                candidate_items = [
                    {'kind': 'cell', 'sheet': target_sheet, 'cell': f'{col_let}{phys_row}', 'data': cdata}
                    for col_let, cdata in non_empty
                ]
            else:
                compact_pairs = [(col_let, _compact_cell_value(cdata)) for col_let, cdata in non_empty]
                candidate_items = []
                for start_i in range(0, len(compact_pairs), MAX_CELLS_PER_ROW_SLICE):
                    chunk = compact_pairs[start_i:start_i + MAX_CELLS_PER_ROW_SLICE]
                    rec = {'kind': 'row', 'sheet': target_sheet, 'row': phys_row, 'cells': dict(chunk)}
                    if len(compact_pairs) > MAX_CELLS_PER_ROW_SLICE:
                        rec['col_span'] = f'{chunk[0][0]}:{chunk[-1][0]}'
                    candidate_items.append(rec)

            if len(items) + len(candidate_items) > page_size and items:
                has_more = True
                break
            test_items = items + candidate_items
            probe_view = _build_streaming_view(
                source, digest, target_sheet, scope, sheets_meta, issues,
                test_items, phys_row + 1, (r2 is None or phys_row < r2), continuation_args, cur_start == r1,
            )
            encoded = encode_compact(probe_view) + '\n'
            if len(encoded) > max_chars or (max_bytes is not None and len(encoded.encode('utf-8')) > max_bytes):
                if not items:
                    raise OutputViewError('Single streaming row exceeds output budget; narrow --range or increase --max-output-chars')
                has_more = True
                break
            items = test_items
            last_emitted_row = phys_row

        next_row = last_emitted_row + 1
        return _build_streaming_view(
            source, digest, target_sheet, scope, sheets_meta, issues,
            items, next_row, has_more, continuation_args, cur_start == r1,
        )
    finally:
        wb.close()


def _build_streaming_view(
    source, digest, target_sheet, scope, sheets_meta, issues,
    items, next_row, has_more, continuation_args, is_first,
):
    binding = hashlib.sha256(encode_compact(scope).encode('utf-8')).hexdigest()
    next_cursor = None
    if has_more:
        token = {
            'source': digest,
            'scope': binding,
            'next_row': next_row,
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
        'sheets': sheets_meta if is_first else [{'name': target_sheet}],
        'cell_value_coverage': 'streaming_slice_only_not_full_workbook',
        'omissions_affect_cell_values': False,
        'issues': issues,
        'returned_items': len(items),
        'has_more': has_more,
        'truncated': has_more,
        'next_arguments': [*continuation_args, '--cursor', next_cursor] if has_more else None,
        'items': items,
    }
    return view


def streaming_preview_region(data, source, *, sheet=None, cell_range=None, max_rows=10):
    """Return tl_xlsx_table_preview_v1 using openpyxl read_only=True for >200k-cell workbooks."""
    if type(max_rows) is not int or not 1 <= max_rows <= 50:
        raise ValueError('max-rows must be 1..50')
    _validate_zip_and_xml_security(data, source, check_all_sheets=True)

    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        if not wb.sheetnames:
            raise ValueError('Workbook has no worksheets')
        target_sheet = wb.sheetnames[0] if sheet is None else sheet
        if target_sheet not in wb.sheetnames:
            raise ValueError('Unknown worksheet: ' + str(sheet))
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
        for row_idx, row_cells in enumerate(ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2), start=r1):
            row_map = {}
            for col_offset, cell_obj in enumerate(row_cells):
                col_let = columns[col_offset]
                if cell_obj.value is None:
                    blank_count += 1
                    continue
                converted = _cell_from_openpyxl(cell_obj, date1904)
                row_map[col_let] = converted['value']
                if 'formula' in converted:
                    formula_cells.append({
                        'cell': f'{col_let}{row_idx}',
                        'formula': converted['formula']['text'],
                        'cached_value': converted['value'],
                        'cache_status': converted.get('cache_status', 'missing'),
                    })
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
    finally:
        wb.close()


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
