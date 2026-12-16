"""CLI-only final-file archival; never infer ownership of caller input files."""
from collections import defaultdict
from pathlib import Path
import re
from _wps_artifact_runtime.archive_delivery import (
    ARCHIVE_CONTRACT, ArchiveEvidenceError, active_edit, archive_delivery, archive_failure_code,
    archive_receipt, validate_delivery_output,
)
from _wps_artifact_runtime.artifact_files import _paths_alias
from wps_task_paths import verify_delivery_output

MAX_DIAGNOSTIC_SAMPLES = 12
_ARCHIVE_SUCCESS_ITEMS = frozenset({'copied', 'already_archived'})
_STABLE_CONTRACT_VALUE = re.compile(r'[a-z][a-z0-9_]{0,63}\Z')


def _stable_contract_value(value):
    """Keep enum-like receipt values while excluding path or prose payloads."""
    return value if isinstance(value, str) and _STABLE_CONTRACT_VALUE.fullmatch(value) else None


def _compact_archive_failures(delivery, output_name, archive_verified):
    """Expose per-file failure codes without forwarding archive paths or errors."""
    failures = []
    files = delivery.get('files')
    if isinstance(files, list):
        for item in files:
            if not isinstance(item, dict):
                continue
            file_succeeded = (
                item.get('archive_status') in _ARCHIVE_SUCCESS_ITEMS
                and item.get('archive_verified') is True
            )
            if file_succeeded and item.get('output') == output_name:
                continue
            if file_succeeded:
                reason_code = 'archive_output_mismatch'
            else:
                reason_code = _stable_contract_value(item.get('reason_code'))
                if reason_code is None:
                    reason_code = _stable_contract_value(item.get('error_code')) or 'archive_failure_unclassified'
            failure = {'output': output_name, 'reason_code': reason_code}
            if failure not in failures:
                failures.append(failure)
    if not archive_verified and not failures:
        reason_code = _stable_contract_value(delivery.get('reason_code')) or 'archive_receipt_unverified'
        failures.append({'output': output_name, 'reason_code': reason_code})
    return failures


def compact_issues(issues, limit=MAX_DIAGNOSTIC_SAMPLES):
    """Group issues by (code, part, property) and return (sampled, summary, omitted_count)."""
    if not issues:
        return [], [], 0
    upstream_omitted = 0
    real_issues = []
    for item in issues:
        if isinstance(item, dict) and item.get('code') == 'source_format_diagnostics_truncated':
            upstream_omitted += int(item.get('omitted') or 0)
        else:
            real_issues.append(item)
    groups = defaultdict(list)
    for item in real_issues:
        if isinstance(item, dict):
            path = item.get('path') or ''
            part = path.strip('/').split('/')[0] if path.strip('/') else None
            key = (item.get('code'), part, item.get('property'))
        else:
            key = (str(item), None, None)
        groups[key].append(item)
    summary = []
    for (code, part, prop), items in sorted(
        groups.items(),
        key=lambda kv: (-len(kv[1]), kv[0][0] or '', kv[0][1] or '', kv[0][2] or ''),
    ):
        entry = {'code': code, 'count': len(items)}
        if part is not None:
            entry['part'] = part
        if prop is not None:
            entry['property'] = prop
        summary.append(entry)
    if len(real_issues) <= limit and upstream_omitted == 0:
        return list(real_issues), summary, 0
    sampled = []
    seen = set()
    for entry in summary:
        if len(sampled) >= limit:
            break
        key = (entry['code'], entry.get('part'), entry.get('property'))
        first = groups[key][0]
        sampled.append(first)
        seen.add(id(first))
    for item in real_issues:
        if len(sampled) >= limit:
            break
        if id(item) not in seen:
            sampled.append(item)
            seen.add(id(item))
    omitted_count = (len(real_issues) - len(sampled)) + upstream_omitted
    return sampled, summary, omitted_count


def format_write_receipt(result, *, output, verbose=False):
    """Return a concise write receipt on clean CLI completions unless verbose is requested."""
    delivery = result.get('delivery') if isinstance(result, dict) else None
    delivery = delivery if isinstance(delivery, dict) else {}
    if (
        verbose
        or not isinstance(result, dict)
        or result.get('status') not in ('success', 'partial')
        or result.get('cleanup_complete') is not True
        or result.get('publication_outcome') != 'published_verified'
    ):
        if delivery.get('temporary_residuals'):
            result['cleanup_complete'] = False
        return result
    target_name = Path(result.get('output') or result.get('target') or result.get('output_file') or output).name
    actual_output = Path(output).name
    if target_name != actual_output and delivery.get('archive_status') == 'success':
        delivery = {**delivery, 'archive_status': 'unknown', 'diagnostic_code': 'archive_receipt_mismatch'}
    archive = archive_receipt(delivery, [actual_output], attempted=result.get('archive_attempted', bool(delivery)),
                              sha256=result.get('published_sha256'))
    residuals = delivery.get('temporary_residuals') or []
    if isinstance(residuals, (list, tuple)):
        residual_count = len(residuals)
    else:
        residual_count = 1
    receipt = {
        'status': result['status'],
        'output': target_name,
        **archive,
        'cleanup_complete': result.get('cleanup_complete') is True and residual_count == 0,
    }
    if result.get('ai_notice_verified') is True:
        receipt['ai_notice_verified'] = True
        for key in ('ai_notice_scope', 'ai_notice_layout_verification'):
            if key in result:
                receipt[key] = result[key]
    if 'reason_code' in delivery and delivery.get('reason_code') is not None:
        reason_code = _stable_contract_value(delivery.get('reason_code'))
        if reason_code is not None:
            receipt['reason_code'] = reason_code
    if 'fallback_reason' in delivery and delivery.get('fallback_reason') is not None:
        fallback_reason = _stable_contract_value(delivery.get('fallback_reason'))
        if fallback_reason is not None:
            receipt['fallback_reason'] = fallback_reason
    failures = _compact_archive_failures(delivery, actual_output, archive['archive_verified'])
    if failures:
        receipt['archive_failures'] = failures
    if residual_count:
        # The count keeps cleanup failures visible without exposing archive paths.
        receipt['archive_temp_residual_count'] = residual_count
    if result.get('partial'):
        receipt['partial'] = True
    source_controls = result.get('source_text_controls_normalized')
    if isinstance(source_controls, dict) and source_controls:
        receipt['source_text_controls_normalized'] = source_controls
    if result.get('fallback_used'):
        receipt['fallback_used'] = True
    warnings = list(delivery.get('warnings') or []) + list(result.get('spec_warnings') or [])
    if warnings:
        receipt['warnings'] = [
            '当前 questionId 缺失或无效，未归档。'
            if warning == 'Current host questionId is unavailable or invalid; archive not performed' else warning
            for warning in warnings
        ]
    if result.get('conversion_issues_summary'):
        receipt['issues_summary'] = result['conversion_issues_summary']
    elif result.get('conversion_issues') or result.get('issues'):
        _, summary, omitted = compact_issues(result.get('conversion_issues') or result.get('issues'))
        receipt['issues_summary'] = summary
        if omitted > 0:
            receipt['omitted_count'] = omitted
    if result.get('omitted_count') and 'omitted_count' not in receipt:
        receipt['omitted_count'] = result['omitted_count']
    return receipt


def _record_delivery(result, delivery, output, *, attempted):
    output_name = Path(output).name
    receipt = archive_receipt(delivery, [output_name], attempted=attempted, sha256=result.get('published_sha256'))
    delivery.update(receipt)
    if result.get('publication_verification') != 'identity_and_bytes_verified' or result.get('output_written') is not True:
        receipt['final_deliverables'] = []
    result.update(receipt, delivery=delivery)
    return result


def apply_deferred_cleanup(result, scope):
    """Normalize CLI cleanup after archive without changing the archive outcome."""
    if not isinstance(result, dict):
        return result
    report = scope.report()
    deferred = result.pop('cleanup_deferred', False) is True
    prior = result.get('cleanup_complete')
    existing_issues = list(result.get('cleanup_issues') or [])
    if deferred or not isinstance(prior, bool):
        business_complete = report['cleanup_complete'] and not existing_issues
    else:
        business_complete = prior and report['cleanup_complete']
    delivery = result.get('delivery') if isinstance(result.get('delivery'), dict) else {}
    residuals = delivery.get('temporary_residuals') or []
    complete = business_complete and not residuals and delivery.get('cleanup_complete') is not False
    issues = existing_issues
    for issue in report['cleanup_issues']:
        if issue not in issues:
            issues.append(issue)
    if residuals:
        issue = {'reason': 'Archive temporary cleanup incomplete'}
        if issue not in issues:
            issues.append(issue)
    if complete and delivery:
        from _wps_artifact_runtime.archive_delivery import refresh_edit_readiness
        refresh_edit_readiness(delivery)
        result['same_turn_edit_ready'] = delivery.get('same_turn_edit_ready') is True
    result.update(business_cleanup_complete=business_complete, cleanup_complete=complete, cleanup_issues=issues)
    return result


def finish_delivery(result, output, protected_inputs=()):
    """Preserve business/partial/exit contracts while adding explicit archive state."""
    blockers = []
    if result.get('status') not in ('success', 'partial'):
        blockers.append('publication_readback_failed' if result.get('status') == 'readback-failed' else 'business_result_not_accepted')
    if result.get('output_written') is not True:
        blockers.append('final_output_not_published')
    if result.get('publication_verification') != 'identity_and_bytes_verified':
        blockers.append('publication_not_verified')
    if blockers:
        # This final-file boundary declares one requested deliverable.
        # Unready delivery is failure, never a no-delivery/read-only task.
        delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                    'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                    'reason_code': 'delivery_not_ready', 'blocking_reasons': blockers,
                    'files': [{'output': str(output), 'archive_output': None, 'archive_status': 'failed',
                               'archive_verified': False, 'reason_code': 'delivery_not_ready'}], 'warnings': []}
        return _record_delivery(result, delivery, output, attempted=False)
    delivery = None
    attempted = False
    diagnostic_code = 'archive_invalid_filename'
    try:
        task = Path.cwd()
        path = Path(output)
        path = validate_delivery_output(path.relative_to(task) if path.is_absolute() else path)
        diagnostic_code = 'publication_file_verification_failed'
        verify_delivery_output(path, result)
        protected = []
        for value in protected_inputs:
            if value is not None:
                item = Path(value)
                protected.append(item.relative_to(task) if item.is_absolute() else item)
        if active_edit(path) is not None:
            protected = [item for item in protected if not _paths_alias(path, item)]
        attempted = True
        diagnostic_code = 'archive_exception'
        delivery = archive_delivery([path], protected, expected_sha256=result['published_sha256'])
        diagnostic_code = 'archive_verification_failed'
        verify_delivery_output(path, result)
        if delivery['archive_status'] == 'success' and any(
                item.get('sha256') != result['published_sha256'] for item in delivery['files']):
            raise ArchiveEvidenceError('Archive copy differs from verified publication; inspect existing copies', 'archive_target_changed')
    except Exception as exc:
        specific = ('archive_source_missing' if isinstance(exc, FileNotFoundError) and diagnostic_code != 'archive_exception'
                     else archive_failure_code(exc, diagnostic_code))
        if delivery is None:
            delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                        'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                        'reason_code': 'delivery_verification_failed', 'diagnostic_code': specific,
                        'files': [{'output': str(output), 'archive_output': None, 'archive_status': 'failed',
                                   'archive_verified': False, 'reason_code': 'delivery_verification_failed'}], 'warnings': []}
        if delivery['archive_status'] != 'failed':
            delivery.update(archive_status='failed', diagnostic_code=specific)
        delivery.setdefault('warnings', []).append(str(exc))
    if delivery['archive_status'] == 'failed':
        for item in delivery.get('files', []):
            if item.get('archive_status') in ('copied', 'already_archived'):
                item.update(archive_status='failed', archive_verified=False, reason_code='delivery_verification_failed')
        delivery.update(completed_count=0, failed_count=delivery.get('requested_count', 1))
    return _record_delivery(result, delivery, output, attempted=attempted)
