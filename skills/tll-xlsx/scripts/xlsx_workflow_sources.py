# SPDX-License-Identifier: MIT
"""Workflow source selection and multi-source combination helpers."""

from pathlib import Path

from tabular_result_input import diagnostic_name
from xlsx_workflow_quality import period_coverage
from xlsx_workflow_runtime import ET_SOURCE_SUFFIXES, MAX_WRITES, WorkflowError, fields, require, require_readable_region, text_field


def require_worksheet(book, sheet, field, *, target=False):
    """Identify a bad sheet selector without echoing file paths or sheet contents."""
    if not isinstance(sheet, str) or sheet not in book.cells:
        label = 'Unknown target worksheet' if target else 'Unknown worksheet'
        raise ValueError(f'{label} in {field}: {diagnostic_name(sheet)}. Use workflow inspect or workflow names to check the sheet name')


def selection(bounds, api):
    require(isinstance(bounds, str), 'Explicit range required')
    ends = bounds.split(':')
    require(len(ends) in (1, 2), 'Range must be A1 or A1:C10')
    try:
        first, last = api.address(ends[0]), api.address(ends[-1])
    except ValueError:
        raise ValueError('range must use valid A1 or A1:C10 cell coordinates') from None
    require(
        first[0] <= last[0] and first[1] <= last[1]
        and (last[0] - first[0] + 1) * (last[1] - first[1] + 1) <= 200000,
        'Reversed or oversized range',
    )
    return (*first, *last)


def exclusions(value, first, last):
    require(
        isinstance(value, list)
        and all(type(item) is int and first <= item <= last for item in value)
        and len(value) == len(set(value)),
        'exclude_rows must contain unique physical data row numbers within range',
    )
    return set(value)


def columns_for(selectors, columns, schema, api):
    require(isinstance(selectors, list) and 1 <= len(selectors) <= 8, 'Provide 1..8 key selectors')
    resolved = [api.headers.resolve_column(item, columns, schema) for item in selectors]
    require(len(resolved) == len(set(resolved)), 'Duplicate key selector')
    return resolved


def source_table(self, name, spec):
    fields(
        spec,
        ['path', 'sha256', 'sheet', 'range', 'header_rows', 'keys', 'unit', 'period', 'repeated_keys'],
        ['et_transfer', 'formulas', 'exclude_rows', 'filters', 'accept_partial', 'period_check'],
    )
    for key in ('unit', 'period'):
        text_field(spec[key], key)
    require(spec['repeated_keys'] in ('reject', 'aggregate'), 'repeated_keys must be reject or aggregate')
    require(type(spec.get('accept_partial', False)) is bool, 'accept_partial must be boolean')
    if spec.get('et_transfer') is True and hasattr(self.api, 'load_et_selection'):
        path = spec['path']
        require(Path(path).suffix.lower() in ET_SOURCE_SUFFIXES and Path(path).name == path, 'Expected a bare ET/ETT/XLS source')
        raw, digest = self.source_snapshot(spec)
        request = {'sheet': spec['sheet'], 'range': spec['range']}
        if name in self.sum_fields:
            request['physical'] = self.sum_fields[name]
        identity = (path, spec['sheet'], spec['range'], tuple(request.get('physical', [])))
        book = self.books.get(path) or self.books.get(identity)
        if book is None:
            book = self.api.load_et_selection(path, raw, digest, request)
            self.books[identity if getattr(book, 'verified_regions', None) else path] = book
    else:
        book = self.load(spec)
    if spec.get('formulas') == 'calculate' and self.api.is_native(book):
        book = self.api.open_snapshot(self.snapshots[spec['path']][0], spec['path'])
    if getattr(book, 'verified_regions', None):
        require(book.wps_source_status == 'ok' or spec.get('accept_partial', True), 'ET source is partial outside the verified selection')
        self.verified_regions.extend(dict(region, source_status=book.wps_source_status, source=name) for region in book.verified_regions)
    elif getattr(book, 'wps_source_status', 'ok') != 'ok':
        diagnostic = {
            'source': name,
            'source_status': book.wps_source_status,
            'source_issues': book.wps_issues,
            'source_coverage': book.wps_source_coverage,
        }
        declared_cells = (
            book.wps_source_coverage.get('cell_value_coverage') == 'complete_within_declared_sheets'
            and book.wps_source_coverage.get('omissions_affect_cell_values') is False
        )
        style_only = (
            book.wps_input_schema == 'ooxml_spreadsheet_readonly_v1'
            and bool(book.wps_issues)
            and all(isinstance(issue, dict) and issue.get('code') == 'style_metadata_not_interpreted' for issue in book.wps_issues)
            and not book.wps_source_coverage.get('omissions_affect_cell_values', False)
            and not book.wps_source_coverage.get('reading_assessment', {}).get('cell_values', {}).get('omissions_affect_cell_values', False)
        )
        if not spec.get('accept_partial', getattr(book, 'auto_metadata', False)) or not (declared_cells or style_only):
            raise WorkflowError(
                'Partial ET source requires explicit acceptance and declared cell coverage or allowlisted style-only omissions',
                {'source': diagnostic_name(name), 'source_status': 'partial', 'cell_value_coverage_declared': declared_cells},
            )
        diagnostic['accepted_scope'] = 'declared_cells' if declared_cells else 'style_only_issues; global_cell_coverage_not_asserted'
        diagnostic['metadata_only'] = getattr(book, 'metadata_only', False)
        identity = (spec['path'], spec['sha256'])
        if identity in self.source_notices:
            self.source_notices[identity]['sources'].append(name)
        else:
            diagnostic['sources'] = [name]
            self.source_notices[identity] = diagnostic
            self.warnings.append(diagnostic)
    require_worksheet(book, spec['sheet'], f'sources[{diagnostic_name(name)}].sheet')
    table = require_readable_region(
        self.api.analysis.region_from_book, book, spec['sheet'], spec['range'],
        header_rows=spec['header_rows'], formulas=spec.get('formulas', 'reject'),
    )
    cols, headers, rows, metadata = table
    if 'source_issues' in metadata:
        metadata = dict(metadata)
        metadata.pop('source_issues')
        metadata['source_diagnostics_ref'] = spec['sha256']
    excluded = exclusions(
        spec.get('exclude_rows', []),
        metadata['header_schema']['data_first_row'],
        selection(spec['range'], self.api.xlsx)[2],
    )
    _, _, _, filters = self.api.analysis.validate_query({'filters': spec.get('filters', [])}, cols, metadata['header_schema'])
    selected = self.api.select_rows(rows, excluded, filters)
    keys = columns_for(spec['keys'], cols, metadata['header_schema'], self.api)
    side = {'rows': selected, 'indices': [cols.index(key) for key in keys]}
    _, _, diagnostics = self.api.match.index_rows(side, 'never')
    if diagnostics['null_key_rows'] or spec['repeated_keys'] == 'reject' and diagnostics['duplicate_key_groups']:
        raise WorkflowError('Missing source keys or unapproved repeated keys: ' + name, diagnostics)
    if metadata['unverified_formula_caches']:
        self.warnings.append({'source': name, 'unverified_formula_caches': metadata['unverified_formula_caches']})
    metadata = {
        **metadata,
        'workflow_source': name,
        'source_path': spec['path'],
        'source_sha256': spec['sha256'],
        'selected_rows': len(selected),
        'explicit_excluded_rows': sorted(excluded),
        'filter_excluded_rows': len(rows) - len(excluded) - len(selected),
        'key_diagnostics': diagnostics,
        'unit': spec['unit'],
        'period': spec['period'],
        'filters': spec.get('filters', []),
    }
    if 'period_check' in spec:
        metadata['period_coverage'] = period_coverage((cols, headers, selected, metadata), keys, spec['period_check'], self.api)
        if metadata['period_coverage']['status'] == 'partial':
            self.warnings.append({'source': name, 'period_coverage': metadata['period_coverage']})
    return (cols, headers, selected, metadata), keys


def combine_sources(self, specs, tables, *, start_index=0):
    """Deduplicate compatible source rows before grouping by the template key."""
    reports = {}
    for spec_index, spec in enumerate(specs, start_index):
        fields(spec, ['id', 'sources', 'deduplicate_by', 'group_by', 'basis'])
        name = text_field(spec['id'], 'source union id')
        text_field(spec['basis'], 'source union basis')
        names = spec['sources']
        require(
            name not in tables and isinstance(names, list) and 2 <= len(names) <= 16
            and all(isinstance(key, str) and key in tables for key in names)
            and len(set(names)) == len(names),
            'Source union requires a new id and 2..16 distinct available sources',
        )
        columns, headers, _, first = tables[names[0]][0]
        schema = first['header_schema']
        paths = [column['path'] for column in schema['columns']]
        deduplicate_by = columns_for(spec['deduplicate_by'], columns, schema, self.api)
        group_by = columns_for(spec['group_by'], columns, schema, self.api)
        deduplicate_indices = [columns.index(column) for column in deduplicate_by]
        index = {}
        rows = []
        provenance = {}
        input_rows = 0
        for source_name in names:
            other_columns, other_headers, source_rows, metadata = tables[source_name][0]
            prefix = f'unions[{spec_index}] source {diagnostic_name(source_name)}'
            require(
                other_columns == columns and other_headers == headers
                and [column['path'] for column in metadata['header_schema']['columns']] == paths,
                f'{prefix} has different column paths. Align the selected ranges and headers',
            )
            for field in ('unit', 'period', 'date_system'):
                require(metadata.get(field) == first.get(field),
                        f'{prefix} has a different {field}. Stop publication and verify source compatibility')
            input_rows += len(source_rows)
            require(
                input_rows <= MAX_WRITES and input_rows * len(columns) <= 200000,
                'Source union exceeds 10000 selected rows or 200000 cells',
            )
            self.validate_union_group_keys(name, tables[source_name][0], group_by)
            for physical_row, values in source_rows:
                locator = {'source': source_name, 'physical_row': physical_row}
                key = tuple(tuple(values[idx]) for idx in deduplicate_indices)
                if any(kind == 'blank' or (kind, value) == ('text', '') for kind, value in key):
                    raise WorkflowError('Blank source union deduplication key', {'union': name, **locator})
                ordinal = index.get(key)
                if ordinal is None:
                    ordinal = len(rows) + 1
                    index[key] = ordinal
                    rows.append((ordinal, values))
                    provenance[ordinal] = [locator]
                elif rows[ordinal - 1][1] != values:
                    raise WorkflowError(
                        'Conflicting source union duplicate',
                        {'union': name, 'first': provenance[ordinal][0], 'conflicting': locator},
                    )
                else:
                    provenance[ordinal].append(locator)
        _, _, quality = self.api.match.index_rows({'rows': rows, 'indices': [columns.index(key) for key in group_by]}, 'never')
        lookup_chain = list(dict.fromkeys(step for source in names for step in tables[source][0][3].get('lookup_chain', [])))
        tables[name] = ((columns, headers, rows, {
            'workflow_source': name,
            'union_source': name,
            'lookup_chain': lookup_chain,
            'key_diagnostics': quality,
            'unit': first['unit'],
            'period': first['period'],
            'date_system': first['date_system'],
            'header_schema': schema,
            'source_rows': len(rows),
            'selected_rows': len(rows),
        }), group_by)
        reports[name] = {
            'definition': spec,
            'input_rows': input_rows,
            'retained_rows': len(rows),
            'duplicates_removed': input_rows - len(rows),
            'row_sources': provenance,
        }
    return reports
