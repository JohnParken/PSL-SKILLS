"""ET overview fallback composed over the shared, unchanged paginated runtime."""
from copy import deepcopy
import re
from et_content import cell_bounds
from wps_access import ParseError
from wps_read_view import encoded, project as shared_project


def _attach_summary_bounds(view, summary_meta, view_options, result):
    extra_fields = {key: result[key] for key in ('value_integrity', 'recovery_summary') if key in result}
    if not view_options.get('summary') or not (summary_meta or extra_fields) or not isinstance(view.get('sheets'), list):
        return view
    max_chars = view_options.get('max_chars', 12000)
    max_bytes = view_options.get('max_bytes')
    enriched = deepcopy(view)
    if extra_fields:
        enriched.update(extra_fields)
        enriched['metadata_omitted'] = [key for key in enriched['metadata_omitted'] if key not in extra_fields]
    for sheet_info in enriched['sheets']:
        extra = summary_meta.get(sheet_info.get('name'))
        if extra:
            sheet_info.update(extra)
    text = encoded(enriched) + '\n'
    if len(text) <= max_chars and (max_bytes is None or len(text.encode('utf-8')) <= max_bytes):
        return enriched
    return view


def project(result, data, options, **view_options):
    """Compact nonblocking summary diagnostics without affecting complete reads."""
    if (not view_options.get('summary')
            and result.get('output_projection', {}).get('kind') == 'stored_table_content'):
        # Add within the shared budget checks, never after serialization limits.
        result = dict(result)
        result['issues'] = [*result.get('issues', []), {
            'code': 'content_profile_projection',
            'source_schema_version': result.get('source_schema_version'),
            'omitted': 'layout_parser_structure_binary_and_full_diagnostics; charts_require_content_page_or_all_content',
            'saved_values_unchanged': True, 'retrieve_full': '--profile full'}]
    summary_meta = {}
    if view_options.get('summary') and result.get('schema_version') == 'et_content_v1':
        # Shared summary reads only len(cells); a range carries the exact count
        # without allocating or inventing individual compressed blank cells.
        result = dict(result)
        for item in result.get('sheets', []):
            extra = {'non_blank_cells': len(item['cells'])}
            if item.get('text_boxes'):
                extra['text_boxes'] = len(item['text_boxes'])
            nb_range = cell_bounds(item['cells'])
            if nb_range is not None:
                extra['non_blank_range'] = nb_range
            summary_meta[item['name']] = extra
        result['sheets'] = [{**item, 'cells': range(len(item['cells']) + item.get('stored_blank_cells', {}).get('count', 0))}
                            for item in result.get('sheets', [])]
    summary = view_options.get('summary')
    nonblocking = (result.get('omissions_affect_cell_values') is False
                   and result.get('cell_value_coverage') in ('complete_within_declared_sheets', 'text_table_subset')
                   and any(result.get(key) for key in ('issues', 'diagnostics', 'reading_assessment')))
    if not (summary and nonblocking):
        try:
            return _attach_summary_bounds(shared_project(result, data, options, **view_options), summary_meta, view_options, result)
        except ParseError as exc:
            if (not summary or exc.status != 'output_view_error'
                    or not str(exc).startswith('Summary/diagnostics exceed output budget')):
                raise
    return _summarized(result, data, options, summary_meta, view_options, compact=nonblocking)


def _summarized(result, data, options, summary_meta, view_options, *, compact):
    """Fold diagnostic text only; worksheet names and content never normalize."""
    source = dict(result)
    overview = {'details_omitted': True, 'scope': 'overview_only_not_full_diagnostics',
                'source_issues_truncated': source.get('issues_truncated'),
                'retrieve_details': '--profile full (without --summary)', 'fields': {}}
    values = result.get('value_read_summary')
    if (compact and result.get('cell_value_coverage') == 'complete_within_declared_sheets'
            and isinstance(values, dict) and values.get('metadata_only_partial') is True
            and values.get('error_formula_caches') == values.get('missing_formula_caches') == 0):
        overview['value_read_summary'] = values
        overview['next_action'] = '仅元数据有缺口。按全部工作表保存值统计或填报可继续用原件，概况只用于定位，需要列名时去掉 --summary 读取首屏。依赖可见性、图表或重算时另核对。'
    for field in ('issues', 'diagnostics'):
        entries = source.pop(field, [])
        counts = {}
        for entry in entries:
            code = entry.get('code', 'reader_diagnostic') if isinstance(entry, dict) else 'unstructured_diagnostic'
            code = re.sub(r'\s+', ' ', str(code)).strip() or 'reader_diagnostic'
            counts[code] = counts.get(code, 0) + 1
        sample = list(counts.items())[:20]
        overview['fields'][field] = {
            'source_entries': len(entries), 'distinct_codes': len(counts),
            'code_samples': [{'code': code[:120], 'code_truncated': len(code) > 120, 'entries': count} for code, count in sample],
            'codes_omitted': max(0, len(counts) - len(sample)),
            'count_basis': 'diagnostic entries, not affected cells or aggregated occurrences'}
    if compact:
        del overview['scope']
        overview['fields'] = {field: projection for field, projection in overview['fields'].items()
                              if projection['source_entries']}
        for projection in overview['fields'].values():
            del projection['count_basis']
            for sample in projection['code_samples']:
                if not sample['code_truncated']:
                    del sample['code_truncated']
    assessment = source.get('reading_assessment')
    if isinstance(assessment, dict):
        keep = ('schema_version', 'outcome', 'completeness', 'scope', 'full_format_verified', 'cell_values')
        source['reading_assessment'] = {key: assessment[key] for key in keep if key in assessment}
        overview['assessment_fields_omitted'] = [key for key in assessment if key not in keep]
        overview['source_assessment_events_truncated'] = assessment.get('events_truncated')
    # Keep this explicit omission notice inside the shared size checks. The
    # final envelope is shorter when the redundant issue wrapper is removed.
    source['issues'] = [{'code': 'summary_diagnostics_projected', 'diagnostic_summary': overview}]
    view = shared_project(source, data, options, **view_options)
    view['diagnostic_summary'] = view.pop('issues')[0]['diagnostic_summary']
    return _attach_summary_bounds(view, summary_meta, view_options, result)
