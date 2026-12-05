"""Read, create, edit and validate DOCX with python-docx."""

import base64
import binascii
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from zipfile import BadZipFile

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from tl_contract import MAX_SPEC, ContractError, ContractParser, UsageError, draft_arguments, failure, read_continuation

API_VERSION = 1
MIN_BUDGET = 512
DEFAULT_OUTPUT_BUDGET = 32_768
CAPABILITIES = ['read-docx', 'read-dotx', 'source-bound-pages', 'create-docx', 'edit-docx', 'validate', 'archive',
                'threaded-comments', 'official-signature', 'nested-section-page', 'classic-comment-add',
                'modern-thread-status', 'named-list-start', 'versioned-output', 'resume-cleanup', 'pagination-audit',
                'raw-ooxml', 'revision-views', 'report-export', 'table-header-mapping', 'template-replacement',
                'native-role-styles', 'parse-cache', 'tracked-text-replacement', 'part-bundle-roundtrip', 'layout-audit', 'lossless-record-fragments', 'content-first-read',
                'default-content-read', 'full-record-read', 'visible-content-v2', 'stored-chart-annotations',
                'creation-content-verification', 'format-run-preservation-guard', 'cache-output-handoff', 'addressed-cell-run-edit',
                'addressed-header-footer-run-edit', 'structured-errors', 'complete-read-continuation', 'external-format-check',
                'guarded-merged-cell-origin-edit', 'bounded-resource-screening', 'edit-paragraph-postcondition', 'create-draft']


def encode(payload):
    """Encode one complete JSON response using the byte-budget representation."""
    return (json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode('utf-8')


def strict_object(pairs):
    """Reject duplicate specification and cursor keys."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('JSON objects cannot have duplicate keys')
    return result


def invalid_constant(value):
    """Reject non-JSON NaN and infinity tokens."""
    raise ValueError('Unsupported JSON number ' + value)


def decode(payload):
    """Decode strict UTF-8 JSON input."""
    return json.loads(payload.decode('utf-8'), object_pairs_hook=strict_object, parse_constant=invalid_constant)


def cursor_start(cursor, binding):
    """Reject cursors from a different source or selected view."""
    if cursor is None:
        return 0
    try:
        if len(cursor) > 512:
            raise ValueError('Cursor is too long')
        value = decode(base64.b64decode(cursor, altchars=b'-_', validate=True))
        if (isinstance(value, list) and len(value) == 2 and value[0] == binding
                and type(value[1]) is int and value[1] >= 0):
            return value[1]
    except (ValueError, binascii.Error) as exc:
        raise ContractError('invalid_cursor', 'Invalid read cursor.', {'action': 'restart_read'}) from exc
    raise ContractError('cursor_mismatch', 'Read cursor belongs to another document or view.',
                        {'action': 'restore_original_read_options'})


def budget_error(budget, summary_stdout, *, fragmenting=False):
    """Describe the recovery options available for an undersized read page."""
    if summary_stdout and budget == DEFAULT_OUTPUT_BUDGET:
        message = 'Summary metadata or the next record exceeds the 32 KiB stdout budget. Export with -o'
        if not fragmenting:
            message += ' or restart with --fragment-records for oversized records'
        return ContractError('output_budget_exceeded', message + '.',
                             {'action': 'export_summary' if fragmenting else 'export_summary_or_fragment',
                              'restart_required': True}, retryable=True)
    if fragmenting:
        return ContractError('output_budget_exceeded', 'Byte budget cannot hold fragment metadata.',
                             {'action': 'increase_budget', 'restart_required': True}, retryable=True)
    suggestion = 'increase --max-output-bytes or restart with --fragment-records.' if summary_stdout else (
        'increase --max-output-bytes or use --summary / --section.')
    return ContractError('output_budget_exceeded',
                         'Byte budget cannot hold metadata and the next complete record; ' + suggestion,
                         {'action': 'increase_budget_or_fragment', 'restart_required_for_fragments': True},
                         retryable=True)


def page(meta, records, budget, cursor, binding, continuation=None, *, summary_stdout=False):
    """Produce the largest contiguous page that fits the UTF-8 byte budget."""
    start = cursor_start(cursor, binding)
    if start and start >= len(records):
        raise ContractError('cursor_out_of_range', 'Read cursor is outside the selected records.',
                            {'action': 'restart_read'})

    def frame(end, include_records=True):
        more = end < len(records)
        token = base64.urlsafe_b64encode(encode([binding, end])).decode('ascii') if more else None
        return {**meta, 'start': start, 'end': end, 'total': len(records), 'has_more': more,
                'next_arguments': [*(continuation or ()), '--cursor', token] if more else None,
                'records': records[start:end] if include_records else []}

    if budget is None:
        return frame(len(records))
    if not records:
        complete = frame(0)
        if len(encode(complete)) <= budget:
            return complete
    # The caller validates the complete report before pagination. Size only the
    # candidate prefix here, rather than serializing the complete remaining list
    # and repeatedly serializing large binary-search candidates. encode adds a
    # newline, which is not part of a record inside the enclosing JSON array.
    record_bytes = 0
    best_end = None
    for end in range(start + 1, len(records) + 1):
        record_bytes += len(encode(records[end - 1])) - 1 + (end > start + 1)
        if record_bytes > budget:
            break  # Even an empty metadata frame cannot fit this prefix.
        if len(encode(frame(end, include_records=False))) + record_bytes <= budget:
            best_end = end
        # Do not stop at the first non-fitting frame: the terminal frame removes
        # the continuation arguments and can be smaller despite one more record.
    if best_end is None:
        raise budget_error(budget, summary_stdout)
    return frame(best_end)


def read_result(package, args, raw_report=None, cache_meta=None):
    """Assemble one full or budgeted report with explicit coverage."""
    from tl_read import report  # pylint: disable=import-outside-toplevel
    from tl_read_selection import body_paragraph_numbers, body_paragraphs, select_body, selected_issues, scoped_coverage  # pylint: disable=import-outside-toplevel

    if args.format == 'structure':
        from tl_read_structure import structure  # pylint: disable=import-outside-toplevel
        records, issues, coverage = structure(package, revisions=args.revisions or 'accepted',
                                              include_related=bool(args.include_related), parts=args.xml_part)
    else:
        records, issues, coverage = raw_report if raw_report is not None else report(
            package, revisions=args.revisions, include_related=args.include_related is not False)
    from tl_resource_limits import validate_report, validate_value  # pylint: disable=import-outside-toplevel
    # Injected/cached reports and structure extraction receive the same limits.
    if raw_report is not None or args.format == 'structure':
        validate_report((records, issues, coverage))
    enhanced = args.report or args.compact_json or args.table_header or getattr(args, 'content', False)
    if enhanced:
        from tl_read_tables import enrich_tables, table_header_arg  # pylint: disable=import-outside-toplevel
        from copy import deepcopy  # pylint: disable=import-outside-toplevel
        records = deepcopy(records)
        overrides = dict(map(table_header_arg, args.table_header))
        if len(overrides) != len(args.table_header):
            raise ValueError('A table header may be overridden only once')
        issues = issues + enrich_tables(package, records, overrides)
        records = enhanced_records(package, records, compact=args.compact_json and args.tables != 'rows', points=args.report or getattr(args, 'content', False))
    document_coverage = coverage
    document_issues = issues
    document_counts = dict(Counter(record['type'] for record in records))
    body_numbers = body_paragraph_numbers(records, package.main) if getattr(args, 'content', False) else {}
    body_paragraph_count = len(body_numbers)
    selection = args.paragraph_range or args.section or ('headings' if args.headings else 'summary' if args.summary else 'full')
    if args.headings or args.summary:
        records = [item for _, item in body_paragraphs(records, package.main) if item.get('heading_level') is not None]
    elif args.paragraph_range or args.section:
        records = select_body(records, package.main, args)
    if args.headings or args.paragraph_range or args.section:
        issues = selected_issues(issues, records, package.main)
        coverage = scoped_coverage(coverage, records, issues, selection)
    if getattr(args, 'content', False):
        from tl_read_content import add_run_details, content_records  # pylint: disable=import-outside-toplevel
        for item in records:
            number = body_numbers.get((item.get('part'), item.get('path'))) if item['type'] == 'paragraph' else None
            if number is not None:
                item['paragraph_number'] = number
        if args.details:
            add_run_details(package, records)
        records = content_records(records, details=args.details)
    counts = dict(Counter(record['type'] for record in records))
    meta = {'status': 'partial' if issues else 'ok', 'api_version': API_VERSION, 'sha256': package.sha256,
            'coverage': {**coverage, 'counts': document_counts if args.summary else counts}, 'issues': issues, 'view': selection}
    if args.headings or args.paragraph_range or args.section:
        meta.update(document_coverage=document_coverage, document_issues=document_issues)
    if args.summary:
        meta['summary'] = {'heading_count': len(records), 'content_records_included': False}
    binding_fields = [API_VERSION, 'read-view-v7', package.sha256, args.headings, args.summary, args.paragraph_range,
                      args.section.strip() if args.section else None]
    if enhanced or args.revisions or args.include_related is not None or args.format == 'structure' or args.section_occurrence:
        options = {'format': args.format, 'revisions': args.revisions, 'include_related': args.include_related,
                   'parts': args.xml_part, 'report': args.report, 'compact': args.compact_json, 'tables': args.tables,
                   'table_header': args.table_header, 'section_occurrence': args.section_occurrence}
        meta.update(options=options)
        binding_fields.append(options)
    if getattr(args, 'content', False):
        meta.update(view='content', selection=selection, details=args.details, projection='content-v2')
        if args.format == 'json':
            meta['coverage']['body_paragraph_count'] = body_paragraph_count
        meta['coverage']['projection'] = {'mode': 'content', 'structural_definitions_omitted': True,
                                          'duplicate_representations_removed': True, 'layout_reproduced': False}
        if not args.details:
            from tl_read_content import content_coverage, diagnostic_summary  # pylint: disable=import-outside-toplevel
            meta.pop('sha256', None)  # Still bound privately into every cursor.
            selected_options = {key: value for key, value in meta.pop('options', {}).items()
                                if key in ('revisions', 'include_related', 'table_header', 'section_occurrence')
                                and value is not None and value != []}
            if selected_options:
                meta['options'] = selected_options
            meta['coverage'] = content_coverage(meta['coverage'])
            if 'document_coverage' in meta:
                meta['document_coverage'] = content_coverage(meta['document_coverage'])
            meta['issues'] = diagnostic_summary(meta['issues'])
            if 'document_issues' in meta:
                meta['document_issues'] = diagnostic_summary(meta['document_issues'])
            meta['diagnostics'] = {'mode': 'counts_by_code', 'full_details_option': '--content --details'}
        binding_fields.extend(['content-v2', args.details])
        if args.details:
            binding_fields.append('run-details-v1')
    if args.format == 'structure':
        meta['view'] = 'structure'
    elif enhanced and not getattr(args, 'content', False):
        meta['view'] = 'compact' if args.compact_json and args.tables != 'rows' else 'report'
    if args.compact_json and args.tables != 'rows':
        meta['table_rows_omitted'] = sum(item['row_count'] for item in records if item['type'] == 'table') - counts.get('table_row', 0)
    if cache_meta is not None:
        meta['cache'] = cache_meta
    validate_report((records, issues, coverage))
    validate_value(meta)
    default_stdout_content = (
        getattr(args, 'content', False)
        and args.format == 'json'
        and not getattr(args, 'output', None)
        and not getattr(args, 'all_content', False)
    )
    summary_stdout = args.summary and not getattr(args, 'output', None)
    bounded_cli = getattr(args, '_bounded_stdio', False) and not getattr(args, 'all_content', False) and args.format in ('json', 'structure')
    if args.max_output_bytes is not None:
        budget = args.max_output_bytes
    elif bounded_cli or args.cursor is not None or default_stdout_content or summary_stdout:
        budget = DEFAULT_OUTPUT_BUDGET
    else:
        budget = None
    if summary_stdout:
        budget = min(budget, DEFAULT_OUTPUT_BUDGET)
    continuation = read_continuation(args, budget, cache_meta)
    explicit_fragments = getattr(args, 'fragment_records', False)
    if explicit_fragments or bounded_cli:
        from tl_read_fragments import fragment_records  # pylint: disable=import-outside-toplevel
        fragment_view = dict(meta, fragment_mode='json-record-v1', source_record_total=len(records))
        # Account for the extra request in every page; exclude changing cache
        # status, while keeping the fixed-size token so rebuilt caches stay bound.
        # Reserve the same token width without caching as with it. Cursors can
        # switch between stateless and cached reads without shifting fragments.
        fragment_flags = [flag for flag in continuation if not flag.startswith('--cache-token=')]
        fragment_flags.extend(['--cache-token=' + 'x' * 232, '--cursor', 'x' * 256])
        fragment_meta = {**fragment_view, 'next_arguments': fragment_flags}
        try:
            fragments, count = fragment_records(records, fragment_meta, budget)
        except ValueError as exc:
            if explicit_fragments:
                raise budget_error(budget, summary_stdout, fragmenting=True) from exc
        else:
            if count or explicit_fragments:
                records, meta = fragments, fragment_view
                binding_fields.extend(['json-record-v1', budget, 'continuation-v2', args.source])
                validate_report((records, issues, coverage))
    binding = sha256(encode(binding_fields)).hexdigest()
    return page(meta, records, budget, args.cursor, binding, continuation, summary_stdout=summary_stdout)


def cached_read(root, package, args, delivery=None):
    """Cache only when explicitly requested, preserving default read-only behavior."""
    from tl_read_cache import cached_report, release  # pylint: disable=import-outside-toplevel
    from tl_read import ensure_revision_summary  # pylint: disable=import-outside-toplevel
    if delivery is not None:
        delivery.prepare(root)
    raw, cache = cached_report(root, package, revisions=args.revisions,
                               include_related=args.include_related is not False, token=args.cache_token)
    if delivery is not None:
        delivery.track(cache)
    try:
        raw = ensure_revision_summary(package, raw, revisions=args.revisions,
                                      include_related=args.include_related is not False)
        result = read_result(package, args, raw_report=raw, cache_meta=cache)
    except Exception:
        if cache['status'] != 'reused':
            release(root, cache['token'])
        raise
    if not result['has_more']:
        result['cache'] = release(root, cache['token'])
    return result


def enhanced_records(package, records, *, compact, points):
    """Project previews or split chart points without dropping full report rows."""
    from tl_report_objects import drawing_anchor, locate_series  # pylint: disable=import-outside-toplevel
    result = []
    for item in records:
        if compact and ((item['type'] == 'table_row' and item['row_index'] > 2)
                        or (item['type'] == 'paragraph' and 'table_index' in item)):
            continue
        if points and item['type'] == 'chart_series':
            values = item.pop('points', [])
            locate_series(item, values)
            item['point_count'] = len(values)
            result.append(item)
            for value in values:
                result.append({**value, 'type': 'chart_point', 'part': item['part'],
                               'path': f'{item["path"]}/point[{value["index"]}]', 'chart_index': item['chart_index'],
                               'series_index': item['series_index']})
        else:
            if points and item['type'] in ('textbox', 'image', 'chart'):
                anchor = drawing_anchor(package, item)
                if anchor is not None:
                    item['anchor'] = anchor
            if points and item['type'] == 'chart' and isinstance(item.get('workbook_source'), dict):
                source = item['workbook_source']
                if source.get('external'):
                    item['workbook_source'] = {key: value for key, value in source.items() if key != 'target'}
            result.append(item)
    return result


def plain_report(result):
    """Project selected records to readable UTF-8 text."""
    lines = []
    for item in result['records']:
        if item['type'] == 'table_row':
            lines.append('\t'.join(cell.get('text', '').replace('\n', ' ') for cell in item['cells']))
        elif item['type'] == 'textbox' and item.get('text'):
            lines.append(item['text'])
        elif item['type'] == 'paragraph' and item.get('text') and 'table_index' not in item:
            lines.append(item['text'])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def layout_report(body, part):
    """Report page geometry errors and local risks visible in saved OOXML."""
    from docx.oxml.ns import qn  # pylint: disable=import-outside-toplevel

    issues = []
    warnings = []
    breaks = [node for node in body.iter(qn('w:br')) if node.get(qn('w:type')) == 'page']
    sections = list(body.iter(qn('w:sectPr')))

    def enabled(node):
        return node is not None and node.get(qn('w:val'), '1') not in ('0', 'false', 'off')

    paragraph_breaks = [node for node in body.iter(qn('w:pageBreakBefore')) if enabled(node)]
    for position, para in enumerate(body.findall(qn('w:p')), 1):
        props = para.find(qn('w:pPr'))
        if props is not None and enabled(props.find(qn('w:pageBreakBefore'))) and any(
            child.get(qn('w:type')) == 'page' for child in para.iter(qn('w:br'))
        ):
            warnings.append({'code': 'paragraph_has_two_page_break_mechanisms', 'paragraph': position})
    for position, table in enumerate(body.findall(qn('w:tbl')), 1):
        rows = table.findall(qn('w:tr'))
        headers = [enabled(row.find(f'./{qn("w:trPr")}/{qn("w:tblHeader")}')) for row in rows]
        if len(rows) > 1 and all(headers):
            warnings.append({'code': 'all_rows_marked_repeat_header', 'table': position})
        elif any(headers) and headers != sorted(headers, reverse=True):
            warnings.append({'code': 'noncontiguous_repeat_headers', 'table': position})
    return issues, {'sections': len(sections), 'explicit_page_breaks': len(breaks),
                    'page_break_before': len(paragraph_breaks), 'warnings': warnings}


def validate(package):
    """Check XML, relationships and static layout without opening the editor."""
    from docx.oxml.ns import qn  # pylint: disable=import-outside-toplevel
    from tl_package import OFFICE_REL, TYPES, rels_member  # pylint: disable=import-outside-toplevel
    from tl_pagination import audit_pagination  # pylint: disable=import-outside-toplevel
    from tl_layout_audit import audit_layout  # pylint: disable=import-outside-toplevel

    for name, kind in package.types.items():
        if name.lower().endswith(('.xml', '.rels')) or kind.endswith(('+xml', '/xml')):
            package.xml(name)
    body = package.xml(package.main).find(qn('w:body'))
    issues, layout = layout_report(body, package.main)
    audit = audit_layout(package)
    layout['audit'] = audit
    issues.extend(item for item in audit['issues'] if item['level'] == 'error')
    styles = next((rel['target'] for rel in package.relations(package.main).values()
                   if rel['type'] == OFFICE_REL + 'styles' and not rel['external'] and rel['target'] in package.names), None)
    layout['pagination_warnings'] = audit_pagination(body, package.xml(styles) if styles else None, package.main)
    for source in sorted({''} | package.names - {TYPES}):
        if rels_member(source) in package.names:
            for rid, item in package.relations(source).items():
                if not item['external'] and item['target'] not in package.names:
                    issues.append({'code': 'missing_relationship_target', 'part': source, 'id': rid})
    return {'status': 'invalid' if issues else 'verified', 'issues': issues, 'verification': 'static_ooxml',
            'layout': layout}


def _compact_validation_result(validation):
    """Group and cap audit/validation/pagination issues in place for stdout responses."""
    from tl_layout_audit import compact_audit_issues  # pylint: disable=import-outside-toplevel

    layout = validation.get('layout')
    if isinstance(layout, dict):
        audit = layout.get('audit')
        if isinstance(audit, dict) and audit.get('issues'):
            sampled, summary, omitted = compact_audit_issues(audit['issues'])
            audit['issues_summary'] = summary
            if omitted > 0:
                audit['issues'] = sampled
                audit['omitted_count'] = omitted
        if layout.get('pagination_warnings'):
            sampled, summary, omitted = compact_audit_issues(layout['pagination_warnings'], limit=5)
            layout['pagination_warnings_summary'] = summary
            if omitted > 0:
                layout['pagination_warnings'] = sampled
                layout['omitted_pagination_warnings'] = omitted
    if validation.get('issues'):
        sampled, summary, omitted = compact_audit_issues(validation['issues'])
        validation['issues_summary'] = summary
        if omitted > 0:
            validation['issues'] = sampled
            validation['omitted_count'] = omitted


def compact_write_receipt(receipt):
    """Return a concise write receipt on clean completion."""
    from archive_delivery import archive_receipt  # pylint: disable=import-outside-toplevel
    out = {'status': receipt.get('status'), 'output': receipt.get('output')}
    if (receipt.get('result') or {}).get('ai_notice_verified') is True:
        out['ai_notice_verified'] = True
    if 'cleanup_complete' in receipt:
        out['cleanup_complete'] = receipt['cleanup_complete']
    out.update(archive_receipt(receipt, receipt.get('final_deliverables', []),
                               attempted=receipt.get('archive_attempted'), sha256=receipt.get('sha256')))
    for field in ('reason_code', 'fallback_reason'):
        if receipt.get(field):
            out[field] = receipt[field]
    files = receipt.get('files')
    if isinstance(files, list):
        failures = [
            {'output': item.get('output') or receipt.get('output'),
             'reason_code': item.get('reason_code') or item.get('error_code')}
            for item in files
            if isinstance(item, dict)
            and not (item.get('archive_status') in ('copied', 'already_archived')
                     and item.get('archive_verified') is True)
        ]
        if failures:
            out['archive_failures'] = failures
    warnings = list(receipt.get('warnings') or [])
    if warnings:
        layout_warn = [w for w in warnings if isinstance(w, str) and w.startswith('layout-warning:')]
        if len(layout_warn) > 5:
            other_warn = [w for w in warnings if not (isinstance(w, str) and w.startswith('layout-warning:'))]
            extra = len(layout_warn) - 5
            warnings = other_warn + layout_warn[:5] + [
                f'layout-warning: {extra} further entries; use validate --verbose for full diagnostics'
            ]
        out['warnings'] = warnings
    audit_summary = ((receipt.get('result') or {}).get('layout') or {}).get('audit', {}).get('issues_summary')
    if audit_summary:
        out['issues_summary'] = audit_summary
    return out


def finish(root, data, summary, *, name, protected, status, exact_name, task_id=None, archive_requested=True, edit_source=None, base=None):
    """Publish a verified file and archive it with a separate result state."""
    from archive_delivery import archive_receipt, finalize_delivery, refresh_edit_readiness  # pylint: disable=import-outside-toplevel
    from tl_recovery import prepare_same_turn_delivery, publish, task_lock  # pylint: disable=import-outside-toplevel

    warnings = summary.get('layout', {}).get('pagination_warnings', [])
    layout_warnings = [f"layout-warning: {item['code']} {item['location']} {item['message']}" for item in warnings[:100]]
    if len(warnings) > 100:
        layout_warnings.append(f'layout-warning: {len(warnings) - 100} further entries; use validate for full diagnostics')
        summary['layout']['pagination_warnings'] = warnings[:100]
        summary['layout']['omitted_pagination_warnings'] = len(warnings) - 100

    archive_attempted = False
    digest = sha256(data).hexdigest()

    def archive(candidate):
        nonlocal archive_attempted
        if archive_requested:
            archive_attempted = True
            result = finalize_delivery(candidate, protected, status=status, result=summary, expected_sha256=digest)
        else:
            result = {'status': status, 'output': candidate, 'archive_status': 'not_required',
                      'warnings': [], 'result': summary}
        result['warnings'].extend(layout_warnings)
        return result

    with task_lock(root, wait=True):
        for _ in range(4):
            candidate, protected, replace_identity = prepare_same_turn_delivery(name, protected, exact_name, edit_source, base)
            receipt, result = publish(root, candidate, data, status=status, finalize=archive, task_id=task_id, edit_base=base if replace_identity else None)
            if exact_name or not receipt.get('output_collision') or not receipt['cleanup_complete']:
                break
    cleanup = {key: receipt[key] for key in ('cleanup_complete', 'manifest_removed')}
    cleanup['deliverables_unchanged'] = receipt['deliverable_unchanged']
    task_state = {'publication': receipt, 'cleanup': cleanup, 'task_manifest': receipt['task_manifest']}
    final_deliverables = ([candidate] if archive_requested and receipt.get('published')
                          and receipt.get('deliverable_unchanged') else [])
    if not receipt['published']:
        archive = archive_receipt({'archive_status': 'not_required'}, final_deliverables, attempted=archive_attempted)
        return {'status': 'error', **task_state, **archive,
                'task_status': 'failed_cleaned' if receipt['cleanup_complete'] else 'cleanup_incomplete'}, 1
    if not receipt['deliverable_unchanged']:
        archive_failure = {}
        if result is not None and result['archive_status'] == 'failed':
            archive_failure = {key: value for key, value in result.items() if key in (
                'archive_contract', 'archive_status', 'archive_message', 'archive_user_notice', 'reason_code',
                'diagnostic_code', 'diagnostic_output', 'fallback_reason', 'files', 'requested_count',
                'completed_count', 'failed_count', 'temporary_residuals')}
        state = {'archive_status': 'unknown', **archive_failure}
        archive = archive_receipt(state, final_deliverables, attempted=archive_attempted, sha256=digest)
        return {'status': 'error', **task_state, **state, **archive, 'task_status': 'recovery_pending'}, 1
    if result is None:
        result = {'status': status, 'output': candidate, 'archive_status': 'unknown', 'warnings': layout_warnings, 'result': summary}
    if result.get('temporary_residuals'):
        cleanup['cleanup_complete'] = False
        cleanup['archive_cleanup_unresolved'] = True
    if cleanup['cleanup_complete']:
        refresh_edit_readiness(result)
    result.update(task_state, **archive_receipt(result, final_deliverables, attempted=archive_attempted, sha256=digest),
                  task_status='completed' if cleanup['cleanup_complete'] else 'cleanup_incomplete')
    return result, 0 if cleanup['cleanup_complete'] else 3


def export_report(root, args, result):
    """Publish a selected JSON or plain-text report without replacing files."""
    from tl_io import output_name  # pylint: disable=import-outside-toplevel
    mode = args.format if args.action == 'read' else 'json'
    name = output_name(args.output, {'text': '.txt', 'xml': '.xml'}.get(mode, '.json'))
    if mode == 'xml':
        payload = result['data']
    else:
        payload = plain_report(result) if mode == 'text' else encode(
            {key: value for key, value in result.items() if key != 'status'} if args.action == 'unpack' else result)
    from tl_package import MAX_INPUT  # pylint: disable=import-outside-toplevel
    if len(payload) > MAX_INPUT:
        raise ValueError('Report export exceeds the 64 MiB limit; use a narrower view or paging')
    details = {'read_status': result['status'], 'bytes': len(payload), 'issues': result.get('issues', [])}
    for field in ('start', 'end', 'total', 'has_more', 'next_arguments', 'view', 'part'):
        if field in result:
            details[field] = result[field]
    return finish(root, payload, details, name=name, protected=[args.source], status='exported', exact_name=True, archive_requested=args.delivery)


def read_xml_bytes(package, names):
    """Validate a single XML member and return its stored bytes verbatim."""
    part = names[0] if names else package.main
    content_type = package.types.get(part, '')
    if part not in package.names or not (part.lower().endswith(('.xml', '.rels')) or content_type.endswith(('/xml', '+xml'))):
        raise ValueError('Select an existing XML package part')
    package.xml(part)
    return {'status': 'ok', 'view': 'xml', 'part': part, 'data': package.read(part)}


def execute(args, cache_delivery=None):
    """Run one command after importing the only direct third-party component."""
    from docx import Document, __version__ as version  # pylint: disable=import-outside-toplevel
    from tl_io import output_name, read_task, task_root  # pylint: disable=import-outside-toplevel
    from tl_package import Package  # pylint: disable=import-outside-toplevel

    if sys.version_info < (3, 10) or version != '1.2.0':
        raise RuntimeError('Python >=3.10 and python-docx 1.2.0 are required')
    if args.action == 'capabilities':
        return {'status': 'ok', 'api_version': API_VERSION, 'python_docx': version, 'capabilities': CAPABILITIES}, 0
    with task_root() as root:
        if args.action == 'check':
            return self_check(args, Document, Package, version), 0
        if args.action == 'draft' or getattr(args, 'draft', None) is not None:
            from tl_create_draft import run_draft  # pylint: disable=import-outside-toplevel
            return run_draft(root, args, write_document)
        if args.action == 'release-cache':
            from tl_read_cache import release  # pylint: disable=import-outside-toplevel
            return release(root, args.token), 0
        if args.action == 'resume':
            from tl_recovery import resume  # pylint: disable=import-outside-toplevel
            try:
                result = resume(root, args.manifest)
                return result, 0 if result['cleanup']['cleanup_complete'] else 3
            except (OSError, ValueError, RuntimeError) as exc:
                return {'status': 'error', 'task_status': 'recovery_pending', 'task_manifest': args.manifest,
                        'cleanup': {'cleanup_complete': False, 'manifest_removed': False}, 'error': str(exc)}, 1
        if args.action == 'archive':
            from tl_recovery import archive_file
            return archive_file(root, args, Package, validate, failure)
        package = None
        if args.action not in ('create', 'verify-format'):
            source_name = args.source.removeprefix('./')
            if (args.action in ('edit', 'replace', 'comments', 'repack') and '/' not in source_name
                    and args.output in (None, source_name)):
                from archive_delivery import edit_base
                # Listing comments is read-only even while this document awaits archive recovery.
                try:
                    args.edit_base = edit_base(source_name)
                except ValueError as exc:
                    args.edit_conflict = exc
            source_bytes = read_task(root, args.source)
            expected_input = getattr(args, 'expected_input_sha256', None)
            if expected_input is not None and sha256(source_bytes).hexdigest() != expected_input:
                raise ValueError('Edit conflict: input changed; read the latest workspace file')
            package = Package(source_bytes)
            del source_bytes
            if not args.source.lower().endswith(package.extension):
                raise ValueError('Document extension does not match its package content type')
        if args.action == 'verify-format':
            from tl_format_check import check_format  # pylint: disable=import-outside-toplevel
            try:
                source_data, source_identity = read_task(root, args.source, with_identity=True)
                candidate_data, candidate_identity = read_task(root, args.candidate, with_identity=True)
                if source_identity[:2] == candidate_identity[:2]:
                    raise ContractError('format_check_inputs_not_distinct', 'Original and candidate must be different regular files.',
                                        {'action': 'provide_separate_candidate'})
                package, candidate = Package(source_data), Package(candidate_data)
                if package.sha256 == candidate.sha256:
                    raise ContractError('format_check_no_change', 'The candidate has identical bytes; no external format change was checked.',
                                        {'action': 'review_candidate_and_request'})
                if not args.source.lower().endswith(package.extension) or not args.candidate.lower().endswith(candidate.extension):
                    raise ValueError('Document extension mismatch')
                payload = sys.stdin.buffer.read(MAX_SPEC + 1)
                if len(payload) > MAX_SPEC:
                    raise ValueError('Specification is too large')
                return check_format(package, candidate, decode(payload)), 0
            except ContractError:
                raise
            except (ValueError, TypeError, KeyError, IndexError, RuntimeError, SyntaxError, OverflowError, BadZipFile) as exc:
                raise ContractError('format_check_failed', 'The candidate did not pass the single-operation format check.',
                                    {'action': 'review_candidate_and_request'}) from exc
        if args.action == 'read':
            if args.cache or args.cache_token:
                result = cached_read(root, package, args, delivery=cache_delivery)
            else:
                result = read_xml_bytes(package, args.xml_part) if args.format == 'xml' else read_result(package, args)
            return export_report(root, args, result) if args.output else (result, 0)
        if args.action == 'unpack':
            from tl_roundtrip import unpack_package  # pylint: disable=import-outside-toplevel
            bundle = unpack_package(package)
            if args.output:
                return export_report(root, args, {'status': 'ok', **bundle})
            return bundle, 0
        if args.action == 'validate':
            result = validate(package)
            strict_status = (1 if result['status'] != 'verified' else
                             2 if (args.strict_pagination and result['layout']['pagination_warnings']
                                   or args.strict_layout and any(item['level'] == 'warning'
                                       for item in result['layout']['audit']['issues'])) else 0)
            if not args.output and not getattr(args, 'verbose', False):
                _compact_validation_result(result)
            if args.output:
                receipt, status = export_report(root, args, result)
                return receipt, 1 if strict_status == 1 else status or strict_status
            return result, strict_status
        return write_document(root, args, package)


def create_verified_bytes(specification, read_image):
    """Snapshot input independently, generate, then verify content before publish."""
    from tl_create import _validate_spec, build_document  # pylint: disable=import-outside-toplevel
    from tl_create_styles import normalize_spec  # pylint: disable=import-outside-toplevel
    from tl_create_verify import verify_created  # pylint: disable=import-outside-toplevel
    from tl_package import Package  # pylint: disable=import-outside-toplevel

    expected = deepcopy(normalize_spec(specification))
    _validate_spec(deepcopy(expected))
    images = {}
    for block in expected['blocks']:
        references = [block] if block['type'] == 'image' else []
        if block['type'] == 'table':
            references.extend(cell['image'] for row in block['rows'] for cell in row
                              if isinstance(cell, dict) and 'image' in cell)
        for reference in references:
            path = reference['path']
            if path not in images:
                images[path] = read_image(path)
    document = build_document(deepcopy(expected), images.__getitem__)
    stream = BytesIO()
    document.save(stream)
    data = stream.getvalue()
    candidate = Package(data)
    candidate.document()
    checked = verify_created(candidate, expected, images)
    return data, {'blocks': len(expected['blocks']), 'content_verification': checked}


def write_document(root, args, package, *, payload=None):
    """Prepare and validate a document before creating any publication files."""
    from tl_recovery import has_router
    from tl_io import output_name, read_task, suggested_name  # pylint: disable=import-outside-toplevel
    from tl_package import Package  # pylint: disable=import-outside-toplevel

    if payload is None:
        payload = sys.stdin.buffer.read(MAX_SPEC + 1)
    if len(payload) > MAX_SPEC:
        raise ValueError('JSON specification exceeds 16 MiB')
    specification = decode(payload)
    protected = [args.source] if package is not None else []
    extension = package.extension if args.action in ('comments', 'replace', 'repack') else '.docx'
    name = output_name(args.output, extension) if args.output is not None else None

    def read_image(path):
        data = read_task(root, path, 16 * 1024 * 1024)
        protected.append(path)
        return data

    if args.action == 'repack':
        from tl_roundtrip import repack_package  # pylint: disable=import-outside-toplevel
        data, details = repack_package(package, specification)
    elif args.action == 'edit':
        from tl_edit import edit_document  # pylint: disable=import-outside-toplevel
        data, details = edit_document(package, specification, read_image)
    elif args.action == 'replace':
        from tl_replace import replace_document  # pylint: disable=import-outside-toplevel
        if args.require_no_placeholders or args.parts:
            if not isinstance(specification, dict):
                raise ValueError('Replacement specification must be a JSON object')
            if args.require_no_placeholders:
                specification['require_no_placeholders'] = True
            if args.parts:
                if 'parts' in specification:
                    raise ValueError('Select parts using either JSON or --parts')
                specification['parts'] = args.parts
        data, details = replace_document(package, specification)
    elif args.action == 'comments':
        from tl_comments import manage_comments  # pylint: disable=import-outside-toplevel
        if isinstance(specification, dict) and specification.get('action') == 'list' and name is not None:
            raise ValueError('Listing comments does not take an output filename')
        data, details = manage_comments(package, specification)
        if data is None:
            return {'status': 'partial' if details['diagnostics'] else 'ok', **details}, 0
    else:
        data, details = create_verified_bytes(specification, read_image)
    if hasattr(args, 'edit_conflict'):
        raise args.edit_conflict
    base = getattr(args, 'edit_base', None)
    if base and base[1] != package.sha256:
        raise ValueError('Edit conflict: document changed during input read')
    if name is None:
        if package is None:
            title = specification.get('metadata', {}).get('title') or next(
                (block.get('text') or ''.join(run.get('text', '') for run in block.get('runs', []))
                 for block in specification['blocks'] if block['type'] == 'title'), '')
            name = suggested_name(title, '', '文档', extension)
        elif ('/' not in args.source.removeprefix('./') and Path(args.source).suffix.lower() == extension
              and (base or has_router())):
            name = args.source.removeprefix('./')
        else:
            name = suggested_name(Path(args.source).stem, '_批注版' if args.action == 'comments' else '_修订版', '文档副本', extension)
    if getattr(args, 'ai_notice', False):
        from tl_ai_notice import apply_ai_notice  # pylint: disable=import-outside-toplevel
        data = apply_ai_notice(data)
        details['ai_notice_verified'] = True
    verification = validate(Package(data))
    if verification['status'] != 'verified':
        if not getattr(args, 'verbose', False):
            _compact_validation_result(verification)
        return {'status': 'error', 'verification': verification, 'archive_status': 'not_required'}, 1
    receipt, status = finish(root, data, {**details, **verification}, name=name, protected=protected,
                             status='verified' if args.action == 'create' else 'edited', exact_name=args.exact_name,
                             task_id=args.task_id, edit_source=getattr(args, 'source', None), base=base)
    if status == 0 and isinstance(receipt, dict) and receipt.get('task_status') == 'completed' and not getattr(args, 'verbose', False):
        return compact_write_receipt(receipt), status
    return receipt, status


def self_check(args, constructor, package_type, version):
    """Exercise an in-memory Word round trip and optionally the write primitives."""
    probe = constructor()
    probe.add_paragraph('tl-docx probe')
    stream = BytesIO()
    probe.save(stream)
    if package_type(stream.getvalue()).document().paragraphs[0].text != 'tl-docx probe':
        raise RuntimeError('python-docx round-trip self-check failed')
    from xml.parsers.expat import version_info as expat_version  # pylint: disable=import-outside-toplevel
    if args.write:
        from archive_delivery import environment_check  # pylint: disable=import-outside-toplevel
        from tl_io import task_root  # pylint: disable=import-outside-toplevel
        from tl_recovery import task_lock  # pylint: disable=import-outside-toplevel
        with task_root() as root, task_lock(root, wait=False):
            environment_check()
            os.fsync(root)
    return {'status': 'environment-ok', 'api_version': API_VERSION, 'python_docx': version,
            'check_kind': 'environment', 'artifact_validation': 'not_run',
            'expat': '.'.join(map(str, expat_version)), 'xml_resource_budget_available': expat_version >= (2, 6, 0),
            'template_dom_available': expat_version >= (2, 6, 0),
            'structure_available': expat_version >= (2, 6, 0),
            'task_write_check': 'passed' if args.write else 'not_requested'}


def arguments(argv):
    """Parse the public command-line interface."""
    parser = ContractParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('check').add_argument('--write', action='store_true')
    actions.add_parser('capabilities')
    reader = actions.add_parser('read')
    reader.add_argument('source')
    view = reader.add_mutually_exclusive_group()
    view.add_argument('--summary', action='store_true', help='show document coverage and headings (32 KiB per stdout page)')
    view.add_argument('--headings', action='store_true', help='show outline only, without --details')
    view.add_argument('--paragraph-range', metavar='START:END')
    view.add_argument('--section', metavar='HEADING')
    reader.add_argument('--section-occurrence', type=int)
    reader.add_argument('--format', choices=('json', 'text', 'structure', 'xml'), default='json')
    reader.add_argument('--revisions', choices=('accepted', 'original', 'all'))
    related = reader.add_mutually_exclusive_group()
    related.add_argument('--include-related', dest='include_related', action='store_true', default=None)
    related.add_argument('--body-only', dest='include_related', action='store_false')
    reader.add_argument('--xml-part', action='append', default=[])
    report_view = reader.add_mutually_exclusive_group()
    report_view.add_argument('--report', action='store_true')
    report_view.add_argument('--compact-json', action='store_true')
    reader.add_argument('--tables', choices=('summary', 'rows'))
    reader.add_argument('--table-header', action='append', default=[])
    reader.add_argument('-o', '--output')
    reader.add_argument('--delivery', action='store_true')
    reader.add_argument('--max-output-bytes', type=int)
    reader.add_argument('--cursor')
    reader.add_argument('--all-content', action='store_true')
    reader.add_argument('--fragment-records', action='store_true')
    content_view = reader.add_mutually_exclusive_group()
    content_view.add_argument('--content', action='store_true')
    content_view.add_argument('--full', action='store_true')
    reader.add_argument('--details', action='store_true', help='show locations and runs in the default JSON content view')
    cache = reader.add_mutually_exclusive_group()
    cache.add_argument('--cache', action='store_true')
    cache.add_argument('--cache-token')
    actions.add_parser('release-cache').add_argument('token')
    format_checker = actions.add_parser('verify-format')
    format_checker.add_argument('source')
    format_checker.add_argument('candidate')
    validator = actions.add_parser('validate')
    validator.add_argument('source')
    validator.add_argument('--strict-pagination', action='store_true')
    validator.add_argument('--strict-layout', action='store_true')
    validator.add_argument('--verbose', action='store_true')
    validator.add_argument('-o', '--output')
    validator.add_argument('--delivery', action='store_true')
    archiver = actions.add_parser('archive')
    archiver.add_argument('source')
    archiver.add_argument('--sha256', required=True)
    actions.add_parser('resume').add_argument('manifest')
    unpacker = actions.add_parser('unpack')
    unpacker.add_argument('source')
    unpacker.add_argument('-o', '--output')
    unpacker.add_argument('--delivery', action='store_true')
    draft_arguments(actions)
    for action in ('create', 'edit', 'comments', 'replace', 'repack'):
        writer = actions.add_parser(action)
        if action == 'create':
            writer.add_argument('--draft', help='consume a managed draft in place of stdin')
            writer.add_argument('--draft-bytes', type=int, help='expected final draft byte count')
        else:
            writer.add_argument('source')
            writer.add_argument('--expected-input-sha256', help='Require the input digest from the previous write receipt')
        writer.add_argument('output', nargs='?')
        writer.add_argument('--ai-notice', action='store_true', help='Ensure the final Word file has a visible AI generation notice')
        writer.add_argument('--exact-name', action='store_true')
        writer.add_argument('--task-id', help='optional unique 32-digit lowercase hexadecimal recovery identifier')
        writer.add_argument('--verbose', action='store_true')
        if action == 'replace':
            writer.add_argument('--parts', nargs='+')
            writer.add_argument('--require-no-placeholders', action='store_true')
    args = parser.parse_args(argv)
    if args.action == 'create' and (args.draft is None) != (args.draft_bytes is None):
        parser.error('--draft and --draft-bytes must be supplied together')
    if args.action == 'read':
        alternate_view = args.format != 'json' or any((args.report, args.compact_json, args.summary, args.headings, args.tables))
        if args.content and alternate_view:
            parser.error('--content cannot be combined with another explicit output view')
        if args.full and alternate_view:
            parser.error('--full cannot be combined with another explicit output view')
        args.content = args.content or not (args.full or alternate_view)
        if args.details and not args.content:
            raise UsageError(
                '--details requires the default JSON content view. Remove --details to keep the selected view, '
                'or use --paragraph-range START:END --details to locate editable runs.',
                action='choose_read_view',
            )
        if args.fragment_records and (args.format not in ('json', 'structure') or args.max_output_bytes is None):
            parser.error('--fragment-records requires JSON/structure and an explicit --max-output-bytes')
        if (args.cache or args.cache_token) and (args.format != 'json' or args.output):
            parser.error('Parsing cache requires JSON stdout content/report output, without -o')
        if args.format == 'text' and (args.cursor is not None or args.max_output_bytes is not None or args.summary):
            parser.error('Text output cannot use cursors, a byte budget or summary mode')
        if args.max_output_bytes is not None and args.max_output_bytes < MIN_BUDGET:
            parser.error(f'Byte budget must be at least {MIN_BUDGET}')
        if args.all_content and (args.max_output_bytes is not None or args.cursor is not None
                                 or args.fragment_records or args.output is not None
                                 or args.format != 'json' or not args.content):
            parser.error('--all-content requires default JSON content stdout without paging or file output')
        if args.section_occurrence is not None and (not args.section or args.section_occurrence < 1):
            parser.error('--section-occurrence requires --section and a positive index')
        if args.xml_part and args.format not in ('structure', 'xml'):
            parser.error('--xml-part requires --format structure or xml')
        if args.format in ('structure', 'xml') and any((args.headings, args.summary, args.paragraph_range, args.section,
                                                       args.table_header, args.report, args.compact_json, args.tables)):
            parser.error('The XML views cannot be combined with report selectors')
        if args.format == 'xml' and (args.revisions or args.include_related is not None or args.cursor or args.max_output_bytes
                                     or len(args.xml_part) > 1):
            parser.error('The raw XML view returns one original part without revision or paging options')
        if args.format == 'text' and any((args.report, args.compact_json, args.tables, args.table_header)):
            parser.error('Report table options require JSON output')
        if args.tables and not args.compact_json:
            parser.error('--tables requires --compact-json')
        args._bounded_stdio = args.output is None
        if args._bounded_stdio and args.max_output_bytes is not None and args.max_output_bytes > DEFAULT_OUTPUT_BUDGET:
            parser.error('Stdout byte budget must be at most 32768')
    if getattr(args, 'delivery', False) and not args.output:
        parser.error('--delivery requires an explicit report output filename')
    if getattr(args, 'exact_name', False) and args.output is None:
        parser.error('--exact-name requires an explicit output filename')
    if getattr(args, 'task_id', None) is not None and not re.fullmatch(r'[0-9a-f]{32}', args.task_id):
        parser.error('--task-id requires 32 lowercase hexadecimal digits')
    return args


def write_stdout(output):
    """One complete byte write plus flush; never append JSON after a failure."""
    if sys.stdout.buffer.write(output) != len(output):
        raise OSError('Incomplete stdout write')
    sys.stdout.buffer.flush()


def delivery_diagnostic(action, *, cleanup=False):
    """After a failed handoff, report stable fields on stderr only."""
    code = 'cache_cleanup_incomplete' if cleanup else 'output_delivery_failed'
    message = 'cache cleanup incomplete' if cleanup else 'output delivery failed'
    next_action = 'retain_unverified_files' if cleanup else 'inspect_received_bytes_before_retry'
    print(encode(failure(ContractError(code, message, {'action': next_action}), action)).decode('utf-8'),
          end='', file=sys.stderr)


def main(argv=None):
    """Emit one business result; a new cache is handed off only after flush."""
    from tl_read_cache import CacheDelivery  # pylint: disable=import-outside-toplevel

    try:
        args = arguments(argv)
    except UsageError as exc:
        payload = failure(exc, 'arguments')
        print(payload['error'], file=sys.stderr)
        try:
            write_stdout(encode(payload))
        except (OSError, ValueError, TypeError, OverflowError):
            delivery_diagnostic('arguments')
        return 2
    delivery = CacheDelivery()
    status = 1
    try:
        try:
            payload, status = execute(args, cache_delivery=delivery)
        except (ImportError, OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, SyntaxError, OverflowError, BadZipFile) as exc:
            payload = failure(exc, args.action)
            print(f"tl-docx {args.action}: {payload['error']}", file=sys.stderr)
            status = 1
        if isinstance(payload, dict) and payload.get('status') == 'error' and 'error_code' not in payload:
            defaults = failure(RuntimeError(), args.action)
            for key in ('error_code', 'retryable', 'next_action'):
                payload.setdefault(key, defaults[key])
        if isinstance(payload, dict) and 'final_deliverables' in payload and isinstance(payload.get('cleanup'), dict):
            payload['cleanup_complete'] = payload['cleanup']['cleanup_complete']
        if args.action == 'read' and args.format == 'text' and not args.output and status == 0:
            if payload['issues']:
                print('Partial read: ' + ', '.join(sorted({issue['code'] for issue in payload['issues']})), file=sys.stderr)
            output = plain_report(payload)
        elif args.action == 'read' and args.format == 'xml' and not args.output and status == 0:
            output = payload['data']
        else:
            output = encode(payload)
        if args.action == 'read' and len(output) > DEFAULT_OUTPUT_BUDGET:
            error = ContractError('output_budget_exceeded', 'Read result exceeds 32 KiB. Use paged JSON or an explicit -o export.',
                                  {'action': 'use_paged_read_or_export'})
            output, status = encode(failure(error, 'read')), 1
        write_stdout(output)
        if status == 0:
            delivery.handoff()
    except (OSError, ValueError, TypeError, OverflowError):
        # A prefix may already have reached the consumer: never append error JSON.
        delivery_diagnostic(args.action)
        status = 1
    finally:
        try:
            delivery.close()
        except (OSError, ValueError, RuntimeError):
            delivery_diagnostic(args.action, cleanup=True)
            status = 1
    return status


if __name__ == '__main__':
    raise SystemExit(main())
