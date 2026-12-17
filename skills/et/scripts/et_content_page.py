"""Bounded, lossless high-density content pages, not parser-time windows."""
import base64
from copy import deepcopy
import hashlib
from itertools import islice
import json
import re

from et_content import cell_bounds
from et_value_integrity import check_selection
from wps_biff8_headers import address
from wps_read_view import encoded, fail, position, validate_bytes

from tabular_context import context_records

PROJECTION_REVISION = 9
CACHE_TOKEN_PLACEHOLDER = '--cache-token=et1.' + ('0' * 32) + '.' + ('0' * 64)
DEFAULT_PAGE_SIZE = 100
DEFAULT_OUTPUT_BUDGET = 32768
MAX_CELLS_PER_ROW_SLICE = 64
MAX_RANGE_BATCH = 64
CELL_REF_RE = re.compile(r'^([A-Z]+)([1-9][0-9]*)$')
INT_INTERVAL_RE = re.compile(r'^([1-9][0-9]*)(?::([1-9][0-9]*))?$')
COL_INTERVAL_RE = re.compile(r'^([A-Z]{1,3})(?::([A-Z]{1,3}))?$')
NI_EXTRA_KEYS = (
    'excel_leap_day', 'negative_date', 'currency', 'currency_symbol', 'currency_code',
    'unit', 'multiplier', 'scale_divisor', 'decimal_places', 'max_denominator',
    'time_seconds', 'iso_date', 'iso_datetime', 'reason',
)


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


def _col_num(letters):
    col = 0
    for ch in letters:
        col = col * 26 + ord(ch) - 64
    return col


def _parse_range_bounds(cell_range):
    if not isinstance(cell_range, str) or not cell_range or len(cell_range) > 40:
        fail('Invalid --range; expected A1 or A1:Z99')
    parts = cell_range.split(':')
    if len(parts) not in (1, 2):
        fail('Invalid --range; expected A1 or A1:Z99')
    try:
        r1, c1 = address(parts[0])
        r2, c2 = address(parts[-1])
    except ValueError as exc:
        fail(str(exc))
    if r1 > r2 or c1 > c2:
        fail('Reversed --range bounds')
    return (r1, c1, r2, c2)


def _in_area(ref, area):
    if area is None:
        return True
    try:
        row, col = position(ref)
    except (TypeError, ValueError):
        return True
    return area[0] <= row <= area[2] and area[1] <= col <= area[3]


def _merge_range_str(item):
    if isinstance(item, dict):
        return item.get('range') or item.get('ref')
    return item


def _range_overlaps(ref_range, area):
    if area is None:
        return True
    if not isinstance(ref_range, str) or not ref_range:
        return True
    parts = ref_range.split(':')
    try:
        r1, c1 = position(parts[0])
        r2, c2 = position(parts[-1])
    except (TypeError, ValueError):
        return True
    return not (r2 < area[0] or r1 > area[2] or c2 < area[1] or c1 > area[3])


def _is_hidden_sheet(sheet):
    return sheet.get('hidden_state') not in (None, 0, 'visible')


def _parse_int_intervals(specs):
    intervals = []
    for item in specs or ():
        match = INT_INTERVAL_RE.fullmatch(str(item))
        if match:
            start = int(match[1])
            end = int(match[2]) if match[2] else start
            intervals.append((start, end))
    return intervals


def _parse_col_intervals(specs):
    intervals = []
    for item in specs or ():
        match = COL_INTERVAL_RE.fullmatch(str(item))
        if match:
            start = _col_num(match[1])
            end = _col_num(match[2]) if match[2] else start
            intervals.append((start, end))
    return intervals


def _in_intervals(value, intervals):
    return any(start <= value <= end for start, end in intervals)


def _hidden_filters(sheet):
    return _parse_int_intervals(sheet.get('hidden_rows')), _parse_col_intervals(sheet.get('hidden_cols'))


def sheet_overview(sheet, *, compact=False):
    """Count saved cells, including compressed explicit blanks without expanding them."""
    blanks = sheet.get('stored_blank_cells', {}).get('count', 0)
    non_blank_range = cell_bounds(sheet.get('cells', {}))
    if compact:
        result = {'name': sheet['name'], 'stored_cells': len(sheet['cells']) + blanks}
        if non_blank_range is not None:
            result['non_blank_range'] = non_blank_range
        if _is_hidden_sheet(sheet):
            result['hidden_state'] = sheet['hidden_state']
        if sheet.get('read_status') not in (None, 'read'):
            result['read_status'] = sheet['read_status']
        if sheet.get('coordinates_verified') is False:
            result['coordinates_verified'] = False
        charts_cnt = len(sheet.get('charts', []))
        if sheet.get('text_boxes'):
            result['text_boxes'] = len(sheet['text_boxes'])
        if charts_cnt:
            result['charts'] = charts_cnt
        if blanks:
            result['stored_blank_cells'] = blanks
        return result
    result = {'name': sheet['name'], 'stored_cells': len(sheet['cells']) + blanks,
              'returned_cell_records': len(sheet['cells']), 'stored_blank_cells': blanks,
              'charts': len(sheet.get('charts', []))}
    if sheet.get('text_boxes'):
        result['text_boxes'] = len(sheet['text_boxes'])
    if non_blank_range is not None:
        result['non_blank_range'] = non_blank_range
    for key in ('hidden_state', 'read_status', 'coordinates_verified', 'coordinate_basis'):
        if key in sheet:
            result[key] = sheet[key]
    return result


def _contains_list(value):
    if isinstance(value, list):
        return True
    return isinstance(value, dict) and any(_contains_list(item) for item in value.values())


def _fragments(value, path=()):
    """Keep semantic objects together; split nested lists without clipping fields.

    Paths are within one chart, not XML paths. Empty lists/dicts remain explicit.
    Assigning each data value at its path reconstructs the saved content object.
    """
    if not value or not _contains_list(value):
        yield list(path), value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _fragments(item, (*path, index))
    else:
        for key, item in value.items():
            yield from _fragments(item, (*path, key))


def _default_rounding(kind):
    return 'half_up_to_second' if kind in ('date', 'datetime', 'time') else 'half_up'


def _compact_ni(ni, cell_value, root_date_system):
    if ni.get('status') == 'interpreted':
        kind = ni.get('kind', 'unknown')
        compact = {'k': kind}
        if 'interpreted_value' in ni and ni['interpreted_value'] != cell_value:
            compact['iv'] = ni['interpreted_value']
        if ('display_text' in ni and ni['display_text'] != ni.get('interpreted_value')
                and ni['display_text'] != cell_value):
            compact['dt'] = ni['display_text']
        if 'format_code' in ni:
            compact['fc_raw'] = ni['format_code']
        if 'date_system' in ni and ni['date_system'] != root_date_system:
            compact['date_system'] = ni['date_system']
        if 'rounding' in ni and ni['rounding'] != _default_rounding(kind):
            compact['rounding'] = ni['rounding']
        if ni.get('valid_gregorian_date') is False:
            compact['valid_gregorian_date'] = False
        if ni.get('confidence') and ni['confidence'] != 'limited_format_subset':
            compact['confidence'] = ni['confidence']
        for key in NI_EXTRA_KEYS:
            if key in ni:
                compact[key] = ni[key]
        return compact
    compact = {'status': ni.get('status', 'unknown')}
    if ni.get('kind') and ni['kind'] != 'unknown':
        compact['k'] = ni['kind']
    if 'reason' in ni:
        compact['reason'] = ni['reason']
    if 'format_code' in ni:
        compact['fc_raw'] = ni['format_code']
    if 'date_system' in ni and ni['date_system'] != root_date_system:
        compact['date_system'] = ni['date_system']
    if 'confidence' in ni and ni['confidence'] != 'limited_format_subset':
        compact['confidence'] = ni['confidence']
    return compact


def _compact_cell_value(cell, root_date_system):
    """Losslessly compress one cell dict without dropping saved precision or warnings."""
    kind = cell['type']
    val = cell.get('value')
    extra_keys = {k for k in cell if k not in ('type', 'value', 'cache_status', 'error_code', 'formula', 'numeric_interpretation')}
    if cell.get('error_code') is not None:
        extra_keys.add('error_code')
    has_cache = 'cache_status' in cell and cell['cache_status'] != 'not_applicable'
    if not extra_keys and 'formula' not in cell and 'numeric_interpretation' not in cell and not has_cache:
        if kind == 'text' and isinstance(val, str):
            return val
        if kind == 'boolean' and isinstance(val, bool):
            return val
    entry = {'t': kind, 'v': val}
    if 'formula' in cell:
        formula = cell['formula']
        if isinstance(formula, dict):
            ft = formula.get('text') or formula.get('formula_text')
            if ft:
                entry['f'] = ft
            entry['cache'] = cell.get('cache_status', 'unverified')
            if formula.get('needs_recalculation_flag') is True:
                entry['recalc'] = True
            fmeta = {k: v for k, v in formula.items()
                     if k not in ('text', 'formula_text', 'cache_may_be_stale', 'needs_recalculation_flag')}
            if fmeta:
                entry['formula_meta'] = fmeta
        else:
            entry['f'] = formula
            entry['cache'] = cell.get('cache_status', 'unverified')
    elif has_cache:
        entry['cache'] = cell['cache_status']
    if isinstance(cell.get('numeric_interpretation'), dict):
        entry['ni'] = _compact_ni(cell['numeric_interpretation'], val, root_date_system)
    for key in sorted(extra_keys):
        entry[key] = cell[key]
    return entry


def expand_row_cells(row_record, *, format_codes=None, date_system='1900'):
    """Expand one compact `row` record back into {A1_ref: cell_dict}."""
    row_num = row_record['row']
    codes = format_codes or {}
    expanded = {}
    for col_letters, raw in row_record['cells'].items():
        ref = f'{col_letters}{row_num}'
        if isinstance(raw, str):
            expanded[ref] = {'type': 'text', 'value': raw, 'cache_status': 'not_applicable'}
            continue
        if isinstance(raw, bool):
            expanded[ref] = {'type': 'boolean', 'value': raw, 'cache_status': 'not_applicable'}
            continue
        cell = {'type': raw['t'], 'value': raw.get('v')}
        if 'f' in raw or 'formula_meta' in raw:
            formula = {'cache_may_be_stale': True}
            if 'f' in raw:
                formula['text'] = raw['f']
            if 'recalc' in raw:
                formula['needs_recalculation_flag'] = raw['recalc']
            if isinstance(raw.get('formula_meta'), dict):
                formula.update(raw['formula_meta'])
            cell['formula'] = formula
            cell['cache_status'] = raw.get('cache', 'unverified')
        else:
            cell['cache_status'] = raw.get('cache', 'not_applicable')
        if 'ni' in raw:
            cni = raw['ni']
            status = cni.get('status', 'interpreted')
            kind = cni.get('k', 'unknown')
            ni = {'status': status, 'kind': kind, 'date_system': cni.get('date_system', date_system),
                  'confidence': cni.get('confidence', 'limited_format_subset'), 'not_excel_rendering': True}
            if 'fc' in cni:
                ni['format_code'] = codes.get(cni['fc'], cni['fc'])
            elif 'fc_raw' in cni:
                ni['format_code'] = cni['fc_raw']
            if status == 'interpreted':
                ni['interpreted_value'] = cni['iv'] if 'iv' in cni else cell['value']
                if 'dt' in cni:
                    ni['display_text'] = cni['dt']
                ni['rounding'] = cni.get('rounding', _default_rounding(kind))
                if kind in ('date', 'datetime', 'time'):
                    ni['valid_gregorian_date'] = cni.get('valid_gregorian_date', True)
                    ni['display_locale_not_applied'] = True
                elif 'valid_gregorian_date' in cni:
                    ni['valid_gregorian_date'] = cni['valid_gregorian_date']
            for key in NI_EXTRA_KEYS:
                if key in cni:
                    ni[key] = cni[key]
            cell['numeric_interpretation'] = ni
        for key, value in raw.items():
            if key not in ('t', 'v', 'f', 'cache', 'recalc', 'formula_meta', 'ni'):
                cell[key] = value
        expanded[ref] = cell
    return expanded


def _cell_matches(cell, needle):
    for key in ('value', 'display_text', 'raw_value'):
        val = cell.get(key)
        if val is not None and needle in str(val).casefold():
            return True
    ni = cell.get('numeric_interpretation')
    if isinstance(ni, dict):
        for key in ('interpreted_value', 'display_text'):
            val = ni.get(key)
            if val is not None and needle in str(val).casefold():
                return True
    return False


def _value_matches(value, needle):
    return needle in json.dumps(value, ensure_ascii=False, default=str).casefold()


def _emit_row_slices(sheet_name, row_num, row_items):
    if len(row_items) <= MAX_CELLS_PER_ROW_SLICE:
        yield {'kind': 'row', 'sheet': sheet_name, 'row': row_num, 'cells': dict(row_items)}
        return
    for offset in range(0, len(row_items), MAX_CELLS_PER_ROW_SLICE):
        chunk = row_items[offset:offset + MAX_CELLS_PER_ROW_SLICE]
        yield {'kind': 'row', 'sheet': sheet_name, 'row': row_num,
               'col_span': f'{chunk[0][0]}:{chunk[-1][0]}', 'cells': dict(chunk)}


def _emit_batches(kind, sheet_name, values):
    for offset in range(0, len(values), MAX_RANGE_BATCH):
        yield {'kind': kind, 'sheet': sheet_name, 'ranges': values[offset:offset + MAX_RANGE_BATCH]}


def _cell_visible(ref, hidden_rows, hidden_cols):
    if not hidden_rows and not hidden_cols:
        return True
    row, col = position(ref)
    return not (_in_intervals(row, hidden_rows) or _in_intervals(col, hidden_cols))


def _annotation_in_view(item, area, hidden_rows, hidden_cols):
    ref = item.get('range') or item.get('cell')
    if not ref:
        return True
    if not hidden_rows and not hidden_cols:
        return _range_overlaps(ref, area)
    ends = ref.split(':')
    top, left = position(ends[0])
    bottom, right = position(ends[-1])
    if area is not None:
        top, left = max(top, area[0]), max(left, area[1])
        bottom, right = min(bottom, area[2]), min(right, area[3])
    # Saved intervals are sorted and coalesced by the content projection.
    return (top <= bottom and left <= right
            and not any(lo <= top and bottom <= hi for lo, hi in hidden_rows)
            and not any(lo <= left and right <= hi for lo, hi in hidden_cols))


def _records(sheets, *, area=None, visible_only=False, search=None, cell_layout='rows', root_date_system='1900'):
    needle = search.casefold() if search is not None else None
    list_keys = ('report_items', 'cells', 'text_boxes', 'charts', 'merges', 'comments', 'hyperlinks', 'stored_blank_cells')
    for sheet in sheets:
        if visible_only and _is_hidden_sheet(sheet):
            continue
        name = sheet['name']
        hidden_rows, hidden_cols = _hidden_filters(sheet) if visible_only else ([], [])
        sorted_refs = [
            ref for ref in sorted(sheet['cells'], key=position)
            if _in_area(ref, area) and (not visible_only or _cell_visible(ref, hidden_rows, hidden_cols))
        ]
        charts = [
            (index, chart) for index, chart in enumerate(sheet.get('charts', []))
            if area is None or not chart.get('anchor_cell') or _in_area(chart['anchor_cell'], area)
        ]
        merges = [
            rng for rng in (_merge_range_str(item) for item in sheet.get('merges', []))
            if _range_overlaps(rng, area)
        ] if needle is None else []
        comments = [
            item for item in sheet.get('comments', [])
            if _annotation_in_view(item, area, hidden_rows, hidden_cols)
            and (needle is None or _value_matches(item, needle))
        ]
        hyperlinks = [
            item for item in sheet.get('hyperlinks', [])
            if _annotation_in_view(item, area, hidden_rows, hidden_cols)
            and (needle is None or _value_matches(item, needle))
        ]
        blank_ranges = [
            rng for rng in sheet.get('stored_blank_cells', {}).get('ranges', [])
            if _range_overlaps(rng, area)
        ] if needle is None else []
        boxes = []
        for index, box in enumerate(sheet.get('text_boxes', [])):
            anchor = box.get('anchor_cell')
            if area is not None and (not anchor or not _in_area(anchor, area)):
                continue
            if visible_only and (box.get('hidden') or (anchor and not _cell_visible(anchor, hidden_rows, hidden_cols))):
                continue
            if needle is None or needle in box['text'].casefold():
                boxes.append((index, box))
        visible = (lambda ref, rows=hidden_rows, cols=hidden_cols: _cell_visible(ref, rows, cols)) if visible_only else None
        notes = list(context_records(sheet.get('report_items', []), area, _range_overlaps, visible=visible, search=needle))
        matched_chart_fragments = []
        for index, chart in charts:
            for path, value in _fragments(chart):
                if needle is None or _value_matches(value, needle):
                    matched_chart_fragments.append((index, path, value))
        if needle is not None:
            matched_rows = {position(ref)[0] for ref in sorted_refs if _cell_matches(sheet['cells'][ref], needle)}
            if cell_layout == 'cells':
                sorted_refs = [ref for ref in sorted_refs if _cell_matches(sheet['cells'][ref], needle)]
            else:
                sorted_refs = [ref for ref in sorted_refs if position(ref)[0] in matched_rows]
            if not (sorted_refs or notes or boxes or matched_chart_fragments or comments or hyperlinks):
                continue
        if cell_layout == 'cells':
            metadata = {key: value for key, value in sheet.items() if key not in list_keys}
            metadata['content_counts'] = {key: len(sheet.get(key, [])) for key in ('charts', 'merges', 'comments', 'hyperlinks')}
            if sheet.get('text_boxes'):
                metadata['content_counts']['text_boxes'] = len(sheet['text_boxes'])
            metadata['stored_blank_count'] = sheet.get('stored_blank_cells', {}).get('count', 0)
            yield {'kind': 'worksheet', 'sheet': name, 'data': metadata}
        else:
            metadata = {key: value for key, value in sheet.items() if key not in list_keys}
            counts = {key: len(sheet.get(key, [])) for key in ('charts', 'text_boxes', 'merges', 'comments', 'hyperlinks') if sheet.get(key)}
            if counts:
                metadata['content_counts'] = counts
            blank_cnt = sheet.get('stored_blank_cells', {}).get('count', 0)
            if blank_cnt:
                metadata['stored_blank_count'] = blank_cnt
            nb_range = cell_bounds(sheet.get('cells', {}))
            if nb_range is not None:
                metadata['non_blank_range'] = nb_range
            yield {'kind': 'worksheet', 'sheet': name, 'data': metadata}
        for item in notes:
            yield dict(item, sheet=name)
        for index, box in boxes:
            yield {'kind': 'text_box', 'sheet': name, 'index': index, 'data': box}
        for index, path, value in matched_chart_fragments:
            yield {'kind': 'chart_fragment', 'sheet': name, 'chart_index': index, 'path': path, 'data': value}
        if cell_layout == 'cells':
            for index, value in enumerate(merges):
                yield {'kind': 'merge', 'sheet': name, 'index': index, 'data': value}
            for index, value in enumerate(comments):
                yield {'kind': 'comment', 'sheet': name, 'index': index, 'data': value}
            for index, value in enumerate(hyperlinks):
                yield {'kind': 'hyperlink', 'sheet': name, 'index': index, 'data': value}
            for index, value in enumerate(blank_ranges):
                yield {'kind': 'blank_range', 'sheet': name, 'index': index, 'data': value}
            for ref in sorted_refs:
                yield {'kind': 'cell', 'sheet': name, 'cell': ref, 'data': sheet['cells'][ref]}
        else:
            if merges:
                yield from _emit_batches('merges', name, merges)
            for index, value in enumerate(comments):
                yield {'kind': 'comment', 'sheet': name, 'index': index, 'data': value}
            for index, value in enumerate(hyperlinks):
                yield {'kind': 'hyperlink', 'sheet': name, 'index': index, 'data': value}
            if blank_ranges:
                yield from _emit_batches('blank_ranges', name, blank_ranges)
            current_row, row_items = None, []
            for ref in sorted_refs:
                match = CELL_REF_RE.fullmatch(ref)
                col_str, row_num = match[1], int(match[2])
                if current_row is not None and row_num != current_row:
                    yield from _emit_row_slices(name, current_row, row_items)
                    row_items = []
                current_row = row_num
                row_items.append((col_str, _compact_cell_value(sheet['cells'][ref], root_date_system)))
            if row_items:
                yield from _emit_row_slices(name, current_row, row_items)


def _apply_page_formats(items):
    """Intern format_code strings only across items actually returned on this page."""
    fmt_to_id = {}
    id_to_fmt = {}
    has_ni = False
    rewritten = []
    for item in items:
        if item.get('kind') != 'row':
            rewritten.append(item)
            continue
        new_cells = {}
        changed = False
        for col, cell in item['cells'].items():
            if isinstance(cell, dict) and isinstance(cell.get('ni'), dict):
                has_ni = True
                ni = cell['ni']
                if 'fc_raw' in ni:
                    raw_fc = ni['fc_raw']
                    fid = fmt_to_id.get(raw_fc)
                    if fid is None:
                        fid = f'f{len(fmt_to_id)}'
                        fmt_to_id[raw_fc] = fid
                        id_to_fmt[fid] = raw_fc
                    new_ni = {k: v for k, v in ni.items() if k != 'fc_raw'}
                    new_ni['fc'] = fid
                    cell = {**cell, 'ni': new_ni}
                    changed = True
            new_cells[col] = cell
        rewritten.append({**item, 'cells': new_cells} if changed else item)
    return rewritten, id_to_fmt, has_ni


def _count_hidden(sheets):
    hidden_sheets = 0
    hidden_cells = 0
    for sheet in sheets:
        if _is_hidden_sheet(sheet):
            hidden_sheets += 1
            hidden_cells += len(sheet.get('cells', {}))
            continue
        hidden_rows, hidden_cols = _hidden_filters(sheet)
        if hidden_rows or hidden_cols:
            hidden_cells += sum(1 for ref in sheet.get('cells', {}) if not _cell_visible(ref, hidden_rows, hidden_cols))
    return {'sheets': hidden_sheets, 'cells': hidden_cells}


def _read_cursor(cursor, digest, binding):
    if cursor is None:
        return 0
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError()
        token = json.loads(base64.b64decode(cursor.encode('ascii'), altchars=b'-_', validate=True))
        if (not isinstance(token, dict) or set(token) != {'source', 'scope', 'next', 'revision', 'schema'}
                or token['schema'] != 'et_content_page_v1' or type(token['revision']) is not int
                or token['revision'] != PROJECTION_REVISION or token['source'] != digest or token['scope'] != binding
                or type(token['next']) is not int or token['next'] < 0):
            raise ValueError()
        return token['next']
    except (ValueError, TypeError, UnicodeError, KeyError):
        fail('Invalid content-page cursor or source/options changed; restart with --content-page')
    return 0


def _page_records(records, *, cell_layout, max_record_chars, max_record_bytes):
    """Split only records that cannot fit; fragments reconstruct one JSON record verbatim."""

    def record_fits(item):
        text = encoded(item)
        return (len(text) + 2 <= max_record_chars
                and len(text.encode('utf-8')) + 2 <= max_record_bytes)

    def fragments(item, record_index):
        text = encoded(item)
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
                fragment_text = encoded(fragment)
                if (len(fragment_text) + 2 <= max_record_chars
                        and len(fragment_text.encode('utf-8')) + 2 <= max_record_bytes):
                    best = fragment
                    low = middle + 1
                else:
                    high = middle - 1
            if best is None or not best['text']:
                fail('A record fragment cannot fit the output budget; increase --max-output-chars/--max-output-bytes')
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


def project(result, data, options, *, sheet=None, cell_range=None, page_size=DEFAULT_PAGE_SIZE, cursor=None,
            max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET, visible_only=False,
            search=None, cell_layout='rows', continuation_args=None):
    """Return a complete bounded JSON page; never claim source parsing is paged."""
    validate_bytes(max_bytes)
    if type(page_size) is not int or not 1 <= page_size <= 10000 or type(max_chars) is not int or not 512 <= max_chars <= 2097152:
        fail('page-size must be 1..10000; max-output-chars must be 512..2097152')
    if cell_layout not in ('rows', 'cells'):
        fail('cell_layout must be rows or cells')
    if cell_range is not None and sheet is None:
        fail('--range requires an explicit --sheet')
    area = _parse_range_bounds(cell_range) if cell_range is not None else None
    if search is not None and (not isinstance(search, str) or not 1 <= len(search) <= 200):
        fail('--search must be 1..200 characters')
    if result.get('status') not in ('ok', 'partial'):
        return result
    if result.get('schema_version') != 'et_content_v1':
        fail('Content pages require the content profile')
    sheets = result.get('sheets', [])
    if sheet is not None and not any(item['name'] == sheet for item in sheets):
        fail('Unknown worksheet')
    selected = [item for item in sheets if sheet is None or item['name'] == sheet]
    integrity = check_selection(result, selected[0], area) if area is not None else None
    root_date_system = result.get('date_system', '1900')
    digest = hashlib.sha256(data).hexdigest()
    scope = {'sheet': sheet, 'range': cell_range, 'page_size': page_size,
             'max_output_chars': max_chars, 'max_output_bytes': max_bytes,
             'visible_only': bool(visible_only), 'search': search,
             'cell_layout': cell_layout, 'parse_options': options}
    # Guard fragment offsets against changes in the diagnostic envelope of older pages.
    binding_scope = [scope, 'drawing_text_integrity_v3']
    binding = hashlib.sha256(encoded(binding_scope).encode('utf-8')).hexdigest()
    start = _read_cursor(cursor, digest, binding)
    rec_kwargs = dict(area=area, visible_only=bool(visible_only), search=search,
                      cell_layout=cell_layout, root_date_system=root_date_system)
    raw_total = sum(1 for _ in _records(selected, **rec_kwargs))
    actual_continuation_args = continuation_args
    sizing_continuation_args = _sizing_continuation_args(continuation_args)

    def make_view(page_start, total_items):
        is_continuation = page_start > 0
        omit_keys = {'schema_version', 'sheets', 'value_gap_index', 'source_schema_version', 'content_scope', 'output_projection'}
        if is_continuation:
            omit_keys.update(('value_read_summary', 'value_integrity', 'recovery_summary'))
        page = {key: deepcopy(value) for key, value in result.items() if key not in omit_keys}
        page.update(schema_version='et_content_page_v1', source_schema_version='et_content_v1',
                    original_schema_version=result.get('source_schema_version'), source_sha256=digest,
                    projection_revision=PROJECTION_REVISION, scope=scope,
                    parse_mode='full_parse_then_output_page',
                    sheets=[sheet_overview(item, compact=is_continuation) for item in sheets],
                    coverage='selected_content_records_only_not_full_workbook_or_rendered_view',
                    total_items=total_items, start=page_start, items=[])
        if integrity is not None:
            page['range_integrity'] = integrity
        if not is_continuation:
            source_scope = result.get('content_scope', {})
            page['content_scope'] = {key: source_scope[key] for key in ('not_rendered', 'formula_cache_freshness') if key in source_scope}
        if visible_only:
            page['omitted_hidden'] = _count_hidden(selected)
        if len(selected) > 1:
            page['cell_identity'] = ['source_sha256', 'sheet', 'row', 'column']
        return page

    def finish(page, page_start, total_items, end, raw_items, *, sizing=False):
        rewritten, id_to_fmt, has_ni = _apply_page_formats(raw_items)
        page['items'] = rewritten
        if has_ni:
            page['numeric_interpretation_defaults'] = {
                'status': 'interpreted', 'date_system': root_date_system,
                'confidence': 'limited_format_subset', 'not_excel_rendering': True,
                'rounding_by_kind': {'date_or_time': 'half_up_to_second', 'default': 'half_up'},
                'date_defaults': {'valid_gregorian_date': True, 'display_locale_not_applied': True},
            }
        else:
            page.pop('numeric_interpretation_defaults', None)
        if id_to_fmt:
            page['format_codes'] = id_to_fmt
        else:
            page.pop('format_codes', None)
        more = end < total_items
        token = {'source': digest, 'scope': binding, 'next': end, 'revision': PROJECTION_REVISION, 'schema': 'et_content_page_v1'}
        next_cursor = base64.urlsafe_b64encode(encoded(token).encode('utf-8')).decode('ascii') if more else None
        page.update(returned_items=end - page_start, has_more=more, truncated=more)
        if continuation_args is None:
            page['next_cursor'] = next_cursor  # Internal Python API retains its projection contract.
        else:
            args = sizing_continuation_args if sizing else actual_continuation_args
            page['next_arguments'] = [*(args or ()), '--cursor', next_cursor] if more else None

    def fits(page):
        text = encoded(page) + '\n'
        return len(text) <= max_chars and (max_bytes is None or len(text.encode('utf-8')) <= max_bytes)

    # Derive one deterministic per-record allowance from the largest (first-page) envelope.
    # This keeps row splitting and fragment offsets stable across every continuation page.
    base = make_view(0, raw_total)
    finish(base, 0, raw_total, 0, [], sizing=True)
    base_text = encoded(base) + '\n'
    if len(base_text) > max_chars or (max_bytes is not None and len(base_text.encode('utf-8')) > max_bytes):
        fail('Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --output FILE')
    max_record_chars = max_chars - len(base_text) - 128
    max_record_bytes = (max_bytes if max_bytes is not None else max_chars) - len(base_text.encode('utf-8')) - 128
    if max_record_chars < 1 or max_record_bytes < 1:
        fail('Content-page overview/diagnostics leave no room for a content record; increase the output budget')

    def records():
        return _page_records(_records(selected, **rec_kwargs), cell_layout=cell_layout,
                             max_record_chars=max_record_chars, max_record_bytes=max_record_bytes)

    total = sum(1 for _ in records())
    if start > total or (cursor is not None and start == total):
        fail('Cursor exceeds selected content or has no remaining records')
    view = make_view(start, total)
    finish(view, start, total, start, [])
    if not fits(view):
        fail('Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --output FILE')
    candidates = list(islice(records(), start, min(total, start + page_size)))
    if total - start <= page_size:
        finish(view, start, total, total, candidates)
        if fits(view):
            return view
    finish(view, start, total, start, [])
    if not fits(view):
        fail('Content-page overview/diagnostics exceed budget; increase --max-output-chars/--max-output-bytes or use --output FILE')
    low, high = 0, len(candidates)
    while low < high:
        middle = (low + high + 1) // 2
        finish(view, start, total, start + middle, candidates[:middle])
        if fits(view):
            low = middle
        else:
            high = middle - 1
    if low == 0 and start < total:
        fail('Single content record exceeds budget after lossless row splitting; increase --max-output-chars/--max-output-bytes or use --output FILE')
    finish(view, start, total, start + low, candidates[:low])
    return view
