"""Content-first model output; diagnostic/raw contracts remain in --profile full."""
import json
import re

from tabular_sumrefs import formula_group, resolve_groups
from tabular_formula import sheet_levels

A1_REF_RE = re.compile(r'([A-Z]{1,3})([1-9][0-9]{0,6})')

ROOT_KEYS = ('status', 'partial', 'format', 'date_system', 'cell_value_coverage',
             'omissions_affect_cell_values', 'value_integrity', 'recovery_summary', 'sheet_coverage', 'cell_count',
             'coordinates_verified', 'coordinate_semantics', 'coordinate_basis', 'issues_truncated',
             'encoding', 'encoding_source', 'encoding_declaration_verified')
SHEET_KEYS = ('name', 'hidden_state', 'read_status', 'substream_type', 'merges',
              'coordinates_verified', 'coordinate_semantics', 'coordinate_basis', 'report_items', 'charts', 'text_boxes')
CELL_KEYS = ('type', 'value', 'cache_status', 'text_truncated', 'coordinates_verified',
             'coordinate_semantics', 'coordinate_basis', 'coordinate_verified', 'raw_value',
             'display_text', 'formula_text', 'error', 'error_code')
NUMBER_KEYS = ('status', 'kind', 'interpreted_value', 'display_text', 'date_system',
               'reason', 'format_code', 'date', 'time', 'iso_date', 'iso_datetime',
               'excel_leap_day', 'negative_date', 'currency', 'unit', 'rounding',
               'confidence', 'not_excel_rendering', 'valid_gregorian_date', 'time_seconds',
               'display_locale_not_applied', 'currency_symbol', 'currency_code',
               'multiplier', 'scale_divisor', 'decimal_places', 'max_denominator')
FORMULA_KEYS = ('text', 'cache_may_be_stale', 'expression_evaluated', 'status',
                'expression_status', 'text_status', 'reason', 'formula_text', 'needs_recalculation_flag')
LOCATION_KEYS = ('sheet', 'cell', 'range', 'stage')


def _pick(value, keys):
    return {key: value[key] for key in keys if key in value}


def _issues(result):
    """One compact entry per diagnostic code, never duplicate assessment events.

    Codes/counts are not severity filters: even unfamiliar safety/coverage gaps
    survive. At most two human-useful sheet/cell positions per code are returned;
    binary offsets, XML tags and relationship bookkeeping require full mode.
    """
    grouped = {}
    for issue in result.get('issues', []):
        if not isinstance(issue, dict):
            issue = {'code': 'unstructured_diagnostic', 'message': str(issue)}
        code = str(issue.get('code', 'reader_diagnostic'))
        entry = grouped.setdefault(code, {'code': code, 'count': 0})
        count = issue.get('count', 1)
        entry['count'] += count if isinstance(count, int) and count > 0 else 1
        if issue.get('message') and 'message' not in entry:
            entry['message'] = str(issue['message'])[:240]
        for key in ('cell_value_impact', 'severity'):
            if key in issue:
                previous = entry.get(key, issue[key])
                entry[key] = previous if previous == issue[key] else 'mixed'
        samples = [issue, *issue.get('samples', [])]
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            location = _pick(sample, LOCATION_KEYS)
            if location:
                locations = entry.setdefault('locations', [])
                if location not in locations and len(locations) < 2:
                    locations.append(location)
    return list(grouped.values())


def _attach_issues(output, source):
    """Keep every code, count and risk flag when verbose details crowd out the data."""
    issues = _issues(source)
    if len(json.dumps(issues, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > 8192:
        issues = [_pick(item, ('code', 'count', 'severity', 'cell_value_impact')) for item in issues]
        output['issue_details_omitted'] = True
    output['issues'] = issues


def _cell(cell):
    result = _pick(cell, CELL_KEYS)
    if 'formula' in cell:
        source = cell['formula']
        result['formula'] = _pick(source, FORMULA_KEYS) if isinstance(source, dict) else source
        if isinstance(result['formula'], dict):
            result['formula']['cache_may_be_stale'] = True
            group = formula_group(source.get('attributes_raw') or {})
            if group:
                result['formula']['group'] = group
            if source.get('truncated') or source.get('flags_raw', 0) & 8:
                result['formula']['truncated'] = True
    if cell.get('duplicate_candidates'):
        result['gap'] = 'duplicate_cell_conflict'
    meaning = cell.get('numeric_interpretation')
    if isinstance(meaning, dict):
        result['numeric_interpretation'] = _pick(meaning, NUMBER_KEYS)
    return result


def _annotations(entries):
    return [_pick(item, ('cell', 'range', 'text', 'author', 'display', 'tooltip',
                        'target', 'target_raw', 'location', 'kind', 'text_truncated',
                        'target_resolved', 'followed', 'display_raw', 'tooltip_raw', 'location_raw'))
            for item in entries if isinstance(item, dict)]



def _col_index(letters):
    column = 0
    for char in letters:
        column = column * 26 + ord(char) - 64
    return column


def _col_name(column):
    text = ''
    while column:
        column, digit = divmod(column - 1, 26)
        text = chr(65 + digit) + text
    return text


def _compact_int_ranges(numbers):
    """Compress sorted unique positive integers into 1-based 'start:end' strings."""
    if not numbers:
        return []
    ordered = sorted(set(numbers))
    ranges = []
    start = prev = ordered[0]
    for num in ordered[1:]:
        if num == prev + 1:
            prev = num
        else:
            ranges.append(str(start) if start == prev else f'{start}:{prev}')
            start = prev = num
    ranges.append(str(start) if start == prev else f'{start}:{prev}')
    return ranges


def _compact_col_ranges(intervals):
    """Merge 1-based inclusive column intervals into compact 'A:C' strings."""
    if not intervals:
        return []
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [_col_name(s) if s == e else f'{_col_name(s)}:{_col_name(e)}' for s, e in merged]


def cell_bounds(cells):
    """Return A1 bounding rectangle for standard A1 keys in cells, or None if empty."""
    min_r = min_c = max_r = max_c = None
    for ref in cells:
        match = A1_REF_RE.fullmatch(ref)
        if not match:
            continue
        row, col = int(match[2]), _col_index(match[1])
        if min_r is None:
            min_r = max_r = row
            min_c = max_c = col
        else:
            if row < min_r:
                min_r = row
            if row > max_r:
                max_r = row
            if col < min_c:
                min_c = col
            if col > max_c:
                max_c = col
    if min_r is None:
        return None
    start = f'{_col_name(min_c)}{min_r}'
    end = f'{_col_name(max_c)}{max_r}'
    return start if start == end else f'{start}:{end}'


def summarize_source_context(source):
    """Aggregate source issues and reading_assessment without dropping coverage flags."""
    if not isinstance(source, dict):
        return source
    summary = _pick(source, ('status', 'partial', 'schema_version', 'cell_value_coverage',
                             'omissions_affect_cell_values', 'value_integrity', 'recovery_summary', 'date_system', 'producer_verified'))
    _attach_issues(summary, source)
    diagnostics = source.get('diagnostics')
    if isinstance(diagnostics, list) and diagnostics:
        seen = []
        for entry in diagnostics:
            text = str(entry)[:240]
            if text not in seen:
                seen.append(text)
            if len(seen) >= 5:
                break
        summary['diagnostics_count'] = len(diagnostics)
        summary['diagnostics_sample'] = seen
    assessment = source.get('reading_assessment')
    if isinstance(assessment, dict):
        compact_ra = _pick(assessment, ('schema_version', 'outcome', 'completeness', 'scope',
                                        'full_format_verified', 'cell_values', 'events_truncated'))
        events = assessment.get('events')
        if isinstance(events, list):
            compact_ra['events_count'] = len(events)
        summary['reading_assessment'] = compact_ra
    summary['diagnostics_profile'] = 'summary'
    summary['retrieve_full_diagnostics'] = '--source-diagnostics full'
    return summary


def _blank_ranges(cells):
    """Losslessly compress explicit blank coordinates, never infer absent cells."""
    rows = {}
    blank_refs = set()
    for ref, cell in cells.items():
        match = A1_REF_RE.fullmatch(ref)
        if (not match or cell.get('type') != 'blank' or cell.get('value') is not None
                or any(key in cell for key in ('formula', 'text_truncated', 'error', 'error_code'))
                or cell.get('cache_status') not in (None, 'not_applicable')
                or cell.get('coordinate_verified') is False or cell.get('coordinates_verified') is False):
            continue
        rows.setdefault(int(match[2]), []).append(_col_index(match[1]))
        blank_refs.add(ref)
    rectangles = []
    active = {}
    for row, cols in sorted(rows.items()):
        spans = []
        for col in sorted(cols):
            if spans and col == spans[-1][1] + 1:
                spans[-1][1] = col
            else:
                spans.append([col, col])
        next_active = {}
        for first, last in spans:
            old = active.get((first, last))
            if old is not None and old[1] == row - 1:
                old[1] = row
                rectangle = old
            else:
                rectangle = [row, row, first, last]
                rectangles.append(rectangle)
            next_active[first, last] = rectangle
        active = next_active
    ranges = []
    for first_row, last_row, first_col, last_col in rectangles:
        start = f'{_col_name(first_col)}{first_row}'
        end = f'{_col_name(last_col)}{last_row}'
        ranges.append(start if start == end else start + ':' + end)
    return blank_refs, ranges


def _hidden_visibility(sheet):
    """Extract compact 1-based hidden row and column ranges from saved visibility."""
    visibility = sheet.get('visibility')
    if not isinstance(visibility, dict):
        return [], []
    hidden_rows = [
        entry['row_zero_based'] + 1
        for entry in visibility.get('rows', [])
        if isinstance(entry, dict) and entry.get('hidden_saved') is True
        and type(entry.get('row_zero_based')) is int and entry['row_zero_based'] >= 0
    ]
    col_intervals = []
    for entry in visibility.get('columns', []):
        if not isinstance(entry, dict) or entry.get('hidden_saved') is not True:
            continue
        first = entry.get('first_zero_based')
        last = entry.get('actual_last_zero_based') if 'actual_last_zero_based' in entry else entry.get('last_zero_based')
        if type(first) is int and type(last) is int and 0 <= first <= last:
            col_intervals.append((first + 1, min(last, 16383) + 1))
    return _compact_int_ranges(hidden_rows), _compact_col_ranges(col_intervals)


def _value_read_summary(result, projected_sheets, opaque_charts):
    """Summarize stored-value completeness, formula caches and content gaps."""
    raw_sheets = result.get('sheets', [])
    formula_cells = 0
    missing_formula_caches = 0
    error_formula_caches = 0
    for sheet in raw_sheets:
        if not isinstance(sheet, dict):
            continue
        cells = sheet.get('cells', {})
        if not isinstance(cells, dict):
            continue
        for cell in cells.values():
            if not isinstance(cell, dict):
                continue
            cache_status = cell.get('cache_status')
            if 'formula' not in cell and cache_status in (None, 'not_applicable'):
                continue
            formula_cells += 1
            if cache_status in ('missing', 'pending_string'):
                missing_formula_caches += 1
            elif (cache_status == 'error_unverified'
                  or (isinstance(cache_status, str) and cache_status.startswith('unknown_'))
                  or cell.get('type') == 'error'):
                error_formula_caches += 1
    sheet_incomplete = any(
        isinstance(sheet, dict) and (
            sheet.get('read_status') in ('partial', 'not_read')
            or sheet.get('coordinates_verified') is False
        )
        for sheet in raw_sheets
    )
    non_worksheet_sheets = sum(
        1 for sheet in raw_sheets
        if isinstance(sheet, dict) and (
            sheet.get('read_status') == 'not_applicable'
            or sheet.get('substream_type') not in (None, 'worksheet')
        )
    )
    ooxml_chart_gaps = sum(
        1 for sheet in projected_sheets
        if isinstance(sheet, dict)
        for chart in sheet.get('charts', [])
        if isinstance(chart, dict) and chart.get('status') == 'not_read'
    )
    chart_gap_count = len(opaque_charts) + ooxml_chart_gaps
    chart_issue_gaps = any(
        isinstance(item, dict) and isinstance(item.get('code'), str)
        and item['code'].startswith('chart_') and item['code'] != 'chart_policy_option_ignored'
        for item in result.get('issues', [])
    )
    text_truncated = any(
        bool(result.get(key, {}).get('limited'))
        for key in ('text_budget', 'output_text_budget')
        if isinstance(result.get(key), dict)
    )
    cell_values_complete = (
        result.get('cell_value_coverage') in ('complete_within_declared_sheets', 'text_table_subset')
        and result.get('omissions_affect_cell_values') is False
        and result.get('coordinates_verified') is not False
        and not sheet_incomplete
        and not text_truncated
        and missing_formula_caches == 0
    )
    metadata_only_partial = (
        result.get('status') == 'partial'
        and cell_values_complete
        and chart_gap_count == 0
        and not chart_issue_gaps
        and not any('drawing_text' in str(issue.get('code')) for issue in result.get('issues', []) if isinstance(issue, dict))
        and not any(box.get('text_truncated') for sheet in projected_sheets for box in sheet.get('text_boxes', []))
        and non_worksheet_sheets == 0
        and result.get('issues_truncated') is not True
    )
    return {
        'cell_values_complete': cell_values_complete,
        'metadata_only_partial': metadata_only_partial,
        'formula_cells': formula_cells,
        'missing_formula_caches': missing_formula_caches,
        'error_formula_caches': error_formula_caches,
        'chart_gaps': chart_gap_count,
        'non_worksheet_sheets': non_worksheet_sheets,
    }


def project_content(result):
    """Preserve typed values and explicit gaps without exposing parser internals."""
    if result.get('status') not in ('ok', 'partial'):
        return result
    output = _pick(result, ROOT_KEYS)
    output.update(schema_version='et_content_v1', source_schema_version=result.get('schema_version'))
    _attach_issues(output, result)
    output['sheets'] = []
    for sheet in result.get('sheets', []):
        selected = _pick(sheet, SHEET_KEYS)
        cells = sheet.get('cells', {})
        blank_refs, blank_ranges = _blank_ranges(cells)
        selected['cells'] = {ref: _cell(cell) for ref, cell in cells.items() if ref not in blank_refs}
        if blank_refs:
            selected['stored_blank_cells'] = {'count': len(blank_refs), 'ranges': blank_ranges}
        for key in ('comments', 'hyperlinks'):
            if sheet.get(key):
                selected[key] = _annotations(sheet[key])
        hidden_rows, hidden_cols = _hidden_visibility(sheet)
        if hidden_rows:
            selected['hidden_rows'] = hidden_rows
        if hidden_cols:
            selected['hidden_cols'] = hidden_cols
        resolve_groups(selected['cells'], derive=not (hidden_rows or hidden_cols))
        binary = (sheet.get('visibility') or {}).get('filters', {})
        records = binary.get('records', [])
        if records and 'range' in records[0]:
            selected['filter_info'] = records[0]
        elif binary.get('saved_filter_mode') or binary.get('records') or binary.get('column_count') is not None:
            selected['filter_info'] = dict(saved_filter_mode=binary.get('saved_filter_mode'),
                                           column_count=binary.get('column_count'), conditions_evaluated=False,
                                           filter_record_count=len(binary.get('records', [])))
        if hidden_rows or hidden_cols or selected.get('filter_info'):
            selected['hidden_cause'] = 'not_determined_from_saved_flags'
        if sheet_levels(selected, output['issues']):
            output.update(status='partial', partial=True, review_required=True, safe_for_automatic_handoff=False)
        output['sheets'].append(selected)
    opaque_charts = result.get('embedded_charts', [])
    summary = _value_read_summary(result, output['sheets'], opaque_charts)
    output['value_read_summary'] = summary
    output['content_scope'] = {
        'cells': 'saved_cells_including_hidden_sheets_and_rows; explicit_blanks_in_stored_blank_cells_ranges',
        'charts': 'referenced_worksheet_OOXML_chart_titles_series_and_saved_caches',
        'not_rendered': True,
        'formula_cache_freshness': 'unverified' if summary['formula_cells'] > 0 else 'no_formula_cells',
        'not_extracted': ['image_text', 'unsupported_drawing_text', 'BIFF_chart_semantics',
                          'standalone_chart_sheets', 'chart_layout_and_extensions'],
    }
    box_count = sum(len(sheet.get('text_boxes', [])) for sheet in output['sheets'])
    if box_count:
        summary['text_boxes'] = box_count
        output['content_scope']['text_boxes'] = 'stored_drawing_text_separate_from_cells'
    if opaque_charts:
        output['chart_gaps'] = [{'status': 'not_extracted', 'count': len(opaque_charts),
                                 'reason': 'BIFF chart semantics are not decoded; not absent'}]
    for key in ('text_budget', 'output_text_budget'):
        budget = result.get(key, {})
        limited = {name: value for name, value in budget.items()
                   if ('limited' in name or 'truncated' in name) and value}
        if limited:
            output[key] = limited
    output['output_projection'] = {
        'kind': 'stored_table_content', 'revision': 2,
        'diagnostics': 'codes_counts_and_bounded_locations; full_details_omitted',
        'omitted': 'parser_structure_style_and_binary_evidence',
        'retrieve_full': '--profile full',
    }
    return output
