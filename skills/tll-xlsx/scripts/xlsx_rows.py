#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Filter, deduplicate and stably sort typed worksheet rows into JSON."""
import argparse
from collections import Counter
from decimal import DecimalException
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from xlsx_analysis import region, validate_query, matches, is_blank, config_value
from xlsx_headers import resolve_column
from stdlib_xlsx import read_spec

MAX_QUERY_BYTES = 65536
TYPE_ORDER = {'boolean': 0, 'number': 1, 'date_text': 2, 'text': 3}


def read_query(path):
    return read_spec(path, max_bytes=MAX_QUERY_BYTES)


def validate_config(config, columns, schema=None):
    if not isinstance(config, dict) or set(config) - {'filters', 'deduplicate', 'sort'}:
        raise ValueError('Allowed query keys: filters, deduplicate, sort')
    _, _, _, filters = validate_query({'filters': config.get('filters', [])}, columns, schema)
    deduplicate = config.get('deduplicate')
    if deduplicate is not None:
        if not isinstance(deduplicate, dict) or set(deduplicate) - {'columns', 'keep'}:
            raise ValueError('deduplicate requires columns and optional keep')
        deduplicate = dict(deduplicate)
        keys = deduplicate.get('columns')
        if isinstance(keys, list):
            keys = [resolve_column(key, columns, schema) for key in keys]
            deduplicate['columns'] = keys
        if not isinstance(keys, list) or not keys or any(not isinstance(key, str) or key not in columns for key in keys) or len(keys) != len(set(keys)):
            raise ValueError('Deduplication columns must be a nonempty unique list inside the region')
        if deduplicate.get('keep', 'first') not in ('first', 'last', 'unique'):
            raise ValueError('keep must be first, last or unique')
    sorting = config.get('sort', [])
    if not isinstance(sorting, list):
        raise ValueError('sort must be a list')
    seen = set()
    resolved_sorting = []
    for item in sorting:
        if not isinstance(item, dict) or set(item) - {'column', 'descending', 'blanks', 'custom_order'}:
            raise ValueError('Sort entries require column and optional descending/blanks/custom_order')
        item = dict(item)
        column = resolve_column(item.get('column'), columns, schema)
        item['column'] = column
        resolved_sorting.append(item)
        if not isinstance(column, str) or column not in columns or column in seen:
            raise ValueError('Sort columns must be unique and inside the region')
        seen.add(column)
        if type(item.get('descending', False)) is not bool or item.get('blanks', 'last') not in ('first', 'last'):
            raise ValueError('descending must be boolean; blanks must be first or last')
    return filters, deduplicate, resolved_sorting


def sorted_rows(selected, columns, sorting):
    """Return the stable typed order shared by analysis and workbook delivery."""
    # Reversed stable passes implement multi-column ordering. Blank placement is
    # independent of ascending/descending and preserves earlier tie order.
    for item in reversed(sorting):
        index = columns.index(item['column'])
        blanks, values = [], []
        for record in selected:
            (blanks if is_blank(record[1][index]) else values).append(record)
        descending = item.get('descending', False)
        if 'custom_order' in item:
            order = item['custom_order']
            if not isinstance(order, list) or not 1 <= len(order) <= 1024:
                raise ValueError('custom_order needs 1..1024 distinct nonblank scalars')
            priority = {config_value(value): rank for rank, value in enumerate(order)}
            if len(priority) != len(order) or any(is_blank(key) for key in priority):
                raise ValueError('Duplicate or blank custom_order entry')
            if any(record[1][index] not in priority for record in values):
                raise ValueError('Unexpected value outside custom_order in column ' + item['column'])
            values.sort(key=lambda record, ranks=priority, col=index: ranks[record[1][col]], reverse=descending)
        else:
            values.sort(key=lambda record, col=index: (TYPE_ORDER[record[1][col][0]], record[1][col][1]), reverse=descending)
        selected = blanks + values if item.get('blanks', 'last') == 'first' else values + blanks
    return selected


def select_records(rows, columns, config, schema=None):
    """Apply the public typed row query to already-read physical worksheet rows."""
    filters, deduplicate, sorting = validate_config(config, columns, schema)
    selected = [(number, row) for number, row in rows if matches(row, filters)]
    filtered_count = len(selected)
    duplicate_groups = 0
    if deduplicate is not None:
        indices = [columns.index(key) for key in deduplicate['columns']]
        def key(record):
            return tuple(record[1][index] for index in indices)
        counts = Counter(key(record) for record in selected)
        duplicate_groups = sum(count > 1 for count in counts.values())
        keep = deduplicate.get('keep', 'first')
        chosen = {}
        if keep == 'unique':
            selected = [record for record in selected if counts[key(record)] == 1]
        else:
            for record in selected:
                marker = key(record)
                if keep == 'last' or marker not in chosen:
                    chosen[marker] = record[0]
            selected = [record for record in selected if chosen[key(record)] == record[0]]
    removed = filtered_count - len(selected)
    selected = sorted_rows(selected, columns, sorting)
    diagnostics = {
        'filtered_out_rows': len(rows) - filtered_count,
        'removed_duplicate_rows': removed,
        'duplicate_key_groups': duplicate_groups,
        'output_rows': len(selected),
        'sort_type_order': list(TYPE_ORDER),
    }
    return selected, diagnostics


def select_rows(source, sheet, config, cell_range=None, header=True, formulas='reject',
                header_rows=None, header_exclude=(), include_spanning_headings=False):
    columns, headers, rows, metadata = region(source, sheet, cell_range, header, formulas,
                                                header_rows, header_exclude, include_spanning_headings)
    selected, diagnostics = select_records(rows, columns, config, metadata.get('header_schema'))
    def encode(item):
        return {'type': item[0], 'value': item[1]}
    return {'status': 'selected', **metadata, 'requested_query': config, 'columns': columns,
            'headers': None if headers is None else [encode(item) for item in headers],
            **diagnostics,
            'rows': [{'source_row': number, 'cells': [encode(item) for item in values]}
                     for number, values in selected]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('--sheet', required=True)
    parser.add_argument('--query', required=True)
    parser.add_argument('--range', dest='cell_range')
    parser.add_argument('--no-header', action='store_true')
    parser.add_argument('--header-rows')
    parser.add_argument('--header-exclude', type=int, nargs='*', default=[])
    parser.add_argument('--include-spanning-headings', action='store_true')
    parser.add_argument('--formulas', choices=('reject', 'cached'), default='reject')
    args = parser.parse_args()
    try:
        result = select_rows(args.input, args.sheet, read_query(args.query), args.cell_range,
                             not args.no_header, args.formulas,
                             args.header_rows, args.header_exclude, args.include_spanning_headings)
        print(json.dumps(result, ensure_ascii=False, default=str))
        return 0
    except (ValueError, OSError, LookupError, DecimalException, ET.ParseError, zipfile.BadZipFile) as exc:
        print(json.dumps({'status': 'failed', 'message': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
