"""ET overview fallback composed over the shared, unchanged paginated runtime."""
from copy import deepcopy
from et_content import cell_bounds
from wps_access import ParseError
from wps_read_view import encoded, project as shared_project


def _attach_summary_bounds(view, summary_meta, view_options):
    if not summary_meta or not isinstance(view.get('sheets'), list):
        return view
    max_chars = view_options.get('max_chars', 12000)
    max_bytes = view_options.get('max_bytes')
    enriched = deepcopy(view)
    for sheet_info in enriched['sheets']:
        extra = summary_meta.get(sheet_info.get('name'))
        if extra:
            sheet_info.update(extra)
    text = encoded(enriched) + '\n'
    if len(text) <= max_chars and (max_bytes is None or len(text.encode('utf-8')) <= max_bytes):
        return enriched
    return view


def project(result, data, options, **view_options):
    """Keep full diagnostics normally; explicitly summarize only oversized overviews."""
    if result.get('output_projection', {}).get('kind') == 'stored_table_content':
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
            nb_range = cell_bounds(item['cells'])
            if nb_range is not None:
                extra['non_blank_range'] = nb_range
            summary_meta[item['name']] = extra
        result['sheets'] = [{**item, 'cells': range(len(item['cells']) + item.get('stored_blank_cells', {}).get('count', 0))}
                            for item in result.get('sheets', [])]
    try:
        return _attach_summary_bounds(shared_project(result, data, options, **view_options), summary_meta, view_options)
    except ParseError as exc:
        if (not view_options.get('summary') or exc.status != 'output_view_error'
                or not str(exc).startswith('Summary/diagnostics exceed output budget')):
            raise
    source = dict(result)
    overview = {'details_omitted': True, 'scope': 'overview_only_not_full_diagnostics',
                'source_issues_truncated': source.get('issues_truncated'),
                'retrieve_details': 'full read or a larger output budget', 'fields': {}}
    for field in ('issues', 'diagnostics'):
        entries = source.pop(field, [])
        counts = {}
        for entry in entries:
            code = entry.get('code', 'reader_diagnostic') if isinstance(entry, dict) else 'unstructured_diagnostic'
            code = str(code)
            counts[code] = counts.get(code, 0) + 1
        sample = list(counts.items())[:20]
        overview['fields'][field] = {
            'source_entries': len(entries), 'distinct_codes': len(counts),
            'code_samples': [{'code': code[:120], 'code_truncated': len(code) > 120, 'entries': count} for code, count in sample],
            'codes_omitted': max(0, len(counts) - len(sample)),
            'count_basis': 'diagnostic entries, not affected cells or aggregated occurrences'}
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
    return _attach_summary_bounds(view, summary_meta, view_options)
