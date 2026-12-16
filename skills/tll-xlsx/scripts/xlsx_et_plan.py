# SPDX-License-Identifier: MIT
"""Bounded ET projections, numeric filters and exact totals for native delivery."""
from decimal import Decimal, localcontext
import operator
from types import SimpleNamespace

from stdlib_xlsx import address
from xlsx_tabular import column_name

OPS = {'=': operator.eq, '!=': operator.ne, '>': operator.gt, '>=': operator.ge, '<': operator.lt, '<=': operator.le}


def _value(row, key):
    return row.get(key, {}).get('value')


def _matches(row, filters):
    for col, compare, target in filters:
        value = _value(row, col)
        if value is None:
            return False
        if type(value) is not type(target):
            raise ValueError('ET filter requires matching types; keep identifiers as strings')
        if not compare(value, target):
            return False
    return True


def _columns(names, headers):
    if not isinstance(names, list) or not names or any(not isinstance(x, str) or x not in headers for x in names) or len(set(names)) != len(names):
        raise ValueError('Expected distinct column names from the first row')
    return [headers[name] for name in names]


def _filters(items, headers):
    if not isinstance(items, list) or len(items) > 16:
        raise ValueError('ET filters must be an array of up to 16 conditions')
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {'column', 'op', 'value'} or item['op'] not in OPS:
            raise ValueError('Expected ET filter column, op, value')
        target = item['value']
        if type(target) is int:
            target = Decimal(target)
        if isinstance(target, Decimal) and (not target.is_finite() or abs(target.adjusted()) > 1000):
            raise ValueError('Nonfinite or oversized ET filter')
        if not isinstance(target, (Decimal, str, bool)):
            raise ValueError('Invalid ET filter value')
        result.append((_columns([item['column']], headers)[0], OPS[item['op']], target))
    return result


def _table(cells):
    rows = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        if cell['value'] is not None:
            rows.setdefault(row, {})[col] = cell
    headers = {}
    first = rows.pop(1, {})
    for col in sorted(first):
        value = first[col]['value']
        if not isinstance(value, str) or not value.strip() or value in headers:
            raise ValueError('ET queries need unique nonempty text headers in row 1')
        headers[value] = col
    if not headers:
        raise ValueError('Missing ET header row')
    return headers, rows


def _text(value):
    return {'type': 'text', 'value': value}


def project(source, request):
    """Transform one selected sheet without mutating it or forwarding executable expressions."""
    if set(request) - {'output', 'sheet', 'columns', 'filters', 'sum', 'group_by', 'target', 'label'}:
        raise ValueError('Unknown ET output option')
    if set(request) == {'output'}:
        return source, None
    name = request.get('sheet')
    if name not in source.cells:
        raise ValueError('Specify an exact source sheet for each query')
    headers, rows = _table(source.cells[name])
    filters = _filters(request.get('filters', []), headers)
    is_sum = 'sum' in request
    if (is_sum and 'columns' in request) or (not is_sum and ('group_by' in request or 'label' in request)):
        raise ValueError('Select columns or aggregate with sum, group_by and label')
    names = request.get('group_by', []) if is_sum else request.get('columns', list(headers))
    cols = [] if is_sum and names == [] else _columns(names, headers)
    measure = _columns([request['sum']], headers)[0] if is_sum else None
    labels = list(names)
    if is_sum:
        label = request.get('label', request['sum'] + '合计')
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise ValueError('Expected a distinct sum label')
        labels.append(label)
    target = request.get('target', name)
    result = {column_name(i) + '1': _text(label) for i, label in enumerate(labels, 1)}
    groups = {}
    matched = 0
    with localcontext() as ctx:
        ctx.prec = 2048
        for index in sorted(rows):
            row = rows[index]
            if not _matches(row, filters):
                continue
            matched += 1
            if is_sum:
                number = _value(row, measure)
                if not isinstance(number, Decimal):
                    raise ValueError('Every selected amount must be numeric')
                key = tuple((type(_value(row, col)), _value(row, col)) for col in cols)
                if any(value is None for _, value in key):
                    raise ValueError('Missing ET grouping key')
                if key not in groups:
                    groups[key] = [row, Decimal(0)]
                groups[key][1] += number
            else:
                if not any(col in row for col in cols):
                    raise ValueError('Projection would silently drop an entire row')
                for out, col in enumerate(cols, 1):
                    if col in row:
                        result[column_name(out) + str(matched + 1)] = row[col]
    for index, (row, total) in enumerate(groups.values(), 2):
        for out, col in enumerate(cols, 1):
            result[column_name(out) + str(index)] = row[col]
        result[column_name(len(cols) + 1) + str(index)] = {'type': 'number', 'value': total}
    report = {'source_data_rows': len(rows), 'matched_rows': matched, 'output_data_rows': len(groups) if is_sum else matched}
    return SimpleNamespace(**{**vars(source), 'cells': {target: result}}), report
