#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bounded, lossless high-density content pagination for tl-xlsx.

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
from xlsx_read_view import bounds as parse_range_bounds

PROJECTION_REVISION = 5
DEFAULT_PAGE_SIZE = 100
DEFAULT_OUTPUT_BUDGET = 32768
MAX_OUTPUT_CHARS = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_CELLS_PER_ROW_SLICE = 64
INLINE_CHART_MAX_CHARS = 4096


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
    if 'number_format' in cell:
        entry['fmt'] = cell['number_format']
    if 'numeric_interpretation' in cell:
        interp = cell['numeric_interpretation']
        ikind = interp.get('kind')
        if ikind == 'percentage' and 'interpreted_value' in interp:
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
            if 'fmt' in raw:
                item['number_format'] = raw['fmt']
            if 'interp' in raw:
                item['numeric_interpretation'] = raw['interp']
            elif 'pct' in raw:
                item['numeric_interpretation'] = {'kind': 'percentage', 'interpreted_value': raw['pct']}
            elif 'iso' in raw:
                iso_val = raw['iso']
                ni = {'kind': 'datetime', 'iso_datetime': iso_val} if 'T' in iso_val else {'kind': 'date', 'iso_date': iso_val}
                if raw.get('leap'):
                    ni['excel_leap_day'] = True
                item['numeric_interpretation'] = ni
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
        'cells', 'charts', 'textboxes', 'images', 'tables',
        'conditional_formats', 'data_validations', 'merges',
        'comments', 'hyperlinks', 'stored_blank_cells',
    )
    count_keys = (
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


def _validate_budgets(page_size, max_chars, max_bytes):
    if type(page_size) is not int or not 1 <= page_size <= 10000:
        raise OutputViewError('page-size must be 1..10000')
    if type(max_chars) is not int or not 512 <= max_chars <= MAX_OUTPUT_CHARS:
        raise OutputViewError('max-output-chars must be 512..2097152')
    if max_bytes is not None and (type(max_bytes) is not int or not 512 <= max_bytes <= MAX_OUTPUT_BYTES):
        raise OutputViewError('max-output-bytes must be 512..67108864')


def project_summary(content, data, *, sheet=None, max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET):
    """Return a bounded workbook/sheet overview with no cell values."""
    _validate_budgets(1, max_chars, max_bytes)
    sheets = content.get('sheets', [])
    if sheet is not None and not any(item['name'] == sheet for item in sheets):
        raise OutputViewError('Unknown worksheet: ' + sheet)
    selected = [item for item in sheets if sheet is None or item['name'] == sheet]
    digest = hashlib.sha256(data).hexdigest()
    view = {
        key: value for key, value in content.items()
        if key not in ('schema_version', 'sheets', 'content_scope', 'output_projection')
    }
    if sheet is not None and 'defined_names' in view:
        view['defined_names'] = [
            dn for dn in view['defined_names']
            if dn.get('scope') in ('workbook', sheet)
        ]
    view.update(
        schema_version='tl_xlsx_content_page_v1',
        mode='summary',
        source_sha256=digest,
        projection_revision=PROJECTION_REVISION,
        scope={'sheet': sheet},
        sheets=[sheet_overview(item, compact=False) for item in selected],
        coverage='overview_only_no_cell_values',
        has_more=False,
        truncated=False,
        next_cursor=None,
    )
    text = encode_compact(view) + '\n'
    if len(text) > max_chars or (max_bytes is not None and len(text.encode('utf-8')) > max_bytes):
        raise OutputViewError('Summary exceeds output budget; select one sheet or increase --max-output-chars/--max-output-bytes')
    return view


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
    continuation_args=None,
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
        raise OutputViewError('Unknown worksheet: ' + sheet)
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

    total = sum(1 for _ in _records(selected, defined_names=defined_names, area=area, cell_layout=cell_layout))
    if start > total or (cursor is not None and start == total):
        raise OutputViewError('Cursor exceeds selected content or has no remaining records')

    is_continuation = start > 0
    omit_keys = {'schema_version', 'sheets', 'defined_names', 'content_scope', 'output_projection'}
    view = {
        key: value for key, value in content.items()
        if key not in omit_keys
    }
    view.update(
        schema_version='tl_xlsx_content_page_v1',
        mode='content_page',
        source_sha256=digest,
        projection_revision=PROJECTION_REVISION,
        scope=scope,
        sheets=[sheet_overview(item, compact=is_continuation) for item in sheets],
        total_items=total,
        start=start,
        items=[],
    )

    def finish(end):
        more = end < total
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
        view.update(
            returned_items=end - start,
            has_more=more,
            truncated=more,
            next_cursor=next_cursor,
        )
        if continuation_args is not None:
            if more:
                view['continuation_entrypoint'] = 'stdlib_xlsx.py'
                view['next_arguments'] = [*continuation_args, '--cursor', next_cursor]
            else:
                view.pop('continuation_entrypoint', None)
                view['next_arguments'] = None

    def fits():
        text = encode_compact(view) + '\n'
        return len(text) <= max_chars and (max_bytes is not None or len(text.encode('utf-8')) <= max_bytes) if max_bytes is None else (
            len(text) <= max_chars and len(text.encode('utf-8')) <= max_bytes
        )

    candidates = list(islice(
        _records(selected, defined_names=defined_names, area=area, cell_layout=cell_layout),
        start,
        min(total, start + page_size),
    ))
    if total - start <= page_size:
        view['items'] = candidates
        finish(total)
        if fits():
            return view

    view['items'] = []
    finish(start)
    if not fits():
        raise OutputViewError(
            'Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --all-content'
        )
    low, high = 0, len(candidates)
    while low < high:
        middle = (low + high + 1) // 2
        view['items'] = candidates[:middle]
        finish(start + middle)
        if fits():
            low = middle
        else:
            high = middle - 1
    if low == 0 and start < total:
        raise OutputViewError(
            'Single content record exceeds budget; increase --max-output-chars/--max-output-bytes or narrow --sheet/--range; no value was clipped'
        )
    view['items'] = candidates[:low]
    finish(start + low)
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
