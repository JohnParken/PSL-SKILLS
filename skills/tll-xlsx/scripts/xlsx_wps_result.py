# SPDX-License-Identifier: MIT
"""Validate a bounded WPS spreadsheet JSON result for existing read-only analysis.
No binary parser, conversion, formula evaluation, or file writing occurs here.
"""
from decimal import Decimal, InvalidOperation
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

from xlsx_et_selection import verify_selection

MAX_RESULT_BYTES = 16 * 1024 * 1024


def source_coverage(result):
    """Preserve optional source assertions, not a new analysis coverage schema.

    The entire JSON has already passed the byte/depth/finite-value gates. Check
    the fields used to describe coverage before carrying the original assessment
    through unchanged; older extraction results need not contain these fields.
    """
    fields = {}
    if 'issues_truncated' in result:
        if type(result['issues_truncated']) is not bool:
            raise ValueError('Invalid WPS issues truncation flag')
        fields['issues_truncated'] = result['issues_truncated']
    if 'cell_value_coverage' in result:
        coverage = result['cell_value_coverage']
        if coverage not in ('complete_within_declared_sheets', 'missing_formula_caches',
                            'unverified_due_to_best_effort_salvage'):
            raise ValueError('Invalid WPS cell value coverage')
        fields['cell_value_coverage'] = coverage
    if 'omissions_affect_cell_values' in result:
        omissions = result['omissions_affect_cell_values']
        if type(omissions) is not bool:
            raise ValueError('Invalid WPS cell value omissions flag')
        fields['omissions_affect_cell_values'] = omissions
    if {'cell_value_coverage', 'omissions_affect_cell_values'} <= fields.keys() and fields['omissions_affect_cell_values'] != (
            fields['cell_value_coverage'] != 'complete_within_declared_sheets'):
        raise ValueError('Conflicting WPS cell value coverage')
    if fields.get('cell_value_coverage') == 'unverified_due_to_best_effort_salvage' and result.get('status') != 'partial':
        raise ValueError('Unverified cell coverage requires partial status')
    if 'reading_assessment' in result:
        assessment = result['reading_assessment']
        if (not isinstance(assessment, dict)
                or assessment.get('schema_version') != 'wps_reading_assessment_v1'
                or assessment.get('outcome') != result['status']
                or assessment.get('full_format_verified') is not False
                or assessment.get('completeness') not in
                ('within_declared_scope', 'partial', 'no_content_delivered')):
            raise ValueError('Invalid WPS reading assessment')
        for key, expected_type in (('events', list), ('coverage', list), ('cell_values', dict)):
            if key in assessment and not isinstance(assessment[key], expected_type):
                raise ValueError('Invalid WPS reading assessment ' + key)
        expected_completeness = {'ok': 'within_declared_scope', 'partial': 'partial'}.get(result['status'])
        if expected_completeness is not None and assessment['completeness'] != expected_completeness:
            raise ValueError('Conflicting WPS reading assessment completeness')
        cell_values = assessment.get('cell_values', {})
        if ('coverage' in cell_values and cell_values['coverage'] not in
                ('complete_within_declared_sheets', 'missing_formula_caches',
                            'unverified_due_to_best_effort_salvage')):
            raise ValueError('Invalid WPS reading assessment cell coverage')
        if cell_values.get('coverage') == 'unverified_due_to_best_effort_salvage' and result.get('status') != 'partial':
            raise ValueError('Unverified cell coverage requires partial status')
        if ('omissions_affect_cell_values' in cell_values
                and type(cell_values['omissions_affect_cell_values']) is not bool):
            raise ValueError('Invalid WPS reading assessment cell omissions flag')
        if ('coverage' in cell_values and 'omissions_affect_cell_values' in cell_values
                and cell_values['omissions_affect_cell_values'] !=
                (cell_values['coverage'] != 'complete_within_declared_sheets')):
            raise ValueError('Conflicting WPS reading assessment cell coverage')
        for key, original_key in (('coverage', 'cell_value_coverage'),
                                  ('omissions_affect_cell_values', 'omissions_affect_cell_values')):
            if key in cell_values and original_key in fields and cell_values[key] != fields[original_key]:
                raise ValueError('Conflicting WPS reading assessment cell values')
        fields['reading_assessment'] = assessment
    for key in ('value_integrity', 'recovery_summary'):
        if key in result:
            if not isinstance(result[key], dict):
                raise ValueError('Invalid ET coverage details')
            fields[key] = result[key]
    recovery = fields.get('recovery_summary', {})
    if (('remaining_value_risk' in recovery and recovery['remaining_value_risk'] is not fields.get('omissions_affect_cell_values'))
            or (fields.get('omissions_affect_cell_values') is False and (fields.get('value_integrity') or recovery.get('unlocated_risk')))):
        raise ValueError('Conflicting ET recovery evidence')
    return fields


def load_result(path, address):
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('WPS JSON input must be a regular file')
        if before.st_size > MAX_RESULT_BYTES:
            raise ValueError('WPS JSON result exceeds 16 MiB before reading')
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            raw = stream.read(before.st_size + 1)
        after = os.fstat(descriptor)
        if (len(raw) != before.st_size or
                (before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError('WPS JSON input changed during read')
    finally:
        os.close(descriptor)
    return load_result_bytes(raw, address)


def load_result_bytes(raw, address, *, for_creation=False, for_workflow=False, expected_selection=None):
    """Validate an immutable extraction JSON snapshot with the file API's gates."""
    if not isinstance(raw, bytes) or len(raw) > MAX_RESULT_BYTES:
        raise ValueError('WPS JSON result must be bytes within 16 MiB')
    def reject_constant(value):
        raise ValueError('Nonfinite JSON constant refused: ' + value)
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError('Duplicate JSON member: ' + key)
            obj[key] = value
        return obj
    try:
        result = json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except RecursionError as exc:
        raise ValueError('WPS JSON nesting exceeds supported depth') from exc
    pending = [(result, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 64:
            raise ValueError('WPS JSON nesting exceeds 64')
        if isinstance(value, dict):
            pending.extend((item, depth+1) for item in value.values() if isinstance(item, (dict, list)))
        elif isinstance(value, list):
            pending.extend((item, depth+1) for item in value if isinstance(item, (dict, list)))
    if not isinstance(result, dict):
        raise ValueError('Require a WPS spreadsheet JSON object')
    schema = result.get('schema_version')
    if schema == 'biff5_readonly_v1' and result.get('biff_parsed') is True:
        max_row, max_col = 16384, 256
    elif schema == 'biff8_readonly_v1' and result.get('biff_parsed') is True:
        max_row, max_col = 65536, 256
    elif schema == 'ooxml_spreadsheet_readonly_v1' and result.get('spreadsheet_parsed') is True:
        max_row, max_col = 1048576, 16384
    else:
        raise ValueError('Require a successful supported WPS spreadsheet JSON schema')
    if result.get('status') not in ('ok', 'partial', 'read_biff8_subset', 'read_biff8_subset_with_diagnostics'):
        raise ValueError('Failed WPS extraction cannot be analyzed')
    if result.get('date_system') not in ('1900', '1904'):
        raise ValueError('Missing explicit WPS date system')
    coverage = source_coverage(result)
    sheets = result.get('sheets')
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= 128:
        raise ValueError('Invalid WPS result sheet list')
    regions = verify_selection(result, expected_selection)
    if regions:
        coverage['verified_regions'] = regions
    cells, merges = {}, {}
    count = 0
    for sheet in sheets:
        if not isinstance(sheet, dict) or not isinstance(sheet.get('name'), str) or not 1 <= len(sheet['name']) <= 31 or sheet['name'] in cells:
            raise ValueError('Invalid or duplicate WPS sheet name')
        name = sheet['name']
        source = sheet.get('cells')
        if not isinstance(source, dict):
            raise ValueError('Invalid WPS cells object')
        count += len(source)
        if count > 200000:
            raise ValueError('WPS result exceeds 200000 cells')
        cells[name] = {}
        for coordinate, cell in source.items():
            row, col = address(coordinate)
            if row > max_row or col > max_col or coordinate != coordinate.upper() or not isinstance(cell, dict):
                raise ValueError('Invalid WPS result cell')
            kind, value = cell.get('type'), cell.get('value')
            if kind == 'number':
                if not isinstance(value, str) or len(value) > 1000:
                    raise ValueError('WPS numeric JSON values must be bounded decimal strings')
                try:
                    value = Decimal(value)
                except InvalidOperation as exc:
                    raise ValueError('Invalid WPS numeric value') from exc
                if not value.is_finite() or abs(value.adjusted()) > 1000:
                    raise ValueError('Nonfinite or oversized WPS number')
            elif kind == 'boolean':
                if type(value) is not bool:
                    raise ValueError('Invalid WPS boolean')
            elif kind in ('text', 'error'):
                if not isinstance(value, str) or len(value) > 32767:
                    raise ValueError('Invalid WPS text/error')
            elif kind == 'blank':
                if value is not None:
                    raise ValueError('Invalid WPS blank')
            else:
                raise ValueError('Unknown WPS cell type')
            mapped = {**cell, 'value': value, 'type': 'e' if kind == 'error' else kind}
            if 'formula' in cell:
                if not isinstance(cell['formula'], dict):
                    raise ValueError('Invalid opaque formula metadata')
                # Existing analysis requires explicit cached opt-in. Preserve missing/error.
                if cell.get('cache_status') == 'unverified_empty_string':
                    mapped['cache_status'] = 'unverified'
            cells[name][coordinate] = mapped
        values = sheet.get('merges', [])
        if not isinstance(values, list) or len(values) > 256:
            raise ValueError('Invalid WPS merge list')
        merges[name] = []
        for merge in values:
            if not isinstance(merge, dict) or not isinstance(merge.get('range'), str):
                raise ValueError('Invalid WPS merge')
            ends = merge['range'].split(':')
            if len(ends) != 2:
                raise ValueError('Invalid WPS merge range')
            first, last = address(ends[0]), address(ends[1])
            if not (1 <= first[0] <= last[0] <= max_row and 1 <= first[1] <= last[1] <= max_col):
                raise ValueError('WPS merge out of range')
            merges[name].append({'ref': merge['range']})
    safe = _handoff_quality(result, sheets, cells, count) if for_workflow or for_creation else False
    if for_creation:
        if (result['status'] not in ('ok', 'partial') or result.get('partial') is not (result['status'] == 'partial')
                or (not regions and (result.get('cell_value_coverage') != 'complete_within_declared_sheets'
                                     or result.get('omissions_affect_cell_values') is not False))
                or result.get('cell_count') != count or result.get('omitted_cell_records')
                or result.get('truncated') or result.get('has_more')):
            raise ValueError('ET creation needs complete, untruncated cells and matching cell_count')
        sheet_status = result.get('sheet_coverage')
        if sheet_status is not None and (not isinstance(sheet_status, dict)
                                         or sheet_status.get('declared') != len(sheets)
                                         or sheet_status.get('read') != len(sheets)
                                         or sheet_status.get('partial') or sheet_status.get('not_read')):
            raise ValueError('Incomplete ET sheet coverage')
        for sheet in sheets:
            visibility = sheet.get('visibility', {})
            if not isinstance(visibility, dict):
                raise ValueError('Invalid ET visibility')
            for dimension in ('rows', 'columns'):
                records = visibility.get(dimension, [])
                if not isinstance(records, list) or any(not isinstance(item, dict) or item.get('hidden_saved') for item in records):
                    raise ValueError('Hidden ET rows or columns cannot be published as visible data')
            if (sheet.get('hidden_state', 0) or sheet.get('state', 'visible') != 'visible'
                    or sheet.get('read_status', 'read') != 'read'):
                raise ValueError('Hidden or unread ET sheets cannot be published as visible data')
    return SimpleNamespace(cells=cells, date1904=result['date_system'] == '1904',
                           verified_regions=regions, metadata_only=safe, auto_metadata=safe and result.get("cell_count") == count and result.get("partial") is True,
                           wps_merges=merges, wps_input_schema=schema, wps_source_status=result['status'],
                           wps_issues=result.get('issues', []), wps_source_coverage=coverage)


def _metadata_issue(issue):
    """Only classify relationships when every occurrence has specific evidence."""
    if not isinstance(issue, dict):
        return False
    code = issue.get('code')
    if code in ('non_cell_metadata_not_decoded', 'style_metadata_not_interpreted',
                'workbook_metadata_not_interpreted', 'worksheet_metadata_not_interpreted'):
        return True
    if code in ('unknown_drawing_object', 'unknown_officeart_atoms', 'drawing_payload_isolated'):
        return issue.get('cell_value_impact') == 'none_within_stored_values'
    samples = issue.get('samples')
    if (not isinstance(samples, list) or not samples or type(issue.get('count')) is not int
            or issue['count'] != len(samples) or not all(isinstance(item, dict) for item in samples)):
        return False
    if code in ('unknown_relationship_type_ignored', 'root_relationship_not_followed'):
        allowed = ('http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties',
                   'http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties')
        return all(item.get('part') == '_rels/.rels' and item.get('relationship_type') in allowed for item in samples)
    if code == 'workbook_relationship_not_followed':
        return all(item.get('relationship_kind') == 'theme' for item in samples)
    if code == 'unrelated_package_part_not_read':
        return all(item.get('part') in ('docProps/core.xml', 'docProps/app.xml', 'xl/theme/theme1.xml') for item in samples)
    return False


def _accepted_metadata(issues, result):
    if not isinstance(issues, list) or not issues or not all(isinstance(item, dict) for item in issues):
        return False
    isolated = set()
    if result.get('schema_version') == 'biff8_readonly_v1' and result.get('recovery_summary', {}).get('remaining_value_risk') is False:
        isolated = {(item['sheet'], item['record_offset']) for item in issues
                    if item.get('code') == 'drawing_payload_isolated' and _metadata_issue(item)
                    and isinstance(item.get('sheet'), str) and type(item.get('record_offset')) is int}
    for item in issues:
        if _metadata_issue(item):
            continue
        if (item.get('code') != 'drawing_frame_invalid' or not isinstance(item.get('sheet'), str)
                or type(item.get('record_offset')) is not int or (item['sheet'], item['record_offset']) not in isolated):
            return False
    return True


def _handoff_quality(result, sheets, cells, count):
    """Reject incomplete handoffs even when a producer claims complete values."""
    status = result.get('sheet_coverage')
    legacy = result.get('schema_version') == 'biff5_readonly_v1' and result.get('status') == 'partial'
    readable = ('read', 'partial') if legacy else ('read',)
    if (result.get('truncated') or result.get('has_more') or result.get('omitted_cell_records')
            or ('cell_count' in result and (type(result['cell_count']) is not int or result['cell_count'] != count))
            or ('partial' in result and result['partial'] is not (result['status'] == 'partial'))
            or (status is not None and (not isinstance(status, dict) or status.get('declared') != len(sheets)
                                        or status.get('read') != len(sheets) or (status.get('partial') and not legacy) or status.get('not_read')))
            or any(sheet.get('read_status', 'read') not in readable or sheet.get('truncated') or sheet.get('has_more')
                   or sheet.get('omitted_cell_records') for sheet in sheets)):
        raise ValueError('Incomplete ET handoff: check truncation, sheet coverage and cell counts')
    issues = result.get('issues')
    return (not legacy and result.get('status') == 'partial' and result.get('issues_truncated') is False
            and result.get('cell_value_coverage') == 'complete_within_declared_sheets'
            and result.get('omissions_affect_cell_values') is False
            and _accepted_metadata(issues, result)
            and not any(cell['type'] == 'e' or cell.get('text_truncated')
                        or ('formula' in cell and (cell['value'] is None or cell.get('cache_status') != 'unverified'))
                        for sheet in cells.values() for cell in sheet.values()))
