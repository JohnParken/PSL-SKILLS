#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bounded, lossless high-density content pagination for tll-xlsx.

Projects tl_xlsx_content_v1 into dual-budgeted (Unicode chars + UTF-8 bytes)
pages with SHA-256 snapshot-bound cursors. By default (cell_layout='rows'),
same-row cells are grouped into compact lossless `row` records (eliminating
90%+ JSON key repetition and cutting multi-turn paging by ~6-10x on tables);
`--cell-items` restores one-record-per-cell (`kind='cell'`) when desired.
"""
import base64
import hashlib
from itertools import islice
import json
import re

from stdlib_xlsx import address
from xlsx_read_view import WorksheetSelectionError, bounds as parse_range_bounds

from tabular_context import context_records

PROJECTION_REVISION = 16
DEFAULT_PAGE_SIZE = 100
DEFAULT_OUTPUT_BUDGET = 32768
SUMMARY_OUTPUT_BUDGET = 4096
SUMMARY_PREVIEW_COLUMNS = "ABCDEFGH"
SUMMARY_PREVIEW_BUDGET = 1024
SUMMARY_PREVIEW_TEXT_CHARS = 80
MAX_OUTPUT_CHARS = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_CELLS_PER_ROW_SLICE = 64
INLINE_CHART_MAX_CHARS = 4096
CACHE_TOKEN_PLACEHOLDER = '--cache-token=tlx1.' + ('0' * 32) + '.' + ('0' * 64)


class OutputViewError(ValueError):
    """Raised when a bounded view/page cannot fit or has an invalid cursor."""


def encode_compact(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False, separators=(',', ':'))


def sheet_overview(sheet, *, compact=False):
    """Summarize one worksheet without returning cell values; omit zero object counts."""
    blanks = sheet.get('stored_blank_cells', {}).get('count', 0)
    result = {
        'name': sheet['name'],
        'stored_cells': len(sheet['cells']) + blanks,
    }
    if 'recovery_status' in sheet:
        result['recovery_status'] = sheet['recovery_status']
        if sheet['recovery_status'] == 'unreadable':
            result['stored_cells'] = None
    hidden_state = sheet.get('hidden_state', 'visible')
    if hidden_state != 'visible' or not compact:
        result['hidden_state'] = hidden_state
    if not compact:
        for key in ('dimension', 'frozen_panes', 'auto_filter'):
            if key in sheet:
                result[key] = sheet[key]
    for key in ('charts', 'textboxes', 'images', 'tables', 'conditional_formats', 'data_validations', 'merges', 'comments', 'hyperlinks'):
        cnt = len(sheet.get(key, []))
        if cnt:
            result[key] = cnt
    if blanks:
        result['stored_blank_cells'] = blanks
    return result


def _contains_list(value):
    if isinstance(value, list):
        return True
    return isinstance(value, dict) and any(_contains_list(item) for item in value.values())


def _fragments(value, path=()):
    """Split nested lists inside a chart object without clipping any field."""
    if not value or not _contains_list(value):
        yield list(path), value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _fragments(item, (*path, index))
    else:
        for key, item in value.items():
            yield from _fragments(item, (*path, key))


def _in_area(ref, area):
    if area is None:
        return True
    row, col = address(ref)
    return area[0] <= row <= area[2] and area[1] <= col <= area[3]


def _range_overlaps(ref_range, area):
    if area is None:
        return True
    parts = ref_range.split(':')
    r1, c1 = address(parts[0])
    r2, c2 = address(parts[-1])
    return not (r2 < area[0] or r1 > area[2] or c2 < area[1] or c1 > area[3])


def _compact_cell_value(cell):
    """Encode a cell losslessly for compact row records without repeating boilerplate keys."""
    kind = cell['type']
    val = cell['value']
    has_extra = any(k in cell for k in ('formula', 'number_format', 'numeric_interpretation', 'hidden'))
    if not has_extra:
        if kind in ('s', 'inlineStr') and isinstance(val, str):
            return val
        if kind == 'b' and isinstance(val, bool):
            return val
    entry = {'t': kind, 'v': val}
    if 'formula' in cell:
        entry['f'] = cell['formula']['text'] if isinstance(cell['formula'], dict) else cell['formula']
        entry['cache'] = cell.get('cache_status', 'unverified')
        if isinstance(cell['formula'], dict):
            metadata = {key: cell['formula'][key] for key in ('group', 'check', 'trust') if key in cell['formula']}
            check = metadata.get('check', {})
            if ':' in (entry['f'] or '') and check.get('status') == 'matched' and check['method'] == 'direct_decimal':
                entry['verified_decimal'] = metadata.pop('check')['calculated']
            if metadata:
                entry['formula_meta'] = metadata
    if 'number_format' in cell:
        entry['fmt'] = cell['number_format']
    if 'numeric_interpretation' in cell:
        interp = cell['numeric_interpretation']
        ikind = interp.get('kind')
        if ikind == 'date' and 'display_text' in interp:
            entry['display'] = interp['display_text']
        if ikind == 'number' and 'display_text' in interp:
            entry['display'] = interp['display_text']
        elif ikind == 'percentage' and 'interpreted_value' in interp:
            entry['pct'] = interp['interpreted_value']
        elif ikind == 'date' and 'iso_date' in interp:
            entry['iso'] = interp['iso_date']
            if interp.get('excel_leap_day'):
                entry['leap'] = True
        elif ikind == 'datetime' and 'iso_datetime' in interp:
            entry['iso'] = interp['iso_datetime']
            if interp.get('excel_leap_day'):
                entry['leap'] = True
        elif ikind == 'time' and 'display_text' in interp:
            entry['time'] = interp['display_text']
        elif ikind == 'duration' and 'display_text' in interp:
            entry['dur'] = interp['display_text']
        elif interp.get('negative_date'):
            entry['neg_date'] = True
        elif interp.get('excel_leap_day'):
            entry['leap'] = True
        else:
            entry['interp'] = interp
    if cell.get('hidden'):
        entry['hidden'] = True
    return entry


def expand_row_cells(row_record):
    """Helper to expand a compact `row` record back into {A1_ref: full_cell_dict}."""
    row_num = row_record['row']
    expanded = {}
    for col_letters, raw in row_record['cells'].items():
        ref = f'{col_letters}{row_num}'
        if isinstance(raw, str):
            expanded[ref] = {'type': 's', 'value': raw}
        elif isinstance(raw, bool):
            expanded[ref] = {'type': 'b', 'value': raw}
        elif isinstance(raw, dict):
            item = {'type': raw['t'], 'value': raw['v']}
            if 'f' in raw:
                item['formula'] = {'text': raw['f'], 'cache_may_be_stale': True}
                item['cache_status'] = raw.get('cache', 'unverified')
                if 'verified_decimal' in raw:
                    item['formula']['check'] = dict(status='matched', method='direct_decimal', calculated=raw['verified_decimal'])
                if 'formula_meta' in raw:
                    item['formula'].update(raw['formula_meta'])
            if 'fmt' in raw:
                item['number_format'] = raw['fmt']
            if 'interp' in raw:
                item['numeric_interpretation'] = raw['interp']
            elif 'pct' in raw:
                item['numeric_interpretation'] = {'kind': 'percentage', 'interpreted_value': raw['pct']}
            elif 'iso' in raw:
                iso_val = raw['iso']
                ni = {'kind': 'datetime', 'iso_datetime': iso_val} if 'T' in iso_val else {'kind': 'date', 'iso_date': iso_val}
                if 'display' in raw:
                    ni['display_text'] = raw['display']
                if raw.get('leap'):
                    ni['excel_leap_day'] = True
                item['numeric_interpretation'] = ni
            elif 'display' in raw:
                item['numeric_interpretation'] = dict(kind='number', display_text=raw['display'], not_excel_rendering=True)
            elif 'time' in raw:
                item['numeric_interpretation'] = {'kind': 'time', 'display_text': raw['time']}
            elif 'dur' in raw:
                item['numeric_interpretation'] = {'kind': 'duration', 'display_text': raw['dur']}
            elif raw.get('neg_date') or raw.get('leap'):
                ni = {'kind': 'date_or_time'}
                if raw.get('neg_date'):
                    ni['negative_date'] = True
                if raw.get('leap'):
                    ni['excel_leap_day'] = True
                item['numeric_interpretation'] = ni
            if raw.get('hidden'):
                item['hidden'] = True
            expanded[ref] = item
    return expanded


def _records(sheets, defined_names=(), area=None, cell_layout='rows'):
    list_keys = (
        'report_items',
        'cells', 'charts', 'textboxes', 'images', 'tables',
        'conditional_formats', 'data_validations', 'merges',
        'comments', 'hyperlinks', 'stored_blank_cells',
    )
    count_keys = (
        'report_items',
        'charts', 'textboxes', 'images', 'tables',
        'conditional_formats', 'data_validations', 'merges', 'comments', 'hyperlinks',
    )
    for sheet in sheets:
        name = sheet['name']
        metadata = {key: value for key, value in sheet.items() if key not in list_keys}
        counts = {key: len(sheet.get(key, [])) for key in count_keys if sheet.get(key)}
        if counts:
            metadata['content_counts'] = counts
        blank_count = sheet.get('stored_blank_cells', {}).get('count', 0)
        if blank_count:
            metadata['stored_blank_count'] = blank_count
        yield {'kind': 'worksheet', 'sheet': name, 'data': metadata}
        for item in context_records(sheet.get('report_items', []), area, _range_overlaps):
            yield dict(item, sheet=name)
        for index, tbl in enumerate(sheet.get('tables', [])):
            if not tbl.get('ref') or _range_overlaps(tbl['ref'], area):
                yield {'kind': 'table', 'sheet': name, 'index': index, 'data': tbl}
        for index, cf in enumerate(sheet.get('conditional_formats', [])):
            if not cf.get('sqref') or any(_range_overlaps(part, area) for part in cf['sqref'].split()):
                yield {'kind': 'conditional_format', 'sheet': name, 'index': index, 'data': cf}
        for index, dv in enumerate(sheet.get('data_validations', [])):
            if not dv.get('sqref') or any(_range_overlaps(part, area) for part in dv['sqref'].split()):
                yield {'kind': 'data_validation', 'sheet': name, 'index': index, 'data': dv}
        for index, box in enumerate(sheet.get('textboxes', [])):
            if area is None or not box.get('anchor_cell') or _in_area(box['anchor_cell'], area):
                yield {'kind': 'textbox', 'sheet': name, 'index': index, 'data': box}
        for index, img in enumerate(sheet.get('images', [])):
            if area is None or not img.get('anchor_cell') or _in_area(img['anchor_cell'], area):
                yield {'kind': 'image', 'sheet': name, 'index': index, 'data': img}
        for index, chart in enumerate(sheet.get('charts', [])):
            if area is not None and chart.get('anchor_cell') and not _in_area(chart['anchor_cell'], area):
                continue
            if len(encode_compact(chart)) <= INLINE_CHART_MAX_CHARS:
                yield {'kind': 'chart', 'sheet': name, 'chart_index': index, 'data': chart}
            else:
                for path, value in _fragments(chart):
                    yield {'kind': 'chart_fragment', 'sheet': name, 'chart_index': index, 'path': path, 'data': value}
        for index, value in enumerate(sheet.get('merges', [])):
            if _range_overlaps(value, area):
                yield {'kind': 'merge', 'sheet': name, 'index': index, 'data': value}
        for index, value in enumerate(sheet.get('comments', [])):
            if _in_area(value['cell'], area):
                yield {'kind': 'comment', 'sheet': name, 'index': index, 'data': value}
        for index, value in enumerate(sheet.get('hyperlinks', [])):
            if _in_area(value['cell'], area):
                yield {'kind': 'hyperlink', 'sheet': name, 'index': index, 'data': value}
        for index, value in enumerate(sheet.get('stored_blank_cells', {}).get('ranges', [])):
            if _range_overlaps(value, area):
                yield {'kind': 'blank_range', 'sheet': name, 'index': index, 'data': value}

        sorted_refs = [ref for ref in sorted(sheet['cells'], key=address) if _in_area(ref, area)]
        if cell_layout == 'cells':
            for ref in sorted_refs:
                yield {'kind': 'cell', 'sheet': name, 'cell': ref, 'data': sheet['cells'][ref]}
        else:
            current_row = None
            row_items = []
            for ref in sorted_refs:
                match = re.match(r'^([A-Z]+)([1-9][0-9]*)$', ref)
                col_str, row_num = match.group(1), int(match.group(2))
                if current_row is not None and row_num != current_row:
                    yield from _emit_row_slices(name, current_row, row_items)
                    row_items = []
                current_row = row_num
                row_items.append((col_str, _compact_cell_value(sheet['cells'][ref])))
            if row_items:
                yield from _emit_row_slices(name, current_row, row_items)

    if area is None:
        for index, dn in enumerate(defined_names):
            yield {'kind': 'defined_name', 'index': index, 'data': dn}


def _emit_row_slices(sheet_name, row_num, row_items):
    if len(row_items) <= MAX_CELLS_PER_ROW_SLICE:
        yield {'kind': 'row', 'sheet': sheet_name, 'row': row_num, 'cells': dict(row_items)}
        return
    for offset in range(0, len(row_items), MAX_CELLS_PER_ROW_SLICE):
        chunk = row_items[offset:offset + MAX_CELLS_PER_ROW_SLICE]
        yield {
            'kind': 'row',
            'sheet': sheet_name,
            'row': row_num,
            'col_span': f'{chunk[0][0]}:{chunk[-1][0]}',
            'cells': dict(chunk),
        }


def _read_cursor(cursor, digest, binding):
    if cursor is None:
        return 0
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError('Cursor too long')
        token = json.loads(base64.b64decode(cursor.encode('ascii'), altchars=b'-_', validate=True))
        if (not isinstance(token, dict)
                or set(token) != {'source', 'scope', 'next', 'revision', 'schema'}
                or token['schema'] != 'tl_xlsx_content_page_v1'
                or type(token['revision']) is not int
                or token['revision'] != PROJECTION_REVISION
                or token['source'] != digest
                or token['scope'] != binding
                or type(token['next']) is not int
                or token['next'] < 0):
            raise ValueError('Cursor mismatch')
        return token['next']
    except (ValueError, TypeError, UnicodeError, KeyError) as exc:
        raise OutputViewError(
            'Invalid content-page cursor or source/options changed; restart with --content-page'
        ) from exc


def _page_records(records, *, cell_layout, max_record_chars, max_record_bytes):
    """Split only records that cannot fit; fragments reconstruct one JSON record verbatim."""

    def record_fits(item):
        text = encode_compact(item)
        return (len(text) + 2 <= max_record_chars
                and len(text.encode('utf-8')) + 2 <= max_record_bytes)

    def fragments(item, record_index):
        text = encode_compact(item)
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]
        record_id = f'r{record_index}-{digest}'
        offset = 0
        while offset < len(text):
            low, high, best = 1, len(text) - offset, None
            while low <= high:
                middle = (low + high) // 2
                fragment = {
                    'kind': 'record_fragment', 'record_kind': item.get('kind', 'record'),
                    'record_id': record_id, 'offset': offset, 'total_chars': len(text),
                    'text': text[offset:offset + middle],
                }
                fragment_text = encode_compact(fragment)
                if (len(fragment_text) + 2 <= max_record_chars
                        and len(fragment_text.encode('utf-8')) + 2 <= max_record_bytes):
                    best = fragment
                    low = middle + 1
                else:
                    high = middle - 1
            if best is None or not best['text']:
                raise OutputViewError('A record fragment cannot fit the output budget; increase --max-output-chars/--max-output-bytes')
            yield best
            offset += len(best['text'])

    for record_index, item in enumerate(records):
        if record_fits(item):
            yield item
            continue
        if cell_layout == 'rows' and item.get('kind') == 'row' and item.get('cells'):
            for col, value in item['cells'].items():
                cell_record = {'kind': 'row', 'sheet': item['sheet'], 'row': item['row'], 'cells': {col: value}}
                if record_fits(cell_record):
                    yield cell_record
                else:
                    yield from fragments(cell_record, record_index)
            continue
        yield from fragments(item, record_index)


def _validate_budgets(page_size, max_chars, max_bytes):
    if type(page_size) is not int or not 1 <= page_size <= 10000:
        raise OutputViewError('page-size must be 1..10000')
    if type(max_chars) is not int or not 512 <= max_chars <= MAX_OUTPUT_CHARS:
        raise OutputViewError('max-output-chars must be 512..2097152')
    if max_bytes is not None and (type(max_bytes) is not int or not 512 <= max_bytes <= MAX_OUTPUT_BYTES):
        raise OutputViewError('max-output-bytes must be 512..67108864')


def _sizing_continuation_args(continuation_args):
    """Reserve a stable cache-token width while deriving record splits."""
    if continuation_args is None:
        return None
    normalized = []
    skip_value = False
    for arg in continuation_args:
        if skip_value:
            skip_value = False
            continue
        if arg == '--cache-token':
            skip_value = True
        elif not arg.startswith('--cache-token='):
            normalized.append(arg)
    normalized.append(CACHE_TOKEN_PLACEHOLDER)
    return normalized


def summary_preview(sheet, row_count, cells):
    """Project a small top-left sample; never treat formula caches as verified."""
    preview = {'sheet': sheet, 'range': f'A1:H{row_count}', 'cells': [], 'omitted_cells': 0}
    for ref, cell in cells:
        value = cell['value']
        if value is None and 'formula' not in cell:
            continue
        item = {'cell': ref, 'type': cell['type'], 'value': value}
        if isinstance(value, str) and len(value) > SUMMARY_PREVIEW_TEXT_CHARS:
            item['value'] = value[:SUMMARY_PREVIEW_TEXT_CHARS]
            item['value_truncated'] = True
        if 'formula' in cell:
            item['formula_cache_status'] = cell.get('cache_status', 'unverified')
        preview['cells'].append(item)
        if len(encode_compact(preview).encode('utf-8')) > SUMMARY_PREVIEW_BUDGET - 2:
            preview['cells'].pop()
            preview['omitted_cells'] += 1
    return preview


def _summary_preview_from_content(selected, row_count, sheet):
    target = next((item for item in selected if sheet is not None
                   or item.get('hidden_state', 'visible') == 'visible'), None)
    if target is None:
        return None
    refs = (f'{col}{row}' for row in range(1, row_count + 1) for col in SUMMARY_PREVIEW_COLUMNS)
    cells = target['cells']
    return summary_preview(target['name'], row_count, ((ref, cells[ref]) for ref in refs if ref in cells))


def page_summary(view, sheets, *, cursor=None, continuation_args, max_chars, max_bytes, preview=None):
    """Bound the CLI sheet directory independently of verbose content pages."""
    _validate_budgets(1, max_chars, max_bytes)
    char_limit = min(max_chars, SUMMARY_OUTPUT_BUDGET)
    byte_limit = min(max_bytes, SUMMARY_OUTPUT_BUDGET) if max_bytes is not None else SUMMARY_OUTPUT_BUDGET
    binding = hashlib.sha256(encode_compact({
        'mode': 'summary', 'options': continuation_args,
    }).encode('utf-8')).hexdigest()
    digest = view['source_sha256']
    try:
        start = _read_cursor(cursor, digest, binding)
        if cursor is not None and not 0 < start < len(sheets):
            raise ValueError('Invalid sheet directory offset')
    except ValueError as exc:
        raise OutputViewError('Invalid summary cursor or source/options changed; restart with --summary') from exc

    def response(end):
        more = end < len(sheets)
        replay = None
        if more:
            token = {'schema': 'tl_xlsx_content_page_v1', 'revision': PROJECTION_REVISION,
                     'source': digest, 'scope': binding, 'next': end}
            encoded = base64.urlsafe_b64encode(encode_compact(token).encode('utf-8')).decode('ascii')
            replay = [*continuation_args, '--cursor', encoded]
        return {**view, 'sheets': sheets[start:end], 'sheet_count': len(sheets), 'sheet_start': start,
                'has_more': more, 'truncated': more, 'next_arguments': replay}

    def fits(value):
        text = encode_compact(value) + '\n'
        return len(text) <= char_limit and len(text.encode('utf-8')) <= byte_limit

    def with_preview(page):
        if preview is None:
            return page
        candidate = {**page, 'coverage': 'overview_with_top_left_sample', 'preview': preview}
        if fits(candidate):
            return candidate
        note = {**page, 'preview_status': 'omitted_budget'}
        return note if fits(note) else page

    # Try the terminal page first: it does not carry the continuation token.
    final = response(len(sheets)) if len(sheets) - start <= 100 else None
    if final is not None and fits(final):
        return with_preview(final)
    low, high = start, min(start + 100, len(sheets) - 1)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(response(mid)):
            low = mid
        else:
            high = mid - 1
    if low <= start:
        raise OutputViewError('Summary budget cannot hold a sheet entry; use a larger output budget up to 4096')
    return with_preview(response(low))


def summary_sheet(name, hidden_state, dimension, *, max_row=None, max_column=None, stored_cells=None):
    """Keep exact names and compact dimensions; no cell values or object payloads."""
    if dimension and (max_row is None or max_column is None):
        try:
            _, _, max_row, max_column = parse_range_bounds(dimension)
        except (ValueError, TypeError):
            dimension = None
    row = {'name': name, 'max_row': max_row, 'max_column': max_column}
    if hidden_state not in (None, 'visible'):
        row['hidden_state'] = hidden_state
    if dimension:
        row['dimension'] = dimension
    if stored_cells is not None:
        row['stored_cells'] = stored_cells
    return row


def project_summary(content, data, *, sheet=None, cursor=None, continuation_args,
                    max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET, preview_rows=None):
    """Return compact workbook/sheet inventory with scoped counts and no detailed records."""
    sheets = content.get('sheets', [])
    selected = [item for item in sheets if sheet is None or item['name'] == sheet]
    if sheet is not None and not selected:
        raise WorksheetSelectionError(sheet, (item['name'] for item in sheets))
    names = content.get('defined_names', [])
    issue_count = sum(issue.get('count', 1) for issue in content.get('issues', []))
    view = {
        'schema_version': 'tl_xlsx_content_page_v1', 'mode': 'summary',
        'status': content.get('status', 'ok'), 'partial': content.get('partial', False),
        'format': content['format'], 'date_system': content['date_system'],
        'source_sha256': hashlib.sha256(data).hexdigest(), 'projection_revision': PROJECTION_REVISION,
        'scope': {'sheet': sheet}, 'coverage': 'overview_only_no_cell_values',
        'defined_name_count': sum(sheet is None or item.get('scope') in ('workbook', sheet) for item in names),
        'issue_count': issue_count,
    }
    if 'omitted_hidden' in content:
        view['omitted_hidden'] = content['omitted_hidden']
    rows = [summary_sheet(item['name'], item.get('hidden_state'), item.get('dimension'),
                          stored_cells=len(item['cells']) + item.get('stored_blank_cells', {}).get('count', 0))
            for item in selected]
    preview = _summary_preview_from_content(selected, preview_rows, sheet) if preview_rows and not cursor else None
    return page_summary(view, rows, cursor=cursor, continuation_args=continuation_args,
                        max_chars=max_chars, max_bytes=max_bytes, preview=preview)


def project_content_page(
    content,
    data,
    *,
    sheet=None,
    cell_range=None,
    page_size=DEFAULT_PAGE_SIZE,
    cursor=None,
    max_chars=DEFAULT_OUTPUT_BUDGET,
    max_bytes=DEFAULT_OUTPUT_BUDGET,
    visible_only=False,
    cell_layout='rows',
    continuation_args,
    parse_options=None,
):
    """Return one complete bounded JSON page of tl_xlsx_content_v1."""
    _validate_budgets(page_size, max_chars, max_bytes)
    if cell_layout not in ('rows', 'cells'):
        raise OutputViewError('cell_layout must be rows or cells')
    if cell_range is not None and sheet is None:
        raise OutputViewError('--range requires an explicit --sheet')
    area = parse_range_bounds(cell_range) if cell_range is not None else None
    if content.get('status') not in ('ok', 'partial'):
        return content
    if content.get('schema_version') != 'tl_xlsx_content_v1':
        raise OutputViewError('Content pages require tl_xlsx_content_v1')
    sheets = content.get('sheets', [])
    if sheet is not None and not any(item['name'] == sheet for item in sheets):
        raise WorksheetSelectionError(sheet, (item['name'] for item in sheets))
    selected = [item for item in sheets if sheet is None or item['name'] == sheet]
    defined_names = [
        dn for dn in content.get('defined_names', [])
        if sheet is None or dn.get('scope') in ('workbook', sheet)
    ]
    digest = hashlib.sha256(data).hexdigest()
    scope = {
        'sheet': sheet,
        'range': cell_range,
        'page_size': page_size,
        'max_output_chars': max_chars,
        'max_output_bytes': max_bytes,
        'visible_only': bool(visible_only),
        'cell_layout': cell_layout,
    }
    if parse_options is not None:
        if (not isinstance(parse_options, dict)
                or any(not isinstance(key, str) or not isinstance(value, str)
                       for key, value in parse_options.items())):
            raise OutputViewError('parse_options must map strings to strings')
        scope['parse_options'] = parse_options
    binding = hashlib.sha256(encode_compact(scope).encode('utf-8')).hexdigest()
    start = _read_cursor(cursor, digest, binding)

    def raw_records():
        return _records(selected, defined_names=defined_names, area=area, cell_layout=cell_layout)

    raw_total = sum(1 for _ in raw_records())
    actual_continuation_args = continuation_args
    sizing_continuation_args = _sizing_continuation_args(continuation_args)

    def make_view(page_start, total_items):
        is_continuation = page_start > 0
        omit_keys = {'schema_version', 'sheets', 'defined_names', 'content_scope', 'output_projection'}
        page = {key: value for key, value in content.items() if key not in omit_keys}
        page.update(
            schema_version='tl_xlsx_content_page_v1',
            mode='content_page',
            source_sha256=digest,
            projection_revision=PROJECTION_REVISION,
            scope=scope,
            sheets=[sheet_overview(item, compact=is_continuation) for item in sheets],
            total_items=total_items,
            start=page_start,
            items=[],
        )
        if len(selected) > 1:
            page['cell_identity'] = ['source_sha256', 'sheet', 'row', 'column']
        return page

    def finish(page, page_start, total_items, end, *, sizing=False):
        more = end < total_items
        token = {
            'source': digest,
            'scope': binding,
            'next': end,
            'revision': PROJECTION_REVISION,
            'schema': 'tl_xlsx_content_page_v1',
        }
        next_cursor = (
            base64.urlsafe_b64encode(encode_compact(token).encode('utf-8')).decode('ascii')
            if more else None
        )
        page.update(
            returned_items=end - page_start,
            has_more=more,
            truncated=more,
            next_arguments=[*((sizing_continuation_args if sizing else actual_continuation_args) or ()),
                            '--cursor', next_cursor] if more else None,
        )

    def fits(page):
        text = encode_compact(page) + '\n'
        return len(text) <= max_chars and (max_bytes is None or len(text.encode('utf-8')) <= max_bytes)

    # Derive one deterministic per-record allowance from the largest (first-page) envelope.
    # This keeps row splitting and fragment offsets stable across every continuation page.
    base = make_view(0, raw_total)
    finish(base, 0, raw_total, 0, sizing=True)
    base_text = encode_compact(base) + '\n'
    if len(base_text) > max_chars or (max_bytes is not None and len(base_text.encode('utf-8')) > max_bytes):
        raise OutputViewError(
            'Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --all-content'
        )
    max_record_chars = max_chars - len(base_text) - 128
    max_record_bytes = (max_bytes if max_bytes is not None else max_chars) - len(base_text.encode('utf-8')) - 128
    if max_record_chars < 1 or max_record_bytes < 1:
        raise OutputViewError('Content-page overview/diagnostics leave no room for a content record; increase the output budget')

    def records():
        return _page_records(raw_records(), cell_layout=cell_layout,
                             max_record_chars=max_record_chars, max_record_bytes=max_record_bytes)

    total = sum(1 for _ in records())
    if start > total or (cursor is not None and start == total):
        raise OutputViewError('Cursor exceeds selected content or has no remaining records')
    view = make_view(start, total)
    finish(view, start, total, start)
    if not fits(view):
        raise OutputViewError(
            'Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --all-content'
        )
    candidates = list(islice(records(), start, min(total, start + page_size)))
    if total - start <= page_size:
        view['items'] = candidates
        finish(view, start, total, total)
        if fits(view):
            return view

    view['items'] = []
    finish(view, start, total, start)
    if not fits(view):
        raise OutputViewError(
            'Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --all-content'
        )
    low, high = 0, len(candidates)
    while low < high:
        middle = (low + high + 1) // 2
        view['items'] = candidates[:middle]
        finish(view, start, total, start + middle)
        if fits(view):
            low = middle
        else:
            high = middle - 1
    if low == 0 and start < total:
        raise OutputViewError(
            'Single content record exceeds budget after lossless row splitting; increase --max-output-chars/--max-output-bytes or narrow --sheet/--range'
        )
    view['items'] = candidates[:low]
    finish(view, start, total, start + low)
    return view


def build_continuation_arguments(*, sheet=None, cell_range=None, page_size=DEFAULT_PAGE_SIZE,
                                 max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET,
                                 visible_only=False, cell_layout='rows', encoding=None):
    """Build safe argv continuation flags (no subcommand, no input path, no shell quoting)."""
    args = [
        '--content-page',
        '--page-size', str(page_size),
        '--max-output-chars', str(max_chars),
        '--max-output-bytes', str(max_bytes),
    ]
    if sheet is not None:
        args.append('--sheet=' + sheet)
    if cell_range is not None:
        args.extend(['--range', cell_range])
    if visible_only:
        args.append('--visible-only')
    if cell_layout == 'cells':
        args.append('--cell-items')
    if encoding is not None and encoding != 'utf-8-sig':
        args.extend(['--encoding', encoding])
    return args
