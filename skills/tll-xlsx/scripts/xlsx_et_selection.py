# SPDX-License-Identifier: MIT
"""Explicit dependencies for the paired ET selection v1 capability."""
import re

from stdlib_xlsx_input import _col_letters, address


def plan_selection(outputs, lookups, filename):
    """Union the columns of all outputs. Whole-sheet and implicit projections stay strict."""
    required = {}
    added = {}
    if not isinstance(lookups, list):
        return None
    for item in lookups:
        if not isinstance(item, dict) or not isinstance(item.get('on'), dict) or not isinstance(item.get('select'), dict):
            return None
        if any(not isinstance(label, str) for mapping in (item['on'], item['select']) for label in mapping.values()):
            return None
        name = item.get('sheet')
        if not isinstance(name, str) or not isinstance(item.get('dimension'), str):
            return None
        generated = added.setdefault(name, set())
        required.setdefault(name, set()).update(key for key in item['on'] if key not in generated)
        if item.get('file', filename) == filename:
            fields = required.setdefault(item['dimension'], set())
            fields.update(item['on'].values())
            fields.update(item['select'])
        generated.update(item['select'].values())
    for output in outputs:
        if not isinstance(output, dict):
            return None
        requests = output.get('sheets', [output])
        if not isinstance(requests, list):
            return None
        for item in requests:
            if not isinstance(item, dict) or not isinstance(item.get('sheet'), str):
                return None
            name = item['sheet']
            labels = item.get('group_by', []) if 'sum' in item else item.get('columns')
            if not isinstance(labels, list) or not isinstance(item.get('filters', []), list):
                return None
            fields = list(labels)
            if 'sum' in item:
                fields.append(item['sum'])
            for test in item.get('filters', []):
                if not isinstance(test, dict):
                    return None
                fields.append(test.get('column'))
            if not all(isinstance(label, str) for label in fields):
                return None
            required.setdefault(name, set()).update(set(fields) - added.get(name, set()))
    if not required or len(required) > 16 or not all(required.values()):
        return None
    return [{'sheet': name, 'headers': sorted(fields)} for name, fields in required.items()]


def verify_selection(result, expected):
    """Only the paired provider on the original snapshot can authorize a narrower selection."""
    if 'selection_coverage' not in result:
        return None
    proof = result['selection_coverage']
    complete = (result.get('status') in ('ok', 'partial') and result.get('partial') is (result['status'] == 'partial')
                and result.get('cell_value_coverage') == 'complete_within_declared_sheets'
                and result.get('omissions_affect_cell_values') is False)
    if (not expected or not isinstance(proof, dict) or proof.get('schema_version') != 'et_selection_v1'
            or not expected[1] or proof.get('source_sha256') != expected[0] or proof.get('requests') != expected[1]
            or result.get('schema_version') not in ('biff8_readonly_v1', 'ooxml_spreadsheet_readonly_v1')):
        raise ValueError('Missing or conflicting paired ET selection evidence')
    if not complete and (result.get('status') != 'partial' or result.get('partial') is not True
            or result.get('omissions_affect_cell_values') is not True
            or result.get('schema_version') not in ('biff8_readonly_v1', 'ooxml_spreadsheet_readonly_v1')
            or not isinstance(result.get('value_integrity'), dict) or result['value_integrity'].get('workbook_risk') is not False
            or not isinstance(result.get('recovery_summary'), dict) or result['recovery_summary'].get('unlocated_risk') is not False
            or result['recovery_summary'].get('remaining_value_risk') is not True):
        raise ValueError('Missing or conflicting paired ET selection evidence')
    regions = proof.get('regions')
    if not isinstance(regions, list) or len(regions) != len(expected[1]) or len(regions) != len(result['sheets']):
        raise ValueError('ET selection region count mismatch')
    for sheet, request, region in zip(result['sheets'], expected[1], regions):
        if (not isinstance(region, dict) or not isinstance(sheet, dict) or sheet.get('name') != request['sheet']
                or region.get('sheet') != request['sheet'] or region.get('range') != request.get('range')
                or region.get('status') != 'complete' or not _columns(region.get('required_columns'))
                or ('physical' in request and set(request['physical']) != set(region['required_columns']))):
            raise ValueError('Unverified paired ET selection')
        _check_projection(sheet, request, set(region['required_columns']))
    return regions


def _check_projection(sheet, request, required):
    cells = sheet.get('cells')
    if not isinstance(cells, dict):
        raise ValueError('Missing ET selection cells')
    if 'range' in request:
        ends = request['range'].split(':')
        top, left = address(ends[0])
        bottom, right = address(ends[-1])
        columns = {_col_letters(i) for i in range(left, right + 1)}
        if not required <= columns or ('physical' not in request and required != columns):
            raise ValueError('ET region does not cover the requested rectangle')
    else:
        top, left, bottom, right = 1, 1, 1048576, 16384
    labels = set(request.get('headers', []))
    matched = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        letter = _col_letters(col)
        if (not isinstance(cell, dict) or not (top <= row <= bottom and left <= col <= right)
                or (row != top and letter not in required)):
            raise ValueError('Cell outside verified ET selection')
        label = cell.get('value')
        if labels and row == top and isinstance(label, str) and label in labels:
            if label in matched or 'formula' in cell or cell.get('type') != 'text':
                raise ValueError('Ambiguous ET selection header')
            matched[label] = letter
    if labels and (set(matched) != labels or set(matched.values()) != required):
        raise ValueError('ET selection headers disagree with verified columns')


def _columns(values):
    return (isinstance(values, list) and 1 <= len(values) <= 256
            and all(isinstance(col, str) and re.fullmatch('[A-Z]{1,3}', col) for col in values)
            and len(set(values)) == len(values))


def calculation_scope(sources):
    """Check partial-source evidence in a digest-bound compute result, never an extraction page."""
    approved = []
    for source in sources.values():
        if (source.get('partial', False) is not False or source.get('unavailable') or source.get('merge_issues')
                or source.get('truncated') or source.get('has_more')):
            raise ValueError('Incomplete calculation source')
        fields = source.get('field_integrity')
        area = source.get('range_integrity')
        value = source.get('value_integrity', {})
        recovery = source.get('recovery_summary', {})
        if (not isinstance(value, dict) or not isinstance(recovery, dict) or value.get('workbook_risk') or recovery.get('unlocated_risk')
                or (fields is not None and (not isinstance(fields, dict) or fields.get('status') != 'complete'
                                           or fields.get('reasons') or fields.get('affected_cell_examples')
                                           or not (_columns(fields.get('required_columns')) or
                                                   (fields.get('row_basis') == 'physical_range' and fields.get('required_columns') == []))))):
            raise ValueError('Unverified calculation fields or workbook risk')
        if (source.get('cell_value_coverage', 'complete_within_declared_sheets') != 'complete_within_declared_sheets'
                or source.get('omissions_affect_cell_values') or value or recovery.get('remaining_value_risk')
                or (area is not None and (not isinstance(area, dict) or area.get('status') != 'complete'))):
            if (source.get('source_status') != 'partial' or source.get('source_partial') is not True
                    or fields is None or not isinstance(area, dict) or area.get('status') not in ('complete', 'unverified')
                    or source.get('omissions_affect_cell_values') is not True or value.get('workbook_risk') is not False
                    or recovery.get('unlocated_risk') is not False or recovery.get('remaining_value_risk') is not True
                    or not isinstance(source.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', source['sha256'])):
                raise ValueError('Incomplete ET calculation scope')
            approved.append({**{key: fields[key] for key in ('row_basis', 'row_scope') if key in fields},
                             'sheet': source.get('sheet'), 'range': source.get('range'), 'required_columns': fields['required_columns'],
                             'status': 'complete', 'source_status': 'partial'})
    return approved
