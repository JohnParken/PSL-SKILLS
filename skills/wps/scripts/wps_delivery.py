"""CLI-only final-file archival; never infer ownership of caller input files."""
from collections import defaultdict
from pathlib import Path
import hashlib
from _wps_artifact_runtime.archive_delivery import archive_delivery, archive_user_message, archive_user_notice

MAX_DIAGNOSTIC_SAMPLES = 12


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
    if (
        verbose
        or not isinstance(result, dict)
        or result.get('status') not in ('success', 'partial')
        or result.get('cleanup_complete') is not True
        or result.get('publication_outcome') != 'published_verified'
    ):
        return result
    delivery = result.get('delivery') if isinstance(result.get('delivery'), dict) else {}
    target_name = Path(result.get('output') or result.get('target') or result.get('output_file') or output).name
    receipt = {
        'status': result['status'],
        'output': target_name,
        'archive_status': delivery.get('archive_status', 'unknown'),
        'archive_user_notice': delivery.get('archive_user_notice', ''),
    }
    if result.get('partial'):
        receipt['partial'] = True
    if result.get('fallback_used'):
        receipt['fallback_used'] = True
    warnings = list(delivery.get('warnings') or []) + list(result.get('spec_warnings') or [])
    if warnings:
        receipt['warnings'] = warnings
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


def finish_delivery(result, output, protected_inputs=()):
    """Preserve business/partial/exit contracts while adding explicit archive state."""
    blockers = []
    if result.get('status') not in ('success', 'partial'):
        blockers.append('business_result_not_accepted')
    if result.get('output_written') is not True:
        blockers.append('final_output_not_published')
    if result.get('publication_verification') != 'identity_and_bytes_verified':
        blockers.append('publication_not_verified')
    if result.get('cleanup_complete') is not True:
        blockers.append('internal_cleanup_incomplete')
    if blockers:
        # This final-file boundary declares one requested deliverable.
        # Unready delivery is failure, never a no-delivery/read-only task.
        delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                    'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                    'reason_code': 'delivery_not_ready', 'blocking_reasons': blockers,
                    'files': [{'output': str(output), 'archive_output': None, 'archive_status': 'failed',
                               'archive_verified': False, 'reason_code': 'delivery_not_ready'}], 'warnings': []}
        delivery['archive_message'] = archive_user_message(delivery)
        delivery['archive_user_notice'] = archive_user_notice(delivery)
        result['delivery'] = delivery
        return result
    delivery = None
    try:
        task = Path.cwd()
        path = Path(output)
        path = path.relative_to(task) if path.is_absolute() else path
        from wps_access import read_input
        expected_hash = result.get('published_sha256')
        if not expected_hash or hashlib.sha256(read_input(path)).hexdigest() != expected_hash:
            raise ValueError('Final file changed since publication verification; archive not attempted')
        protected = []
        for value in protected_inputs:
            if value is not None:
                item = Path(value)
                protected.append(item.relative_to(task) if item.is_absolute() else item)
        delivery = archive_delivery([path], protected)
        if hashlib.sha256(read_input(path)).hexdigest() != expected_hash:
            delivery['archive_status'] = 'failed'
            delivery.setdefault('warnings', []).append('Final file changed during delivery; inspect existing copies')
            delivery['archive_message'] = archive_user_message(delivery)
            delivery['archive_user_notice'] = archive_user_notice(delivery)
    except Exception as exc:
        if delivery is None:
            delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                        'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                        'reason_code': 'delivery_verification_failed',
                        'files': [{'output': str(output), 'archive_output': None, 'archive_status': 'failed',
                                   'archive_verified': False, 'reason_code': 'delivery_verification_failed'}], 'warnings': []}
        delivery['archive_status'] = 'failed'
        delivery.setdefault('warnings', []).append(str(exc))
        delivery['archive_message'] = archive_user_message(delivery)
        delivery['archive_user_notice'] = archive_user_notice(delivery)
    if delivery['archive_status'] == 'failed':
        for item in delivery.get('files', []):
            if item.get('archive_status') in ('copied', 'already_archived'):
                item.update(archive_status='failed', archive_verified=False, reason_code='delivery_verification_failed')
        delivery.update(completed_count=0, failed_count=delivery.get('requested_count', 1))
    result['delivery'] = delivery
    return result
