#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only, type-preserving XLSX region profiling and grouped analysis."""
import argparse
from collections import Counter
from datetime import date
from decimal import Context, Decimal, DecimalException, DivisionByZero, Inexact, InvalidOperation, Overflow, ROUND_HALF_EVEN, Underflow, localcontext
import json
import operator
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stdlib_xlsx import MAX_CELLS, Workbook, address, read_spec, UnsupportedInputError
from xlsx_tabular import column_name
from xlsx_headers import reconstruct, resolve_column

ORDER_COMPARISONS = {'gt': operator.gt, 'ge': operator.ge, 'lt': operator.lt, 'le': operator.le}
ISO_DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


class FormulaCalculationError(ValueError):
    """Refuse analysis when whole-workbook recalculation did not complete."""

    def __init__(self, report):
        self.calculation = report
        issues = report.get('issues', [])
        detail = '; '.join(item['sheet'] + '!' + item['cell'] + ': ' + item['message'] for item in issues[:3])
        super().__init__('Formula recalculation ' + report['status'] + ': ' + detail)


def typed_value(cell):
    value = cell.get('value')
    if value is None:
        return ('blank', None)
    if cell.get('type') == 'd':
        return ('date_text', value)
    if isinstance(value, bool):
        return ('boolean', value)
    if isinstance(value, Decimal):
        return ('number', value)
    return ('text', value)


def is_blank(item):
    return item[0] == 'blank' or item == ('text', '')


def arithmetic_context(precision, exact=False):
    """Use a fresh deterministic context, including exponent limits and traps."""
    traps = [InvalidOperation, DivisionByZero, Overflow, Underflow]
    if exact:
        traps.append(Inexact)
    return Context(prec=precision, rounding=ROUND_HALF_EVEN, Emin=-999999,
                   Emax=999999, capitals=1, clamp=0, flags=[], traps=traps)


def statistics(values):
    numbers = [value for kind, value in values if kind == 'number']
    if not numbers:
        return {'count': 0, 'sum': None, 'min': None, 'max': None, 'mean': None, 'mean_rounded': False}
    # Never silently round a sum. Fail explicitly if this precision bound is exceeded.
    with localcontext(arithmetic_context(1000, exact=True)):
        try:
            total = sum(numbers, Decimal(0))
        except DecimalException as exc:
            raise ValueError('Numeric sum exceeds exact 1000-digit arithmetic limit') from exc
    with localcontext(arithmetic_context(34)) as context:
        mean = total / len(numbers)
        rounded = context.flags[Inexact]
    return {'count': len(numbers), 'sum': total, 'min': min(numbers), 'max': max(numbers),
            'mean': mean, 'mean_rounded': rounded}


def region(source, sheet, cell_range=None, header=True, formulas='reject',
           header_rows=None, header_exclude=(), include_spanning_headings=False):
    if formulas not in ('reject', 'cached', 'calculate'):
        raise ValueError('Formula policy must be reject, cached or calculate')
    if Path(source).suffix.lower() == '.json':
        if formulas == 'calculate':
            raise ValueError('Formula recalculation requires a native XLSX/XLSM, not extraction JSON')
        from xlsx_wps_result import load_result
        book = load_result(source, address)
    else:
        book = Workbook.load(source)
    return region_from_book(book, sheet, cell_range, header, formulas,
                            header_rows, header_exclude, include_spanning_headings)


def region_from_book(book, sheet, cell_range=None, header=True, formulas='reject',
                     header_rows=None, header_exclude=(), include_spanning_headings=False, *, allow_unavailable=False):
    """Analyze an already validated Workbook or load_result_bytes result in memory.

    This is not a deserializer: callers must use the native Workbook or the WPS
    JSON validator. Calculation mutates only the caller-owned in-memory book.
    """
    if formulas not in ('reject', 'cached', 'calculate'):
        raise ValueError('Formula policy must be reject, cached or calculate')
    if formulas == 'calculate' and not isinstance(book, Workbook):
        raise ValueError('Formula recalculation requires a native XLSX/XLSM')
    if sheet not in book.cells:
        raise ValueError('Unknown worksheet: ' + sheet)
    calculation = None
    if formulas == 'calculate':
        calculation = book.calculate()
        if calculation['status'] != 'calculated_subset':
            raise FormulaCalculationError(calculation)
    cells = book.cells[sheet]
    if cell_range is not None:
        if not isinstance(cell_range, str) or not cell_range:
            raise ValueError('Range must be a nonempty A1 or A1:C10 string')
        ends = cell_range.split(':')
        if len(ends) not in (1, 2):
            raise ValueError('Range must be A1 or A1:C10')
        r1, c1 = address(ends[0])
        r2, c2 = address(ends[-1])
    elif cells:
        positions = [address(ref) for ref in cells]
        r1, c1 = 1, 1
        r2, c2 = max(p[0] for p in positions), max(p[1] for p in positions)
    else:
        raise ValueError('Empty worksheet; supply an explicit range')
    if getattr(book, 'wps_input_schema', None) == 'biff5_readonly_v1' and (
            max(r1, r2) > 16384 or max(c1, c2) > 256):
        raise ValueError('BIFF5 analysis range exceeds the 16384-row/256-column grid')
    if r2 < r1 or c2 < c1 or (r2-r1+1)*(c2-c1+1) > MAX_CELLS:
        raise ValueError('Reversed range or region exceeds 200000 cells')
    if header_rows is not None and not header:
        raise ValueError('--header-rows conflicts with --no-header')
    if header_rows is None and (header_exclude or include_spanning_headings):
        raise ValueError('Header exclusions/spanning policy require --header-rows')
    cached_refs = set()
    calculated_refs = set()
    unavailable = Counter()
    reading_data = False
    def read_cell(ref):
        cell = cells.get(ref, {})
        if cell.get('formula') is not None:
            if formulas == 'reject':
                raise ValueError('Formula at ' + ref + '; explicitly choose --formulas cached, or recalculate with xlsx_analysis.py --formulas calculate')
            if cell.get('cache_status') != 'unverified' or cell.get('value') is None:
                if allow_unavailable and reading_data:
                    unavailable['missing_cache'] += 1
                    return 'blank', None
                raise ValueError('Missing formula cache at ' + ref)
            (calculated_refs if calculation is not None else cached_refs).add(ref)
        if cell.get('type') == 'e':
            if allow_unavailable and reading_data:
                unavailable['cell_error'] += 1
                return 'blank', None
            raise ValueError('Excel error at ' + ref + ': ' + str(cell.get('value')))
        return typed_value(cell)
    schema = None
    data_start = r1
    if header_rows is not None:
        schema = reconstruct(book, sheet, (r1,c1,r2,c2), header_rows, read_cell,
                             header_exclude, include_spanning_headings,
                             merge_nodes=book.wps_merges[sheet] if hasattr(book, 'wps_merges') else None)
        data_start = schema['data_first_row']
    reading_data = True
    rows = [(row, [read_cell(column_name(col)+str(row)) for col in range(c1,c2+1)])
            for row in range(data_start,r2+1)]
    columns = [column_name(col) for col in range(c1,c2+1)]
    if schema is not None:
        headers = [(item['path'][-1]['type'],item['path'][-1]['value']) if item['path'] else ('blank',None)
                   for item in schema['columns']]
    else:
        headers = rows.pop(0)[1] if header else None
    metadata = {'sheet': sheet, 'range': column_name(c1)+str(r1)+':'+column_name(c2)+str(r2),
                'header': header, 'source_rows': len(rows), 'unverified_formula_caches': len(cached_refs),
                'date_system': '1904' if book.date1904 else '1900',
                'date_policy': 'numeric serials remain numbers; ISO date cells remain date_text; no format inference',
                'precision': 'exact sums up to 1000 digits; means 34 significant digits, ROUND_HALF_EVEN',
                'decimals': 'JSON strings; use type tags to distinguish numbers from text',
                'visibility': 'includes hidden rows/columns and filtered-out rows; merges are not expanded'}
    if allow_unavailable:
        metadata['unavailable_cells'] = dict(unavailable)
    if calculation is not None:
        metadata['formula_calculation'] = calculation
        metadata['recalculated_formula_cells'] = len(calculated_refs)
    if hasattr(book, 'wps_source_status'):
        metadata['input_schema'] = book.wps_input_schema
        metadata['source_status'] = book.wps_source_status
        metadata['source_issues'] = book.wps_issues
        metadata.update(('source_' + key, value)
                        for key, value in getattr(book, 'wps_source_coverage', {}).items())
        metadata['source_warning'] = 'Stored subset only; diagnostics and unverified caches remain applicable'
    if schema is None and headers is not None:
        metadata['column_headers'] = [{'column':col,'type':item[0],'value':item[1],
                                       'coordinate':col+str(r1)} for col,item in zip(columns,headers)]
    if schema is not None:
        metadata['header_schema'] = schema
    return columns, headers, rows, metadata


def profile(source, sheet, cell_range=None, header=True, formulas='reject',
            header_rows=None, header_exclude=(), include_spanning_headings=False):
    columns, headers, rows, metadata = region(source, sheet, cell_range, header, formulas,
                                                header_rows, header_exclude, include_spanning_headings)
    result = []
    for index, name in enumerate(columns):
        values = [row[index] for _, row in rows]
        populated = [item for item in values if not is_blank(item)]
        types = Counter(kind for kind, _ in values)
        result.append({'column': name, 'column_id': 'col:'+name,
                       'header_path': metadata['header_schema']['columns'][index]['path'] if 'header_schema' in metadata else None,
                       'header': None if headers is None else {'type': headers[index][0], 'value': headers[index][1]},
                       'types': dict(sorted(types.items())), 'mixed_types': len({kind for kind, _ in populated}) > 1,
                       'missing_cells': types['blank'], 'empty_text': values.count(('text', '')),
                       'blank_count': sum(is_blank(item) for item in values),
                       'distinct_nonblank': len(set(populated)),
                       'duplicate_nonblank': len(populated)-len(set(populated)),
                       'numeric': statistics(values)})
    unique_rows = {tuple(row) for _, row in rows}
    return {'status': 'profiled', **metadata, 'duplicate_rows': len(rows)-len(unique_rows), 'columns': result}


def config_value(value):
    if value is None:
        return ('blank', None)
    if isinstance(value, bool):
        return ('boolean', value)
    if isinstance(value, (int, Decimal)):
        return ('number', Decimal(value))
    if isinstance(value, str):
        return ('text', value)
    raise ValueError('Filter values must be scalar JSON values')


def iso_day(value):
    """Parse only calendar-valid dates written with year, month and day."""
    if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_filter_value(op, value):
    """Keep equality typed and distinguish numeric order from calendar order."""
    if op == 'startswith':
        if not isinstance(value, str) or not value:
            raise ValueError('startswith requires a nonempty JSON string')
        return 'text', value
    if op in ORDER_COMPARISONS:
        if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
            return config_value(value)
        parsed = iso_day(value)
        if parsed is None:
            raise ValueError('Ordering filters require a JSON number or a valid YYYY-MM-DD date string. Use startswith for text prefixes')
        return 'date', parsed
    return config_value(value)


def validate_query(query, columns, schema=None):
    if not isinstance(query, dict) or set(query) - {'group_by', 'measure', 'filters', 'mixed'}:
        raise ValueError('Query allows only group_by, measure, filters and mixed')
    groups = query.get('group_by', [])
    if not isinstance(groups, list):
        raise ValueError('group_by must be a list of column selectors')
    groups = [resolve_column(col, columns, schema) for col in groups]
    if not isinstance(groups, list) or any(not isinstance(col, str) or col not in columns for col in groups) or len(groups) != len(set(groups)):
        raise ValueError('group_by must contain unique column letters inside the selected range')
    measure = query.get('measure')
    if measure is not None:
        measure = resolve_column(measure, columns, schema)
    if measure is not None and (not isinstance(measure, str) or measure not in columns):
        raise ValueError('measure must be a column letter inside the selected range')
    mixed = query.get('mixed', 'reject')
    if mixed not in ('reject', 'ignore'):
        raise ValueError('mixed must be reject or ignore')
    filters = query.get('filters', [])
    if not isinstance(filters, list):
        raise ValueError('filters must be a list')
    parsed = []
    for condition in filters:
        if not isinstance(condition, dict) or set(condition) != {'column', 'op', 'value'}:
            raise ValueError('Each filter requires column, op and value')
        col, op = resolve_column(condition['column'], columns, schema), condition['op']
        if not isinstance(col, str) or col not in columns or op not in ('eq', 'ne', 'startswith', *ORDER_COMPARISONS):
            raise ValueError('Invalid filter column or operator')
        value = parse_filter_value(op, condition['value'])
        parsed.append((columns.index(col), op, value))
    return groups, measure, mixed, parsed


def matches(row, filters):
    for index, op, expected in filters:
        actual = row[index]
        if op == 'eq':
            keep = actual == expected
        elif op == 'ne':
            keep = actual != expected
        elif op == 'startswith':
            keep = actual[0] == 'text' and isinstance(actual[1], str) and actual[1].startswith(expected[1])
        elif expected[0] == 'date':
            kind, left = actual
            if kind not in ('text', 'date_text'):
                return False
            if type(left) is not date:
                left = iso_day(left)
            keep = left is not None and ORDER_COMPARISONS[op](left, expected[1])
        else:
            keep = actual[0] == 'number' and ORDER_COMPARISONS[op](actual[1], expected[1])
        if not keep:
            return False
    return True


def summarize(source, sheet, query, cell_range=None, header=True, formulas='reject',
              header_rows=None, header_exclude=(), include_spanning_headings=False):
    return summarize_region(region(source, sheet, cell_range, header, formulas,
                                   header_rows, header_exclude, include_spanning_headings), query)


def summarize_region(table, query):
    """Aggregate a region_from_book tuple; preserve typed cells and source metadata."""
    columns, _, rows, metadata = table
    group_columns, measure, mixed, filters = validate_query(query, columns, metadata.get('header_schema'))
    indices = [columns.index(col) for col in group_columns]
    measure_index = None if measure is None else columns.index(measure)
    buckets = {}
    selected = 0
    selected_values = []
    for row_number, row in rows:
        if not matches(row, filters):
            continue
        selected += 1
        key = tuple(row[index] for index in indices)
        if key not in buckets:
            if len(buckets) >= 10000:
                raise ValueError('More than 10000 groups; narrow the input range or filters')
            buckets[key] = {'rows': 0, 'values': [], 'blank': 0, 'ignored': 0}
        bucket = buckets[key]
        bucket['rows'] += 1
        if measure_index is not None:
            value = row[measure_index]
            selected_values.append(value)
            if is_blank(value):
                bucket['blank'] += 1
            elif value[0] != 'number':
                if mixed == 'reject':
                    raise ValueError('Non-numeric measure at ' + measure + str(row_number) + '; choose mixed: ignore explicitly')
                bucket['ignored'] += 1
            bucket['values'].append(value)
    result = []
    for key, bucket in buckets.items():
        result.append({'keys': [{'column': col, 'type': item[0], 'value': item[1]}
                                for col, item in zip(group_columns, key)],
                       'rows': bucket['rows'], 'blank_measure': bucket['blank'],
                       'ignored_non_numeric': bucket['ignored'],
                       'numeric': None if measure is None else statistics(bucket['values'])})
    reconciliation = reconcile_groups(selected, selected_values, result, measure is not None)
    return {'status': 'summarized', **metadata, 'requested_query': query, 'selected_rows': selected,
            'excluded_rows': len(rows)-selected, 'group_by': group_columns, 'measure': measure,
            'mixed': mixed, 'groups': result, 'reconciliation': reconciliation}


def reconcile_groups(selected_rows, selected_values, groups, has_measure):
    """Check grouped output against the selected source population before returning."""
    group_rows = sum(group['rows'] for group in groups)
    checks = {'row_count': group_rows == selected_rows}
    report = {'selected_rows': selected_rows, 'group_rows': group_rows}
    if has_measure:
        source = statistics(selected_values)
        blanks = sum(is_blank(item) for item in selected_values)
        ignored = sum(not is_blank(item) and item[0] != 'number' for item in selected_values)
        group_count = sum(group['numeric']['count'] for group in groups)
        grouped = statistics([('number', group['numeric']['sum']) for group in groups
                              if group['numeric']['sum'] is not None])
        checks.update(source_rows=len(selected_values) == selected_rows,
                      numeric_count=source['count'] == group_count,
                      blank_count=blanks == sum(group['blank_measure'] for group in groups),
                      ignored_count=ignored == sum(group['ignored_non_numeric'] for group in groups),
                      amount_sum=source['sum'] == grouped['sum'])
        report.update(numeric_count=source['count'], blank_count=blanks,
                      ignored_non_numeric=ignored, source_sum=source['sum'], group_sum=grouped['sum'])
    if not all(checks.values()):
        raise ValueError('Summary reconciliation failed: ' + ', '.join(key for key, passed in checks.items() if not passed))
    return {'status': 'passed', **report, 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('profile', 'summarize'))
    parser.add_argument('input')
    parser.add_argument('--sheet', required=True)
    parser.add_argument('--range', dest='cell_range')
    parser.add_argument('--no-header', action='store_true')
    parser.add_argument('--header-rows')
    parser.add_argument('--header-exclude', type=int, nargs='*', default=[])
    parser.add_argument('--include-spanning-headings', action='store_true')
    parser.add_argument('--formulas', choices=('reject', 'cached', 'calculate'), default='reject')
    parser.add_argument('--query', help='JSON grouping/filter configuration for summarize')
    args = parser.parse_args()
    try:
        if args.command == 'profile':
            if args.query:
                raise ValueError('--query is only valid for summarize')
            result = profile(args.input, args.sheet, args.cell_range, not args.no_header, args.formulas,
                             args.header_rows, args.header_exclude, args.include_spanning_headings)
        else:
            if not args.query:
                raise ValueError('summarize requires --query')
            result = summarize(args.input, args.sheet, read_spec(args.query, max_bytes=65536), args.cell_range, not args.no_header, args.formulas,
                             args.header_rows, args.header_exclude, args.include_spanning_headings)
        print(json.dumps(result, ensure_ascii=False, default=str))
        return 0
    except FormulaCalculationError as exc:
        print(json.dumps({'status': 'failed', 'message': str(exc), 'calculation': exc.calculation}, ensure_ascii=False))
        return 1
    except UnsupportedInputError as exc:
        print(json.dumps({'status': 'unsupported', 'message': str(exc)}, ensure_ascii=False))
        return 1
    except (ValueError, OSError, LookupError, DecimalException, ET.ParseError, zipfile.BadZipFile) as exc:
        print(json.dumps({'status': 'failed', 'message': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
