# SPDX-License-Identifier: MIT
"""Validate requested columns on an original ET snapshot before handing over any subset."""
from bisect import bisect_left, bisect_right
import hashlib
import json
import operator
from decimal import Decimal

from et_table_data import bounds, number
from et_value_integrity import check_selection
from wps_biff8_headers import address, column_name


def _verified(result, sheet, rectangle, columns=None):
    evidence = check_selection(result, sheet, rectangle, columns)
    if evidence['status'] != 'complete':
        where = ', '.join(evidence['affected_cell_examples']) or '工作表或原件'
        raise ValueError('ET 所需保存值未核实，请检查' + where + '。')


def _named_columns(cells, labels):
    if not isinstance(labels, list) or not 1 <= len(labels) <= 256 or any(not isinstance(x, str) or not x.strip() for x in labels):
        raise ValueError('Expected 1..256 named ET columns')
    required = set(labels)
    matched = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        value = cell.get('value')
        if row == 1 and value in required:
            if value in matched or 'formula' in cell or cell['type'] != 'text':
                raise ValueError('Ambiguous ET column label')
            matched[value] = column_name(col)
    if set(matched) != required:
        raise ValueError('Missing requested ET column label')
    return matched


def _check_rows(result, name, source_rows, retained_rows):
    """Whole-column plans must not drop rows when an unselected field is missing."""
    if source_rows != retained_rows:
        raise ValueError('ET 部分行仅在未选列有值，请核对行范围后使用 compute。')
    ordered = sorted(retained_rows)
    for _, _, first, last in result.get('value_gap_index', {}).get(name, {}).get('intervals', []):
        if bisect_right(ordered, last) - bisect_left(ordered, first) != last - first + 1:
            raise ValueError('ET 缺口可能影响数据行数，请核对行范围后使用 compute。')


def _filter_exclusions(result, sheet, clauses, mapping):
    """Retain every predicate cell so the consumer can independently recheck the row set."""
    ops = {'=': operator.eq, '!=': operator.ne, '<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}
    if not isinstance(clauses, list) or not 1 <= len(clauses) <= 16:
        raise ValueError('Expected bounded ET filters')
    tests = []
    for label, op, target in clauses:
        if isinstance(target, dict) and set(target) == {'decimal'}:
            target = number(target['decimal'])
        if not isinstance(target, (Decimal, str, bool)) or op not in ops or label not in mapping:
            raise ValueError('Invalid ET selection filter')
        tests.append((mapping[label], ops[op], target))
    columns = {col for col, _, _ in tests}
    _verified(result, sheet, (2, 1, 1048576, 16384), columns)
    excluded = set()
    cells = sheet['cells']
    for row in {address(ref)[0] for ref, cell in cells.items() if cell.get('value') is not None} - {1}:
        for col, compare, target in tests:
            cell = cells.get(col + str(row), {})
            value = cell.get('value')
            if cell.get('type') == 'number':
                value = number(value)
            if value is None or (type(value) is type(target) and not compare(value, target)):
                excluded.add(row)
                break
            if type(value) is not type(target):
                raise ValueError('ET filter requires matching types')
    return columns, excluded


def _project(result, sheet, request):
    name = sheet['name']
    if sheet.get('truncated') or sheet.get('has_more') or sheet.get('read_status', 'read') != 'read':
        raise ValueError('ET selected worksheet incomplete')
    physical = 'range' in request
    excluded, predicates = set(), set()
    if physical:
        if set(request) - {'sheet', 'range', 'physical'}:
            raise ValueError('Invalid ET range selection')
        top, left, bottom, right = bounds(request['range'], result['schema_version'])
        required = {column_name(col) for col in range(left, right + 1)}
        if 'physical' in request:
            specified = request['physical']
            if top != 1 or not isinstance(specified, list) or not specified or not set(specified) <= required:
                raise ValueError('Invalid ET physical fields')
            required = set(specified)
    else:
        if set(request) - {'sheet', 'headers', 'filters'} or 'headers' not in request:
            raise ValueError('Explicit ET fields required')
        top, left, bottom, right = 1, 1, 1048576, 16384
        mapping = _named_columns(sheet['cells'], request['headers'])
        required = set(mapping.values())
        if 'filters' in request:
            predicates, excluded = _filter_exclusions(result, sheet, request['filters'], mapping)
    _verified(result, sheet, (top, left, top, right))
    if excluded:
        ordered = sorted(excluded)
        for _, col, start, end in result.get('value_gap_index', {}).get(name, {}).get('intervals', []):
            if column_name(col) in required and bisect_right(ordered, end) - bisect_left(ordered, start) != end - start + 1:
                raise ValueError('ET 所需保存值未核实，请检查' + column_name(col) + str(start))
    elif bottom > top:
        _verified(result, sheet, (top + 1, left, bottom, right), required)
    cells = {}
    source_rows, retained_rows = set(), set()
    for ref, cell in sheet['cells'].items():
        row, col = address(ref)
        if not (top <= row <= bottom and left <= col <= right):
            continue
        if cell.get('value') is not None:
            source_rows.add(row)
        if row != top and column_name(col) not in (predicates if row in excluded else required):
            continue
        if cell.get('text_truncated') or cell.get('cache_status') == 'missing' or cell['type'] == 'error':
            raise ValueError('ET 所需单元格不可用，请检查 ' + ref)
        cells[ref] = cell
        if cell.get('value') is not None:
            retained_rows.add(row)
    if not physical:
        _check_rows(result, name, source_rows, retained_rows)
    region = {'sheet': name, 'range': request.get('range'), 'required_columns': sorted(required), 'status': 'complete'}
    if excluded:
        region.update(row_scope='query_filters', excluded_rows=len(excluded),
                      excluded_sha256=hashlib.sha256(json.dumps(sorted(excluded)).encode()).hexdigest())
    return dict(sheet, cells=cells), region


def selected_values(result, data, requests):
    """Keep original coverage and provenance distinct from the selected values."""
    if result.get('schema_version') not in ('biff8_readonly_v1', 'ooxml_spreadsheet_readonly_v1'):
        return result
    complete = (result.get('status') in ('ok', 'partial') and result.get('omissions_affect_cell_values') is False
                and result.get('cell_value_coverage') == 'complete_within_declared_sheets')
    if complete:
        if not any(cell['type'] == 'error' or 'formula' in cell for sheet in result['sheets'] for cell in sheet['cells'].values()):
            return result
    elif result.get('status') != 'partial' or result.get('omissions_affect_cell_values') is not True:
        return result
    if (result.get('truncated') or result.get('has_more') or not isinstance(requests, list) or not 1 <= len(requests) <= 16
            or len(json.dumps(requests, ensure_ascii=False).encode()) > 65536):
        raise ValueError('Invalid or incomplete ET selection')
    sheets = {sheet['name']: sheet for sheet in result['sheets']}
    if len(sheets) != len(result['sheets']) or sum(len(sheet['cells']) for sheet in sheets.values()) != result['cell_count']:
        raise ValueError('Inconsistent ET source')
    selected, evidence = [], []
    seen = set()
    for request in requests:
        if not isinstance(request, dict) or request.get('sheet') not in sheets or request['sheet'] in seen:
            raise ValueError('Expected a unique declared ET worksheet')
        name = request['sheet']
        seen.add(name)
        item, proof = _project(result, sheets[name], request)
        selected.append(item)
        evidence.append(proof)
    if complete and all(item['cells'] == sheets[item['name']]['cells'] for item in selected) and len(selected) == len(sheets):
        return result
    report = {'schema_version': 'et_selection_v1', 'source_sha256': hashlib.sha256(data).hexdigest(),
              'requests': requests, 'regions': evidence, 'source_cell_count': result['cell_count'],
              'source_omitted_cell_records': result.get('omitted_cell_records', 0)}
    # This envelope is only valid for the exact in-memory request, never a full-workbook transfer.
    output = {k: v for k, v in result.items() if k not in ('value_gap_index', 'sheet_coverage', 'omitted_cell_records')}
    output.update(sheets=selected, cell_count=sum(len(item['cells']) for item in selected), selection_coverage=report)
    return output
