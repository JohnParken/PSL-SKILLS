"""Additive CLI delivery metadata; never change primary success or calculation status."""
from collections import defaultdict
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
from _artifact_runtime.archive_delivery import (
    ARCHIVE_CONTRACT, ArchiveEvidenceError, active_edit, authorize_stage, archive_delivery,
    archive_failure_code, archive_receipt, valid_publication_sha256, validate_input_path,
    validate_delivery_output,
)
from _artifact_runtime.artifact_files import _paths_alias
from _artifact_runtime.controlled_cleanup import TaskFiles

MAX_DIAGNOSTIC_SAMPLES = 12
_MISSING_QUESTION_ID_WARNING = 'Current host questionId is unavailable or invalid; archive not performed'
_ACCEPTED_WRITES = frozenset({'success', 'calculated_subset', 'edited', 'imported', 'exported', 'validated', 'partial', 'incomplete'})
_SUCCESSFUL_COPIES = frozenset({'copied', 'already_archived'})
_STABLE_CODE = re.compile(r'[a-z][a-z0-9_]{0,63}')


def compact_issues(issues, limit=MAX_DIAGNOSTIC_SAMPLES):
    """Group issues by (code, sheet) and return (sampled, summary, omitted_count)."""
    if not issues:
        return [], [], 0
    groups = defaultdict(list)
    for item in issues:
        if isinstance(item, dict):
            key = (item.get('code'), item.get('sheet'))
        else:
            key = (str(item), None)
        groups[key].append(item)
    summary = []
    for (code, sheet), items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0][0] or '', kv[0][1] or '')):
        entry = {'code': code, 'count': len(items)}
        if sheet is not None:
            entry['sheet'] = sheet
        summary.append(entry)
    if len(issues) <= limit:
        return list(issues), summary, 0
    sampled = []
    seen = set()
    ordered_keys = [(entry['code'], entry.get('sheet')) for entry in summary]
    for key in ordered_keys:
        if len(sampled) >= limit:
            break
        first = groups[key][0]
        sampled.append(first)
        seen.add(id(first))
    for item in issues:
        if len(sampled) >= limit:
            break
        if id(item) not in seen:
            sampled.append(item)
            seen.add(id(item))
    return sampled, summary, len(issues) - len(sampled)


def is_written_partial_edit(result):
    """Identify a written edit partial only because special formula caches remain unverified.

    Callers must still validate the exit code, published file identity, archive state,
    cleanup state, and any temporary residuals before treating the result as complete.
    """
    return (isinstance(result, dict) and result.get('status') == 'partial'
            and result.get('output_written') is True
            and result.get('retained_special_formulas_unverified') is True)


def recovery_action(result):
    """Return an action, never authorize an unconditional replay of the write."""
    if result.get('archive_verified') is True:
        return 'none' if result.get('cleanup_complete') is True else 'inspect_cleanup'
    if not result.get('output_written'):
        if result.get('reason_code') == 'format_mismatch':
            return 'inspect_original_format'
        if result.get('business_content_verified') is False:
            return 'inspect_source_and_mapping'
        return 'inspect_business_failure'
    codes = {item.get('reason_code') for item in result.get('archive_diagnostics') or [] if isinstance(item, dict)}
    codes.update((result.get('reason_code'), result.get('fallback_reason')))
    if 'archive_conflict' in codes:
        return 'resolve_archive_conflict'
    if codes & {'current_question_id_unavailable', 'missing_router_config', 'invalid_question_id'}:
        return 'restore_host_config'
    if codes & {'archive_digest_mismatch', 'publication_file_verification_failed'}:
        return 'verify_file_identity'
    return 'inspect_archive_failure'


def delivery_flags(result):
    """Keep business, archive and cleanup outcomes distinct even for legacy exit code 0."""
    written = result.get('output_written') is True
    complete = written and result.get('status') in _ACCEPTED_WRITES - {'partial', 'incomplete'}
    if (written and result.get('schema_version') == 'table_workflow_receipt_v1'
            and result.get('status') == 'partial' and result.get('accepted_metadata_only') is True
            and result.get('business_content_verified') is True):
        complete = True
    archived = result.get('archive_status') == 'success' and result.get('archive_verified') is True
    action = recovery_action(result)
    result.update(recovery_action=action, retry_allowed_now=False, business_complete=complete, delivery_complete=complete and archived and result.get('cleanup_complete') is True,
                  retry_archive_only=written and not archived and action != 'verify_file_identity' and result.get('archive_attempted') is True
                  and bool(result.get('final_deliverables')) and valid_publication_sha256(result.get('sha256')))


def compact_write_receipt(result):
    """Return a concise receipt for clean writes and safely completed partial writes."""
    delivery = result.get('delivery') if isinstance(result.get('delivery'), dict) else {}
    files = delivery.get('files')
    files = files if isinstance(files, list) else []
    outputs = result.get('final_deliverables')
    if not isinstance(outputs, list):
        outputs = [result['output']] if isinstance(result.get('output'), str) else []
    attempted = result.get('archive_attempted')
    if not isinstance(attempted, bool):
        attempted = delivery.get('archive_status') in ('success', 'partial', 'failed')
    published_sha256 = result.get('sha256')
    if not valid_publication_sha256(published_sha256):
        published_sha256 = None
    receipt = {'status': result.get('status'), 'output': result.get('output')}
    for key in ('content_summary', 'business_content_verified', 'format_preservation'):
        if key in result:
            receipt[key] = result[key]
    if result.get('status') == 'incomplete' and receipt.get('format_preservation', {}).get('verified'):
        receipt.pop('format_preservation')
        receipt['format_verified'] = True
    if result.get('status') in ('incomplete', 'partial') and 'content_summary' in receipt:
        receipt['content_summary'] = {key: receipt['content_summary'][key] for key in ('output_data_rows', 'cleared_cells')}
    notice = result.get('ai_notice')
    if (isinstance(notice, dict) and notice.get('status') == 'applied'
            and isinstance(notice.get('sheet'), str) and isinstance(notice.get('cell'), str)):
        receipt['ai_notice'] = {'status': notice['status'], 'sheet': notice['sheet'], 'cell': notice['cell']}
    receipt.update(archive_receipt(
        delivery, outputs, attempted=attempted,
        sha256=published_sha256 if len(outputs) == 1 else None))
    if valid_publication_sha256(published_sha256) and 'sha256' not in receipt:
        receipt['sha256'] = published_sha256
    cleanup = result.get('cleanup') if isinstance(result.get('cleanup'), dict) else {}
    states = (result.get('cleanup_complete'), cleanup.get('cleanup_complete'), delivery.get('cleanup_complete'))
    receipt['cleanup_complete'] = (False if any(state is False for state in states)
                                   else True if any(state is True for state in states) else None)
    residuals = delivery.get('temporary_residuals')
    if residuals:
        receipt['archive_temp_residual_count'] = len(residuals)
        receipt['cleanup_complete'] = False
    if result.get('input_warnings'):
        receipt['input_warnings'] = result['input_warnings']
    for key in ('reason_code', 'fallback_reason'):
        value = _stable_code(delivery.get(key))
        if value:
            receipt[key] = value
    failures = []
    for name, item in zip(outputs, files):
        if not isinstance(item, dict):
            continue
        if item.get('archive_status') in _SUCCESSFUL_COPIES and item.get('archive_verified') is True:
            if item.get('output') != name:
                failures.append({'output': name, 'reason_code': 'archive_output_mismatch'})
        elif item.get('archive_status') == 'failed':
            reason = _stable_code(item.get('reason_code')) or _stable_code(item.get('error_code'))
            failures.append({'output': name, 'reason_code': reason or 'archive_failure_unclassified'})
    if outputs and not failures and attempted and not receipt['archive_verified']:
        reason = _stable_code(delivery.get('reason_code')) or 'archive_receipt_unverified'
        failures = [{'output': name, 'reason_code': reason} for name in outputs]
    if failures:
        receipt['archive_failures'] = failures
    warnings = list(delivery.get('warnings') or [])
    # The structured host diagnostic already explains this warning in the compact receipt.
    if delivery.get('reason_code') == 'current_question_id_unavailable' and receipt.get('archive_diagnostics'):
        warnings = [warning for warning in warnings if warning != _MISSING_QUESTION_ID_WARNING]
    if warnings:
        receipt['warnings'] = warnings
    incomplete = result.get('status') == 'incomplete'
    partial_edit = is_written_partial_edit(result)
    issues = result.get('issues')
    if incomplete or partial_edit:
        issue_list = list(issues) if isinstance(issues, (list, tuple)) else []
        summary = result.get('issues_summary')
        if not isinstance(summary, list) or not summary:
            _, summary, _ = compact_issues(issue_list)
        counts_by_code = defaultdict(int)
        for item in summary:
            if not isinstance(item, dict):
                continue
            code = item.get('code')
            count = item.get('count')
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                counts_by_code[code if isinstance(code, str) else str(code)] += count
        if counts_by_code:
            receipt['issues_summary'] = [
                {'code': code, 'count': count}
                for code, count in sorted(counts_by_code.items(), key=lambda item: item[0])
            ]
            total_issues = sum(counts_by_code.values())
        else:
            previous_omitted = result.get('omitted_count')
            if not isinstance(previous_omitted, int) or isinstance(previous_omitted, bool) or previous_omitted < 0:
                previous_omitted = 0
            total_issues = len(issue_list) + previous_omitted
        if total_issues:
            # The compact receipt omits every per-cell row, so this is the full omitted total.
            receipt['omitted_count'] = total_issues
        for key in ('output_written', 'engine', 'formula_count', 'calculated_count',
                    'excel_equivalence_verified', 'appearance', 'retained_unverified_formula_cache_count'):
            if key in result:
                receipt[key] = result[key]
        if partial_edit:
            for key in ('retained_special_formulas_unverified', 'calculation_status'):
                if key in result:
                    receipt[key] = result[key]
        if result.get('retained_not_refreshed'):
            receipt['retained_not_refreshed'] = result['retained_not_refreshed']
        if 'task_status' in result:
            receipt['task_status'] = result['task_status']
        return receipt

    if result.get('issues_summary'):
        receipt['issues_summary'] = result['issues_summary']
    elif issues:
        _, summary, _ = compact_issues(issues)
        receipt['issues_summary'] = summary
    if result.get('omitted_count'):
        receipt['omitted_count'] = result['omitted_count']
    if result.get('calculation_status') == 'not_run':
        for key in ('calculation_status', 'output_written', 'retained_unverified_formula_cache_count'):
            if key in result:
                receipt[key] = result[key]
    if result.get('schema_version') == 'table_workflow_receipt_v1' or 'audit' in result:
        for key in (
            'schema_version', 'verification', 'audit', 'audit_sha256',
            'output_written', 'audit_written', 'write_count', 'warning_count',
            'warnings_preview', 'warnings_omitted', 'checks_failed',
            'checks_unassessed', 'lookup_count', 'check_count',
        ):
            if key in result:
                receipt[key] = result[key]
        if 'same_turn_edit_ready' in result:
            receipt['same_turn_edit_ready'] = result['same_turn_edit_ready']
    return receipt


def _stable_code(value):
    return value if isinstance(value, str) and _STABLE_CODE.fullmatch(value) else None


def unused_output(value, protected_inputs=()):
    """Validate a new output against the workspace only; the archive owns its collisions."""
    path = validate_delivery_output(value, protected_inputs)
    if os.path.lexists(path):
        raise ValueError('Output already exists; choose a new filename')
    return path


def _identity(info):
    return info.st_dev, info.st_ino


def _verify_bytes(parent, name, receipt):
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(name, flags, dir_fd=parent), 'rb') as stream:
        before = os.fstat(stream.fileno())
        size = receipt['file_size']
        if (not stat.S_ISREG(before.st_mode) or _identity(before) != tuple(receipt['published_identity'])
                or before.st_size != size):
            raise ArchiveEvidenceError('File identity or size differs from publication', 'publication_type_or_size_changed')
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
        if remaining or stream.read(1) or digest.hexdigest() != receipt['published_sha256']:
            raise ArchiveEvidenceError('File bytes differ from publication', 'archive_digest_mismatch')
        after = os.fstat(stream.fileno())
        named = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (_identity(named) != _identity(after) or not stat.S_ISREG(named.st_mode)
                or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (named.st_size, named.st_mtime_ns, named.st_ctime_ns)):
            raise ArchiveEvidenceError('File changed during verification', 'archive_source_changed')


def verify_delivery_output(output, publication):
    """Check the original name, inode, size and SHA-256 recorded by the publisher."""
    path = validate_delivery_output(output)
    if path.name != publication.get('publication_target'):
        raise ArchiveEvidenceError('Delivery filename differs from publication', 'publication_name_mismatch')
    identity = publication.get('published_identity')
    size = publication.get('file_size')
    if (not isinstance(identity, (list, tuple)) or len(identity) != 2
            or any(type(part) is not int for part in identity) or type(size) is not int or size < 0
            or not valid_publication_sha256(publication.get('published_sha256'))):
        raise ArchiveEvidenceError('Verified publication evidence is unavailable', 'publication_evidence_missing')
    with TaskFiles() as task, task.parent(path.name) as (parent, name):
        _verify_bytes(parent, name, publication)


def _remove_stage(parent, stage, identity, state):
    try:
        current = os.stat(stage, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(current.st_mode) or _identity(current) != identity:
            raise ValueError('Candidate replaced; unknown file retained')
        os.unlink(stage, dir_fd=parent)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        state['cleanup_issues'] = [{'reason': str(exc), 'temporary': stage}]
        return
    state['cleanup_complete'] = True


def publish_output_bytes(path, serialized, *, replace_owned=False):
    """Publish verified bytes atomically and return evidence from the owned candidate."""
    path = validate_delivery_output(path)
    base = active_edit(path) if replace_owned else None
    state = {'output_written': False, 'publication_target': path.name, 'publication_outcome': 'not_attempted',
             'publication_verification': 'not_run', 'cleanup_complete': True}
    stage = f'.xlsx-stage-{secrets.token_hex(12)}.tmp'
    try:
        with TaskFiles() as task, task.parent(path.name) as (parent, name):
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(stage, flags, 0o600, dir_fd=parent), 'wb') as stream:
                identity = _identity(os.fstat(stream.fileno()))
                state['cleanup_complete'] = False
                evidence = {'file_size': len(serialized), 'published_identity': identity,
                            'published_sha256': hashlib.sha256(serialized).hexdigest()}
                try:
                    stream.write(serialized)
                    stream.flush()
                    os.fsync(stream.fileno())
                    _verify_bytes(parent, stage, evidence)
                    state.update(output_written=None, publication_outcome='publication_uncertain')
                    try:
                        if base is None:
                            os.link(stage, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                        else:
                            authorize_stage(base, identity, evidence['published_sha256'])
                            os.replace(stage, name, src_dir_fd=parent, dst_dir_fd=parent)
                    except FileExistsError:
                        state.update(output_written=False, publication_outcome='not_published_existing_name')
                        raise
                    state.update(output_written=True, publication_outcome='published_unverified')
                    try:
                        _verify_bytes(parent, name, evidence)
                    except (OSError, ValueError):
                        state.update(publication_outcome='published_verification_failed', publication_verification='failed')
                        raise
                    state.update(evidence, publication_outcome='published_verified', publication_verification='identity_and_bytes_verified')
                finally:
                    _remove_stage(parent, stage, identity, state)
    except (OSError, ValueError, RuntimeError) as exc:
        exc.publication = state
        raise
    return state


def check_edit_source(filename):
    """Legacy protected input folders remain valid, archive folders are never working copies."""
    parts = Path(filename).parts
    if parts and parts[0].casefold() == 'output':
        raise ValueError('Edit the top-level workspace file, not an archive path')


def validate_cli_paths(arguments):
    """Validate all file arguments of supported write CLIs before reading or writing."""
    inputs = [getattr(arguments, field, None) for field in
              ('input', 'left', 'right', 'spec', 'appearance', 'column_widths', 'query', 'daily')]
    inputs = [validate_input_path(Path(value)) for value in inputs if value is not None]
    for field in ('output', 'xlsx'):
        value = getattr(arguments, field, None)
        if value is not None:
            owned = active_edit(value) is not None
            effective_inputs = [item for item in inputs if not _paths_alias(Path(value), item)] if owned else inputs
            if owned:
                validate_delivery_output(value, protected_inputs=effective_inputs)
            else:
                unused_output(value, effective_inputs)


def _failed_delivery(outputs, reason, **details):
    return {'archive_contract': ARCHIVE_CONTRACT, 'archive_status': 'failed', 'reason_code': reason,
            'requested_count': len(outputs), 'completed_count': 0, 'failed_count': len(outputs),
            'files': [{'output': str(name), 'archive_output': None, 'archive_status': 'failed',
                       'archive_verified': False, 'reason_code': reason} for name in outputs],
            'warnings': [], 'cleanup_complete': True, **details}


def archive_verified_outputs(publications, protected_inputs=()):
    """Archive a verified publication batch with original file identity and digest evidence."""
    outputs = list(publications)
    blockers = []
    for publication in publications.values():
        if publication.get('status') not in _ACCEPTED_WRITES:
            blockers.append('business_result_not_accepted')
        if publication.get('output_written') is not True:
            blockers.append('final_output_not_published')
        if publication.get('publication_verification') != 'identity_and_bytes_verified':
            blockers.append('publication_not_verified')
    attempted = False
    delivery = None
    diagnostic = 'publication_file_verification_failed'
    active_output = None
    if blockers:
        delivery = _failed_delivery(outputs, 'delivery_not_ready', blocking_reasons=list(dict.fromkeys(blockers)))
    try:
        if delivery is None:
            for active_output, publication in publications.items():
                verify_delivery_output(active_output, publication)
            protected = [Path(item) for item in protected_inputs if item is not None]
            for output in outputs:
                if active_edit(output) is not None:
                    protected = [item for item in protected if not _paths_alias(Path(output), item)]
            digests = [item['published_sha256'] for item in publications.values()]
            attempted = True
            diagnostic = 'archive_exception'
            delivery = archive_delivery(outputs, protected, expected_sha256=digests[0] if len(digests) == 1 else digests)
            diagnostic = 'archive_verification_failed'
            for active_output, publication in publications.items():
                verify_delivery_output(active_output, publication)
            for item in delivery['files']:
                if item.get('archive_status') in _SUCCESSFUL_COPIES:
                    active_output = item.get('output')
                    if active_output not in publications or item.get('sha256') != publications[active_output]['published_sha256']:
                        raise ArchiveEvidenceError('Archive copy differs from verified publication', 'archive_target_changed')
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        specific = 'archive_source_missing' if isinstance(exc, FileNotFoundError) else archive_failure_code(exc, diagnostic)
        if delivery is None:
            delivery = _failed_delivery(outputs, 'delivery_verification_failed')
        delivery.update(archive_status='failed', diagnostic_code=specific, diagnostic_output=active_output,
                        completed_count=0, failed_count=len(outputs))
        for item in delivery['files']:
            if item.get('archive_status') in _SUCCESSFUL_COPIES:
                item.update(archive_status='failed', archive_verified=False, same_turn_edit_ready=False,
                            reason_code='delivery_verification_failed')
        delivery['warnings'].append(str(exc))
    digest = publications[outputs[0]].get('published_sha256') if len(outputs) == 1 else None
    delivery.update(archive_receipt(delivery, outputs, attempted=attempted, sha256=digest))
    return delivery


def finish_delivery(result, output, protected_inputs=(), *, publication=None):
    """Record automatic delivery while preserving the producer's business status."""
    publication = result if publication is None else publication
    delivery = archive_verified_outputs({str(output): publication}, protected_inputs)
    fields = archive_receipt(delivery, [str(output)], attempted=delivery['archive_attempted'],
                             sha256=publication.get('published_sha256'))
    if publication.get('publication_verification') != 'identity_and_bytes_verified' or publication.get('output_written') is not True:
        fields['final_deliverables'] = []
    business_complete = publication.get('cleanup_complete') is not False
    result.update(fields, delivery=delivery, business_cleanup_complete=business_complete,
                  cleanup_complete=business_complete and delivery.get('cleanup_complete') is True)
    delivery_flags(result)
    return result


def retry_delivery(result, output, protected_inputs, *, expected_sha256):
    """Archive an already published file using the digest supplied by the public protocol."""
    names = [str(output)]
    try:
        delivery = archive_delivery(names, protected_inputs, expected_sha256=expected_sha256)
    except (OSError, ValueError, RuntimeError) as exc:
        delivery = _failed_delivery(names, 'archive_exception',
                                    diagnostic_code=archive_failure_code(exc, 'archive_exception'),
                                    warnings=[str(exc)], cleanup_complete=None)
    fields = archive_receipt(delivery, names, attempted=True, sha256=expected_sha256)
    delivery.update(fields)
    result.update(fields, delivery=delivery, cleanup_complete=delivery.get('cleanup_complete'))
    return result


def write_failure(exc, output):
    """Preserve the stage, publication and cleanup evidence if the publisher raised."""
    result = {'status': 'failed', 'output_written': False, 'message': str(exc), **getattr(exc, 'receipt', {})}
    publication = getattr(exc, 'publication', None)
    if publication is not None:
        result.update(publication)
        finish_delivery(result, output)
    return result
