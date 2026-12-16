# SPDX-License-Identifier: MIT
"""Inspect sources, validate an explicit multi-source plan, and fill an XLSX copy."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tabular_result_input import diagnostic_name
from xlsx_content_guard import ContentError, add_options, options
from xlsx_delivery import archive_verified_outputs, publish_output_bytes
from xlsx_workflow_quality import business_checks, period_coverage, ratio_metric
from xlsx_workflow_sources import (combine_sources, columns_for, exclusions, require_worksheet, selection, source_table)
from xlsx_workflow_runtime import (
    ARCHIVE_DIAGNOSTIC_FIELD,
    ARCHIVE_RECEIPT_FIELDS,
    MAX_REPORT_BYTES,
    MAX_WRITES,
    SCHEMA,
    WorkflowBackend,
    WorkflowError,
    bounded_result,
    encode,
    fields,
    membership,
    probe,
    read_request,
    require,
    require_readable_region,
    safe_calculation_failure,
    snapshot,
    task_path,
    text_field,
    workflow_source_stages,
    write_read_result,
)









class Workflow:
    source_table = source_table
    combine_sources = combine_sources

    def __init__(self, backend=None):
        self.api = backend or WorkflowBackend()
        self.snapshots = {}
        self.books = {}
        self.sum_fields = {}
        self.verified_regions = []
        self.metadata_views = {}
        self.warnings = []
        self.source_notices = {}
        self.publication = {'output_written': False, 'audit_written': False, 'verification': 'not_run'}

    def source_snapshot(self, spec):
        path = spec['path']
        if path not in self.snapshots:
            require(len(self.snapshots) < 17, 'At most 16 source files plus one template')
            raw, digest = snapshot(path)
            require(
                sum(len(item[0]) for item in self.snapshots.values()) + len(raw) <= 128 * 1024 * 1024,
                'Combined source snapshots exceed 128 MiB',
            )
            self.snapshots[path] = (raw, digest)
        if 'sha256' in spec:
            require(spec['sha256'] == self.snapshots[path][1], 'Source changed. Stop writing and use workflow inspect to rebuild the mapping')
        return self.snapshots[path]

    def load(self, spec):
        path = spec['path']
        raw, _digest = self.source_snapshot(spec)
        direct = spec.get('et_transfer', False)
        require(type(direct) is bool, 'et_transfer must be boolean')
        if direct:
            require(Path(path).suffix.lower() in ('.et', '.ett') and Path(path).name == path, 'Expected a bare ET/ETT source')
        if path not in self.books:
            loader = self.api.load_et if direct else self.api.load
            self.books[path] = self.parse_source(path, raw, loader)
        elif Path(path).suffix.lower() in ('.et', '.ett'):
            require(direct, 'All references to this ET original need et_transfer=true')
        return self.books[path]

    @staticmethod
    def parse_source(path, raw, loader):
        try:
            return loader(path, raw)
        except Exception as exc:
            next_action = ('Use et_cli.py run with --profile full to export read-only JSON' if Path(path).suffix.lower() in ('.et', '.ett')
                           else 'Check the source with its read-only reader')
            raise WorkflowError(
                'Source parsing failed. Stop publication. ' + next_action,
                {
                    'source_error_type': type(exc).__name__,
                },
            ) from None

    def names(self, request):
        """Discover names without cell previews; bind continuation to source bytes."""
        fields(request, ['path'], ['sha256', 'offset', 'limit'])
        offset = request.get('offset', 0)
        limit = request.get('limit', 32)
        require(type(offset) is int and offset >= 0, 'offset must be a nonnegative integer')
        require(type(limit) is int and 1 <= limit <= 100, 'limit must be an integer in 1..100')
        require(offset == 0 or 'sha256' in request, 'Continuation requires source sha256')
        raw, _digest = self.source_snapshot(request)
        if request['path'] not in self.metadata_views:
            self.metadata_views[request['path']] = self.parse_source(request['path'], raw, self.api.metadata)
        metadata = self.metadata_views[request['path']]
        sheet_names = metadata['sheet_names']
        require(offset <= len(sheet_names), 'offset exceeds worksheet count')
        status = 'native_loaded' if metadata['native'] else metadata['source_status']
        result = {
            'schema_version': 'table_workflow_names_v1',
            'operation': 'names',
            'status': 'inspected' if status in ('ok', 'native_loaded') else 'partial',
            'path': request['path'],
            'sha256': self.snapshots[request['path']][1],
            'source_status': status,
            'source_partial_count': int(status not in ('ok', 'native_loaded')),
            'complete_data_for_computation': False,
            'offset': offset,
            'total_names': len(sheet_names),
            'names': [],
            'next_offset': None,
            'names_omitted': len(sheet_names) - offset,
            'next': 'Continue names with the same path and sha256; inspect this file for source diagnostics and sheet previews',
        }
        for name in sheet_names[offset:offset + limit]:
            result['names'].append(name)
            if len(encode(result).encode('utf-8')) + 1 > 23000:
                result['names'].pop()
                break
        consumed = offset + len(result['names'])
        require(consumed > offset or offset == len(sheet_names), 'Worksheet name or source identity exceeds output budget')
        result['next_offset'] = consumed if consumed < len(sheet_names) else None
        result['names_omitted'] = len(sheet_names) - consumed
        return result

    def inspect(self, request):
        fields(request, ['files'])
        require(isinstance(request['files'], list) and 1 <= len(request['files']) <= 17, 'Inspect 1..17 explicitly supplied files')
        results = []
        for file_index, spec in enumerate(request['files']):
            fields(spec, ['path'], ['sheet', 'range', 'et_transfer'])
            book = self.load(spec)
            sheet_names = list(book.cells)
            if 'sheet' in spec:
                require_worksheet(book, spec['sheet'], f'files[{file_index}].sheet')
                sheet_names = [spec['sheet']]
            sheets = []
            for name in sheet_names[:8]:
                cells = book.cells[name]
                positions = self.api.addresses(list(cells))
                last_row = max((pos[0] for pos in positions), default=1)
                last_col = max((pos[1] for pos in positions), default=1)
                bounds = selection(spec['range'], self.api.xlsx) if 'range' in spec else (1, 1, last_row, last_col)
                first_row, first_col, end_row, end_col = bounds
                preview = []
                for row in range(first_row, min(end_row, first_row + 3) + 1):
                    for col in range(first_col, min(end_col, first_col + 7) + 1):
                        ref = self.api.analysis.column_name(col) + str(row)
                        cell = cells.get(ref, {})
                        value = cell.get('value')
                        rendered = '' if value is None else str(value)
                        preview.append({
                            'cell': ref,
                            'type': self.api.analysis.typed_value(cell)[0],
                            'value_preview': rendered[:100],
                            'value_truncated': len(rendered) > 100,
                            'formula': cell.get('formula') is not None,
                            'cache_status': cell.get('cache_status'),
                        })
                merges = self.api.merges(book, name)
                sheets.append({
                    'name': name,
                    'stored_cells': len(cells),
                    'last_row': last_row,
                    'last_column': last_col,
                    'formula_count': sum(cell.get('formula') is not None for cell in cells.values()),
                    'merges': merges[:20],
                    'merges_omitted': max(0, len(merges) - 20),
                    'preview': preview,
                    'preview_only': True,
                    'selected_bounds': bounds,
                    'unshown_positions': (end_row - first_row + 1) * (end_col - first_col + 1) - len(preview),
                })
            issues = getattr(book, 'wps_issues', [])
            results.append({
                'path': spec['path'],
                'sha256': self.snapshots[spec['path']][1],
                'source_status': 'native_loaded' if self.api.is_native(book) else getattr(book, 'wps_source_status', 'ok'),
                'metadata_only': getattr(book, 'auto_metadata', False),
                'source_issues': issues[:5],
                'source_issues_omitted': max(0, len(issues) - 5),
                'source_coverage': getattr(book, 'wps_source_coverage', {}),
                'sheets': sheets,
                'sheets_omitted': max(0, len(sheet_names) - 8),
            })
        partial_count = sum(file['source_status'] not in ('ok', 'native_loaded') for file in results)
        return {
            'schema_version': 'table_workflow_inspection_v1',
            'status': 'partial' if any(f['source_status'] not in ('ok', 'native_loaded') and not f['metadata_only'] for f in results) else 'inspected',
            'operation': 'inspect',
            'source_partial_count': partial_count,
            'files': results,
            'complete_data_for_computation': False,
            'next': 'Resolve roles, ranges, keys, units and periods; build an explicit plan',
        }


    def enrich(self, specs, tables, raw_names):
        reports = {}
        for spec in specs:
            fields(
                spec,
                ['id', 'left', 'right', 'left_keys', 'right_keys', 'columns', 'relationship', 'max_rows', 'keys', 'repeated_keys', 'basis'],
            )
            name = text_field(spec['id'], 'lookup id')
            text_field(spec['basis'], 'lookup basis')
            require(
                name not in tables and spec['left'] in tables and spec['right'] in raw_names,
                'Lookup requires a new id, available left table and raw right dimension',
            )
            require(spec['repeated_keys'] in ('reject', 'aggregate'), 'Lookup grouping repeated_keys must be reject or aggregate')
            left, _ = tables[spec['left']]
            right, _ = tables[spec['right']]
            table, report = self.api.lookup(
                left, right, {key: spec[key] for key in ('left_keys', 'right_keys', 'columns', 'relationship', 'max_rows')},
            )
            keys = columns_for(spec['keys'], table[0], table[3]['header_schema'], self.api)
            _, _, quality = self.api.match.index_rows({'rows': table[2], 'indices': [table[0].index(key) for key in keys]}, 'never')
            if quality['null_key_rows'] or spec['repeated_keys'] == 'reject' and quality['duplicate_key_groups']:
                raise WorkflowError('Enriched grouping keys are missing or duplicated without aggregate policy', quality)
            table[3].update(lookup_chain=[*left[3].get('lookup_chain', []), name], workflow_source=name, key_diagnostics=quality)
            tables[name] = (table, keys)
            reports[name] = {'definition': spec, 'left': spec['left'], 'right': spec['right'], **report}
        return reports


    def validate_union_group_keys(self, name, table, group_by):
        columns, _, rows, metadata = table
        indexed = {'rows': rows, 'indices': [columns.index(key) for key in group_by]}
        _, _, diagnostics = self.api.match.index_rows(indexed, 'never')
        if diagnostics['null_key_rows']:
            raise WorkflowError(
                'Blank source union grouping key',
                {'union': name, 'source': metadata['workflow_source'], 'key_diagnostics': diagnostics},
            )

    def target(self, spec):
        fields(spec, ['path', 'sha256', 'sheet', 'range', 'header_rows', 'keys', 'columns'], ['exclude_rows', 'overwrite'])
        require(Path(spec['path']).suffix.lower() == '.xlsx', 'First-stage target must be an existing XLSX template')
        require(spec.get('overwrite', 'blank_only') in ('blank_only', 'replace_values'), 'Unknown overwrite policy')
        book = self.load(spec)
        require_worksheet(book, spec['sheet'], 'target.sheet', target=True)
        bounds = selection(spec['range'], self.api.xlsx)
        cells = book.cells[spec['sheet']]

        def read_cell(ref):
            cell = cells.get(ref, {})
            require(cell.get('formula') is None and cell.get('type') != 'e', 'Formula/error in target header or key: ' + ref)
            return self.api.analysis.typed_value(cell)

        schema = self.api.target_headers(book, spec['sheet'], bounds, spec['header_rows'], read_cell)
        cols = [item['column'] for item in schema['columns']]
        keys = columns_for(spec['keys'], cols, schema, self.api)
        excluded = exclusions(spec.get('exclude_rows', []), schema['data_first_row'], bounds[2])
        row_numbers = [row for row in range(schema['data_first_row'], bounds[2] + 1) if row not in excluded]
        require(row_numbers, 'target.range has no data rows. Include rows below header_rows and check exclude_rows')
        require(len(row_numbers) <= MAX_WRITES, 'target.range exceeds the 10000-row write limit. Narrow the target range')
        key_cells = []
        for row in row_numbers:
            for col in keys:
                ref = col + str(row)
                cell = cells.get(ref, {})
                require(cell.get('formula') is None and cell.get('type') != 'e', 'Formula/error in target header or key: ' + ref)
                key_cells.append(cell)
        values = self.api.typed_values(key_cells)
        require(len(values) == len(key_cells), 'Incomplete target key values')
        rows = [(row, values[index * len(keys):(index + 1) * len(keys)]) for index, row in enumerate(row_numbers)]
        side = {'rows': rows, 'indices': list(range(len(keys)))}
        _, key_by_row, diagnostics = self.api.match.index_rows(side, 'never')
        if diagnostics['null_key_rows'] or diagnostics['duplicate_key_groups']:
            raise WorkflowError('Target keys must be present and unique', diagnostics)
        require(isinstance(spec['columns'], list) and 1 <= len(spec['columns']) <= 64, 'Target needs 1..64 mapped columns')
        require(len(rows) * len(spec['columns']) <= MAX_WRITES, 'More than 10000 target writes')
        outputs = []
        used = set(keys)
        for item in spec['columns']:
            fields(item, ['column', 'metric', 'unit', 'period', 'decimals'], ['number_format'])
            col = self.api.headers.resolve_column(item['column'], cols, schema)
            require(col not in used, 'Repeated target column or attempted key overwrite')
            used.add(col)
            require(type(item['decimals']) is int and 0 <= item['decimals'] <= 12, 'decimals must be 0..12')
            if 'number_format' in item:
                code = item['number_format']
                require(isinstance(code, str) and 1 <= len(code) <= 256, 'number_format must be 1..256 characters')
            outputs.append({**item, 'column': col})
        return book, schema, key_by_row, outputs

    def _sum_fill(self, plan):
        """Expand an explicit single-key sum into the canonical checked workflow."""
        fields(plan, ['schema_version', 'target', 'sources', 'unit'], ['decimals', 'missing_target'])
        require(plan.get('missing_target', 'reject') in ('reject', 'keep_blank'), 'Use reject or keep_blank')
        fields(plan['target'], ['path', 'sheet', 'range', 'key'], ['sha256', 'overwrite'])
        require(isinstance(plan['sources'], list) and 1 <= len(plan['sources']) <= 16, 'Expected 1..16 sum sources')
        target = dict(plan['target'])
        target.update(keys=[target.pop('key')], header_rows='1', columns=[], sha256=self.source_snapshot(target)[1])
        sources = {}
        metrics = []
        for index, spec in enumerate(plan['sources']):
            fields(spec, ['path', 'sheet', 'range', 'key', 'measure', 'column', 'period'], ['sha256'])
            name = f'src{index}'
            sources[name] = dict(path=spec['path'], sheet=spec['sheet'], range=spec['range'], keys=[spec['key']],
                                 sha256=self.source_snapshot(spec)[1], et_transfer=True, unit=plan['unit'], period=spec['period'],
                                 header_rows='1', repeated_keys='aggregate')
            metric = f'sum{index}'
            metrics.append(dict(id=metric, source=name, operation='sum', measure=spec['measure'], basis=spec['period'],
                                missing_target=plan.get('missing_target', 'reject')))
            target['columns'].append(dict(column=spec['column'], metric=metric, unit=plan['unit'],
                                          period=spec['period'], decimals=plan.get('decimals', 2)))
        return dict(schema_version=SCHEMA, sources=sources, metrics=metrics, target=target)

    def prepare(self, plan):
        self.sum_fields = {}
        self.verified_regions = []
        if isinstance(plan, dict) and plan.get('schema_version') == 'et_sum_fill_v1':
            plan = self._sum_fill(plan)
            for metric in plan['metrics']:
                alias = metric['source']
                columns = [*plan['sources'][alias]['keys'], metric['measure']]
                if all(isinstance(col, str) and col.isalpha() and col.isascii() and col.isupper() and len(col) <= 3 for col in columns):
                    self.sum_fields[alias] = columns
        self.warnings = []
        self.source_notices = {}
        fields(plan, ['schema_version', 'sources', 'target', 'metrics'], ['derived', 'lookups', 'checks', 'unions'])
        require(plan['schema_version'] == SCHEMA, 'Unsupported workflow plan schema')
        require(isinstance(plan['sources'], dict) and 1 <= len(plan['sources']) <= 16, 'Provide 1..16 named source regions')
        template, target_schema, target_keys, outputs = self.target(plan['target'])
        require(
            all(not task_path(item['path']).samefile(task_path(plan['target']['path'])) for item in plan['sources'].values()),
            'Template cannot also be a source, including path aliases',
        )
        tables = {name: self.source_table(name, spec) for name, spec in plan['sources'].items()}
        lookup_reports, unions = {}, {}
        for field, index, spec in workflow_source_stages(plan, plan['sources']):
            if field == 'lookups':
                lookup_reports.update(self.enrich([spec], tables, plan['sources']))
            else:
                unions.update(self.combine_sources([spec], tables, start_index=index))
        metrics = {}
        metric_reports = {}
        require(isinstance(plan['metrics'], list) and 1 <= len(plan['metrics']) <= 64, 'Provide 1..64 aggregate metrics')
        for metric in plan['metrics']:
            fields(metric, ['id', 'source', 'operation', 'basis'], ['measure', 'missing', 'missing_target', 'scale', 'unit'])
            name = text_field(metric['id'], 'metric id')
            text_field(metric['basis'], 'metric basis')
            require(name not in metrics and metric['source'] in tables, 'Duplicate metric id or unknown source')
            operation = metric['operation']
            require(operation in ('sum', 'count', 'min', 'max', 'mean'), 'Unsupported aggregation')
            require(metric.get('missing', 'reject') in ('reject', 'omit', 'blank'), 'missing must be reject, omit or blank')
            require(metric.get('missing_target', 'reject') in ('reject', 'blank', 'keep_blank'), 'Invalid missing_target policy')
            table, keys = tables[metric['source']]
            require(len(keys) == len(next(iter(target_keys.values()))), 'Source and target key arity differs')
            require(operation == 'count' or 'measure' in metric, 'Numeric aggregation requires a measure')
            require(operation != 'count' or 'measure' not in metric, 'count counts rows; omit measure')
            query = {'group_by': keys}
            if operation != 'count':
                query['measure'] = metric['measure']
                measure_column = self.api.headers.resolve_column(metric['measure'], table[0], table[3]['header_schema'])
                require(not measure_column.startswith('lookup:'), 'Dimension columns are attributes; aggregate only original fact measures')
            summary = self.api.analysis.summarize_region(table, query)
            summary['aggregation_input_rows'] = len(table[2])
            summary['excluded_rows'] = summary['source_rows'] - summary['selected_rows']
            source = table[3]
            scale = Decimal(str(metric.get('scale', '1')))
            require(scale.is_finite() and scale > 0 and abs(scale.adjusted()) <= 100, 'scale must be a bounded positive decimal')
            unit = metric.get('unit', 'rows' if operation == 'count' else source['unit'])
            text_field(unit, 'metric unit')
            require(operation != 'count' or scale == 1 and unit == 'rows', 'Row counts cannot be unit-scaled')
            require(scale == 1 or 'unit' in metric, 'Scaling requires explicit output unit')
            require(scale != 1 or unit == ('rows' if operation == 'count' else source['unit']), 'Changed unit requires an explicit non-unit scale')
            index = {}
            for group in summary['groups']:
                if group['blank_measure'] and metric.get('missing', 'reject') == 'reject':
                    raise WorkflowError(
                        'Blank measure requires explicit missing=omit: ' + name,
                        {'blank_measure': group['blank_measure'], 'source': metric['source']},
                    )
                value = Decimal(group['rows']) if operation == 'count' else group['numeric'][operation]
                if group['blank_measure'] and metric.get('missing') == 'blank':
                    value = None
                require(value is not None or metric.get('missing') == 'blank', 'No numeric observations for metric: ' + name)
                key = tuple((item['type'], item['value']) for item in group['keys'])
                index[key] = None if value is None else self.api.math.exact(lambda val=value, sc=scale: val * sc)
            require(index or metric.get('missing_target') == 'blank', 'Metric selected no source rows: ' + name)
            if metric.get('missing') == 'omit' and any(g['blank_measure'] for g in summary['groups']):
                self.warnings.append({'metric': name, 'blank_measures_omitted': sum(g['blank_measure'] for g in summary['groups'])})
            target_set = set(target_keys.values())
            missing = target_set - set(index)
            if missing and metric.get('missing_target') not in ('blank', 'keep_blank'):
                unmatched_rows = [row for row, key in target_keys.items() if key in missing]
                raise WorkflowError(
                    'Unmatched target keys for metric ' + name + ': ' + str(len(missing)),
                    {
                        'metric': name,
                        'target_sheet': plan['target']['sheet'],
                        'target_rows': unmatched_rows[:10],
                        'target_rows_omitted': max(0, len(unmatched_rows) - 10),
                    },
                )
            if missing and metric.get('missing_target') == 'keep_blank':
                require(operation == 'sum' and not plan.get('derived') and not plan.get('checks'), 'keep_blank requires a direct sum without derived fields or checks')
                index.update((key, None) for key in missing)
            elif missing:
                self.warnings.append({'metric': name, 'unmatched_target_keys': len(missing), 'action': 'blank'})
                index.update((key, None) for key in missing)
            retained_blanks = missing if metric.get('missing_target') == 'keep_blank' else set()
            blank_groups = sum(value is None and key not in retained_blanks for key, value in index.items())
            if blank_groups:
                self.warnings.append({'metric': name, 'blank_group_results': blank_groups})
            metrics[name] = {
                'retained_blanks': retained_blanks,
                'values': index,
                'unit': unit,
                'period': source['period'],
                'domain': 'source_groups',
                'source_keys': [key for key in index if key not in missing],
            }
            metric_reports[name] = {
                'definition': metric,
                'summary': summary,
                'unit': unit,
                'period': source['period'],
                'unmatched_source_groups': len(set(index) - target_set),
                'unmatched_target_keys': len(missing),
                'row_membership': membership(self.api, table, keys, unions),
            }
        derived = plan.get('derived', [])
        require(isinstance(derived, list) and len(derived) <= 64, 'At most 64 derived metrics')
        for item in derived:
            if 'operation' in item:
                name = text_field(item['id'], 'derived id')
                require(name not in metrics, 'Duplicate derived metric')
                metrics[name] = ratio_metric(item, metrics, target_keys, self.api, self.warnings)
                metric_reports[name] = {'definition': item, 'arithmetic': 'XLSX Decimal ratio; explicit exceptional-value policies'}
                continue
            fields(item, ['id', 'formula', 'bindings', 'unit', 'period', 'basis'], ['missing'])
            name = text_field(item['id'], 'derived id')
            for field in ('formula', 'unit', 'period', 'basis'):
                text_field(item[field], field)
            require(
                name not in metrics and isinstance(item['bindings'], dict) and 1 <= len(item['bindings']) <= 16,
                'Duplicate metric or invalid formula bindings',
            )
            require(item.get('missing', 'reject') in ('reject', 'blank'), 'Derived missing must be reject or blank')
            for ref, dependency in item['bindings'].items():
                require(self.api.xlsx.address(ref)[0] == 1 and ref == ref.upper(), 'Formula bindings use uppercase row-1 cell addresses')
                require(dependency in metrics, 'Derived metrics must reference earlier declared metrics')
            values = {}
            requests = []
            for key in set(target_keys.values()):
                if any(metrics[dependency]['values'][key] is None for dependency in item['bindings'].values()):
                    require(item.get('missing', 'reject') == 'blank', 'Missing input for derived metric: ' + name)
                    values[key] = None
                    continue
                requests.append((key, {ref: metrics[dependency]['values'][key] for ref, dependency in item['bindings'].items()}))
            evaluated = self.api.evaluate_many(item['formula'], 'Metrics', [bindings for _, bindings in requests])
            for (key, _), value in zip(requests, evaluated):
                require(isinstance(value, Decimal) and value.is_finite(), 'Derived result must be a finite number')
                values[key] = value
            if any(value is None for value in values.values()):
                self.warnings.append({'metric': name, 'blank_derived_results': sum(value is None for value in values.values())})
            metrics[name] = {'values': values, 'unit': item['unit'], 'period': item['period'], 'domain': 'target_keys'}
            metric_reports[name] = {'definition': item, 'arithmetic': 'XLSX Decimal formula subset; 34 significant digits; not Excel equivalence'}
        checks = business_checks(plan.get('checks', []), metrics, target_keys, self.api, self.warnings)
        patch = {}
        writes = []
        for mapping in outputs:
            require(mapping['metric'] in metrics, 'Unknown target metric')
            metric = metrics[mapping['metric']]
            require((mapping['unit'], mapping['period']) == (metric['unit'], metric['period']), 'Target unit/period differs from metric declaration')
            rounding_keys = [key for key in target_keys.values() if metric['values'][key] is not None]
            rounded_values = (
                self.api.evaluate_many(
                    'ROUND(A1,' + str(mapping['decimals']) + ')',
                    'Metrics',
                    [{'A1': metric['values'][key]} for key in rounding_keys],
                )
                if rounding_keys else []
            )
            require(len(rounded_values) == len(rounding_keys), 'Incomplete rounding results')
            rounded_by_key = dict(zip(rounding_keys, rounded_values))
            for row, key in target_keys.items():
                ref = mapping['column'] + str(row)
                previous = template.cells[plan['target']['sheet']].get(ref, {})
                require(previous.get('formula') is None, 'Cannot overwrite a target formula: ' + ref)
                if key in metric.get('retained_blanks', ()):
                    require(previous.get('value') is None, 'keep_blank requires an empty target: ' + ref)
                    continue
                require(
                    plan['target'].get('overwrite', 'blank_only') == 'replace_values' or previous.get('value') in (None, ''),
                    'Target is nonblank; requires authorized replace_values: ' + ref,
                )
                value = metric['values'][key]
                rounded = None if value is None else rounded_by_key[key]
                if rounded is not None:
                    digits = ''.join(str(digit) for digit in rounded.as_tuple().digits).rstrip('0')
                    require(
                        len(digits) <= 15 and (rounded == 0 or -307 <= rounded.adjusted() <= 307),
                        'Target value exceeds supported Excel numeric precision/range',
                    )
                patch[ref] = {'value': rounded}
                format_option = {'number_format': mapping['number_format']} if 'number_format' in mapping else {}
                patch[ref].update(format_option)
                writes.append({
                    'sheet': plan['target']['sheet'],
                    'cell': ref,
                    'metric': mapping['metric'],
                    'key': [{'type': kind, 'value': val} for kind, val in key],
                    'unrounded_value': value,
                    'value': rounded,
                    'unit': mapping['unit'],
                    'period': mapping['period'],
                    'decimals': mapping['decimals'],
                    'rounding': 'ROUND_HALF_UP at final write',
                    **format_option,
                })
        candidate = self.api.open_snapshot(self.snapshots[plan['target']['path']][0], plan['target']['path'])
        require(
            not any(entry['value'] is None for entry in patch.values())
            or not any(cell.get('formula') is not None for cells in candidate.cells.values() for cell in cells.values()),
            'Blank metric writes require a formula-free template; do not recalculate missing inputs as zero',
        )
        candidate.patch({'sheets': [{'name': plan['target']['sheet'], 'cells': patch}]})
        calculation = candidate.calculate()
        if calculation['status'] != 'calculated_subset' or calculation['retained_not_refreshed']:
            raise WorkflowError('Template formula/cache preflight refused output. Stop publication and report the affected formula gaps',
                                {'calculation': safe_calculation_failure(calculation)})
        number_formats = {
            (plan['target']['sheet'], ref): entry['number_format']
            for ref, entry in patch.items() if 'number_format' in entry
        }
        self.verify_preserved(
            template,
            candidate,
            {(plan['target']['sheet'], ref): entry['value'] for ref, entry in patch.items()},
            number_formats,
        )
        report = {
            'schema_version': 'table_workflow_audit_v1',
            'status': 'partial' if self.warnings else 'validated',
            'plan': plan,
            'source_fingerprints': {path: digest for path, (_, digest) in self.snapshots.items()},
            'provider': {'skill': self.api.skill_name, 'skill_sha256': self.api.skill_fingerprint()},
            'target_headers': target_schema,
            'metrics': metric_reports,
            'writes': writes,
            'warnings': self.warnings,
            'source_regions': {name: table[3] for name, (table, _) in tables.items()},
            'lookups': lookup_reports,
            'checks': checks,
            'calculation': calculation,
            'preservation': 'non-target cell values/styles/formula text checked; formula caches may recalculate',
            'verification': 'in_memory_passed',
            'business_semantics': 'explicit model/user plan; not independently inferred or certified',
        }
        report['accepted_metadata_only'] = bool(self.warnings) and all(
            warning.get('metadata_only') is True for warning in self.warnings
        ) and all(item['failed_count'] == 0 and item['unassessed_count'] == 0 for item in checks)
        if self.verified_regions:
            report['verified_regions'] = self.verified_regions
        if unions:
            report['unions'] = list(unions.values())
        require(len(encode(report).encode('utf-8')) <= MAX_REPORT_BYTES, 'Audit exceeds 16 MiB; narrow task')
        return candidate, report

    def verify_preserved(self, original, candidate, writes, number_formats=None):
        if number_formats:
            return self.api.verify_preserved(original, candidate, writes, number_formats=number_formats)
        return self.api.verify_preserved(original, candidate, writes)

    def apply(self, plan, output, audit=None, *, ai_notice=False, ai_notice_cell=None, content_policy=None):
        output_path = task_path(output, output=True)
        audit_path = task_path(audit, output=True) if audit is not None else None
        require(
            output_path.suffix.lower() == '.xlsx'
            and (audit_path is None or audit_path.suffix.lower() == '.json'),
            'Output must be XLSX and audit must be JSON',
        )
        require(audit_path is None or output_path != audit_path, 'Outputs must be distinct')
        final_deliverables = [output_path.as_posix()]
        if audit_path is not None:
            final_deliverables.append(audit_path.as_posix())
        self.publication = {
            'output_written': False,
            'audit_written': False,
            'verification': 'not_run',
            'output': str(output_path),
        }
        if audit_path is not None:
            self.publication['audit'] = str(audit_path)
        self.publication.update(
            final_deliverables=final_deliverables,
            delivery_incomplete=True,
            delivery_batch_status='not_ready',
            cleanup_complete=None,
        )
        candidate, report = self.prepare(plan)
        candidate.content_policy = dict(content_policy or {})
        candidate.mapped_content = True
        candidate.content_policy.setdefault('header_rows', report['target_headers']['data_first_row'] - 1)
        directories = {output_path.parent}
        if audit_path is not None:
            directories.add(audit_path.parent)
        for directory in directories:
            probe(directory)
        self.unchanged_inputs()
        report['output'] = output_path.as_posix()
        if audit_path is not None:
            report['audit'] = audit_path.as_posix()
        publishing_file = output_path
        try:
            written_sha256 = candidate._save_for_delivery(output_path, ai_notice=ai_notice, ai_notice_cell=ai_notice_cell)
            self.publication['output_written'] = True
            for key in ('content_summary', 'format_preservation'):
                if key in candidate.publication:
                    report[key] = candidate.publication[key]
            require(
                isinstance(written_sha256, str) and re.fullmatch(r'[0-9a-f]{64}', written_sha256) is not None,
                'Original publication SHA-256 is missing',
            )
            self.api.assert_written(candidate, output_path)
            publications = {output_path.as_posix(): dict(candidate.publication, status=report['status'])}
            notice_result = getattr(candidate, 'ai_notice_result', None)
            if notice_result is not None:
                report['ai_notice'] = notice_result
            publishing_file = None
            self.unchanged_inputs()
            self.publication['verification'] = 'workbook_and_inputs_passed'
            report['verification'] = 'written_package_and_inputs_passed'
            report['output_sha256'] = written_sha256
            if audit_path is not None:
                publishing_file = audit_path
                raw = encode(report).encode('utf-8')
                require(len(raw) <= MAX_REPORT_BYTES, 'Audit exceeds 16 MiB')
                audit_publication = publish_output_bytes(audit_path, raw)
                publications[audit_path.as_posix()] = dict(audit_publication, status=report['status'])
                audit_sha256 = audit_publication['published_sha256']
                self.publication.update(audit_written=True, verification='written_package_and_inputs_passed')
        except ContentError:
            self.publication.update(final_deliverables=[], archive_attempted=False, archive_verified=False)
            raise
        except Exception as exc:
            publication = getattr(exc, 'publication', {})
            if publishing_file == audit_path and audit_path is not None:
                self.publication['audit_written'] = publication.get('output_written', False)
            if self.publication['output_written'] is False and output_path.exists():
                self.publication['output_written'] = 'unknown'
            # A failed workbook readback or audit skips archival of the entire batch.
            writes = [self.publication['output_written'], self.publication['audit_written']]
            delivery = archive_verified_outputs({
                name: {'status': 'failed', 'output_written': written}
                for name, written in zip(final_deliverables, writes)
            })
            self.publication.update(delivery=delivery)
            self.publication.update({key: delivery[key] for key in ARCHIVE_RECEIPT_FIELDS if key in delivery})
            self.publication[ARCHIVE_DIAGNOSTIC_FIELD] = delivery[ARCHIVE_DIAGNOSTIC_FIELD]
            diagnostics = {'reason': type(exc).__name__, 'output_exists': output_path.exists()}
            if audit_path is not None:
                diagnostics['audit_exists'] = audit_path.exists()
            raise WorkflowError(
                'Delivery incomplete; retain existing outputs for inspection, do not regenerate blindly',
                diagnostics,
            ) from exc

        delivery = archive_verified_outputs(publications, self.snapshots)
        residuals = delivery.get('temporary_residuals')
        business_cleanup_complete = all(item['cleanup_complete'] for item in publications.values())
        cleanup_complete = business_cleanup_complete and delivery.get('cleanup_complete') is True
        if residuals:
            cleanup = 'archive_cleanup_incomplete'
            cleanup_complete = False
        elif not cleanup_complete:
            cleanup = 'business_cleanup_incomplete' if not business_cleanup_complete else 'archive_cleanup_incomplete'
        else:
            cleanup = 'no_workflow_intermediates'
            cleanup_complete = True if cleanup_complete is None else cleanup_complete
        archive_verified = delivery.get('archive_verified') is True
        incomplete = cleanup_complete is not True or not archive_verified
        receipt = self.receipt(report)
        if audit_path is None:
            receipt.pop('provenance', None)
        publication = {
            'output': output_path.as_posix(),
            'sha256': written_sha256,
        }
        if audit_path is not None:
            publication['audit'] = audit_path.as_posix()
            publication['audit_sha256'] = audit_sha256
        publication.update(
            output_written=True,
            audit_written=audit_path is not None,
            final_deliverables=final_deliverables,
            delivery=delivery,
            delivery_batch_status='incomplete' if incomplete else 'complete',
            delivery_incomplete=incomplete,
            workflow_intermediate_files_created=0,
            write_probes='created_read_back_removed',
            cleanup=cleanup,
            business_cleanup_complete=business_cleanup_complete,
            cleanup_complete=cleanup_complete,
            same_turn_edit_ready=bool(delivery.get('same_turn_edit_ready')),
        )
        receipt.update(publication)
        for key in ('business_content_verified', 'content_summary', 'format_preservation'):
            if key in candidate.publication:
                receipt[key] = candidate.publication[key]
        if 'ai_notice' in report:
            receipt['ai_notice'] = report['ai_notice']
        for key in ARCHIVE_RECEIPT_FIELDS:
            if key in delivery:
                receipt[key] = delivery[key]
        if delivery.get(ARCHIVE_DIAGNOSTIC_FIELD):
            receipt[ARCHIVE_DIAGNOSTIC_FIELD] = delivery[ARCHIVE_DIAGNOSTIC_FIELD]
        return receipt

    def unchanged_inputs(self):
        for path, (_, digest) in self.snapshots.items():
            require(snapshot(path)[1] == digest, 'Input changed during workflow. Stop publication and use workflow inspect to verify the inputs')

    @staticmethod
    def receipt(report):
        return {
            'schema_version': 'table_workflow_receipt_v1',
            'status': report['status'],
            'accepted_metadata_only': report['accepted_metadata_only'],
            **({'verified_region_count': len(report['verified_regions']), 'verified_regions': report['verified_regions']} if report.get('verified_regions') else {}),
            'verification': report['verification'],
            'write_count': len(report['writes']),
            'writes_preview': report['writes'][:10],
            'writes_omitted': max(0, len(report['writes']) - 10),
            'warning_count': len(report['warnings']),
            'warnings_preview': report['warnings'][:3],
            'warnings_omitted': max(0, len(report['warnings']) - 3),
            'lookup_count': len(report['lookups']),
            'check_count': len(report['checks']),
            'checks_failed': sum(item['failed_count'] for item in report['checks']),
            'checks_unassessed': sum(item['unassessed_count'] for item in report['checks']),
            'checks_preview': [
                {key: item[key] for key in ('id', 'status', 'failed_count', 'unassessed_count')}
                for item in report['checks'][:5]
            ],
            'checks_omitted': max(0, len(report['checks']) - 5),
            'calculation': report['calculation'],
            'provenance': 'full definitions, input fingerprints and group row membership in audit on apply',
        }


def _read_plan_input(plan_file):
    if plan_file is None:
        return read_request(sys.stdin.buffer)
    raw, _ = snapshot(plan_file)
    import io
    return read_request(io.BytesIO(raw))


def main(argv=None, *, formal_delivery=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('inspect', 'names', 'plan', 'apply'))
    parser.add_argument('plan_file', nargs='?', help='Optional JSON plan file; defaults to stdin')
    parser.add_argument('--output', help='Target XLSX bare filename (apply only)')
    parser.add_argument('--audit', help='Audit JSON bare filename (apply only)')
    parser.add_argument('--ai-notice', action='store_true', help='Add fixed AI notice to published XLSX')
    parser.add_argument('--ai-notice-cell', nargs=2, metavar=('SHEET', 'CELL'), help='Write AI notice into a visible empty cell')
    parser.add_argument('--verbose', action='store_true', help='Keep full apply archive and cleanup diagnostics')
    add_options(parser)
    args = parser.parse_args(argv)
    workflow = None
    try:
        if args.command == 'apply':
            require(args.output, 'apply requires --output')
            if formal_delivery:
                from xlsx_ai_notice import require_delivery_notice
                require_delivery_notice(args.output, args.ai_notice or args.ai_notice_cell)
        else:
            require(args.output is None and args.audit is None, '--output/--audit only apply to the apply command')
            require(args.plan_file is None, 'Only apply accepts an optional plan_file argument')
        workflow = Workflow()
        request = _read_plan_input(args.plan_file)
        if args.command in ('inspect', 'names'):
            result = getattr(workflow, args.command)(request)
        elif args.command == 'plan':
            _, report = workflow.prepare(request)
            result = workflow.receipt(report)
        else:
            result = workflow.apply(
                request,
                args.output,
                args.audit,
                ai_notice=args.ai_notice,
                ai_notice_cell=args.ai_notice_cell, content_policy=options(args),
            )
        if args.command == 'apply' and not args.verbose:
            keep = {
                'business_content_verified', 'content_summary', 'format_preservation',
                'schema_version', 'status', 'verification', 'output', 'sha256', 'audit', 'audit_sha256',
                'output_written', 'audit_written', 'ai_notice', 'final_deliverables', 'delivery',
                'delivery_batch_status', 'delivery_incomplete', 'cleanup', 'cleanup_complete', 'business_cleanup_complete',
                'same_turn_edit_ready', 'write_count', *ARCHIVE_RECEIPT_FIELDS, 'warning_count',
                ARCHIVE_DIAGNOSTIC_FIELD, 'warnings_preview', 'warnings_omitted',
                'checks_failed', 'checks_unassessed', 'lookup_count', 'check_count', 'accepted_metadata_only', 'verified_region_count', 'verified_regions',
            }
            result = {key: value for key, value in result.items() if key in keep}
        if args.command in ('inspect', 'names'):
            write_read_result(result)
        else:
            bounded = bounded_result(result)
            print(
                json.dumps(bounded, ensure_ascii=False, allow_nan=False, default=str, separators=(',', ':'))
                if args.command == 'apply' else encode(bounded),
                flush=True,
            )
        accepted = result.get('accepted_metadata_only') is True and (
            args.command == 'plan' or (args.command == 'apply' and result.get('archive_status') == 'success'
                    and result.get('business_content_verified') is True and result.get('archive_verified') is True
                    and result.get('cleanup_complete') is True))
        if (result.get('status') == 'partial' and not accepted) or result.get('cleanup_complete') is False:
            return 3
        if formal_delivery and args.command == 'apply' and not result.get('archive_verified'):
            return 4
        return 0
    except Exception as exc:
        diagnostics = dict(getattr(exc, 'diagnostics', {}))
        if hasattr(exc, 'calculation'):
            diagnostics['calculation'] = exc.calculation
        result = {
            'status': 'failed',
            'error_type': getattr(exc, 'remote_code', None) or type(exc).__name__,
            'message': 'I/O failed. Check task-file access and stop publication' if isinstance(exc, OSError) else str(exc),
            'diagnostics': diagnostics,
            'output_written': False,
            'audit_written': False,
        }
        result.update(getattr(exc, 'receipt', {}))
        if workflow is not None:
            result.update(
                workflow.publication,
                warning_count=len(workflow.warnings),
                warnings_preview=[],
                warnings_omitted=len(workflow.warnings),
            )
        if args.command in ('inspect', 'names'):
            write_read_result(result)
        else:
            print(encode(bounded_result(result)), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
