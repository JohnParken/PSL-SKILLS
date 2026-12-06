"""Additive CLI delivery metadata; never change primary success or calculation status."""
from collections import defaultdict
import hashlib
import os
from pathlib import Path
import secrets
import stat
from _artifact_runtime.archive_delivery import (
    active_edit, authorize_stage, archive_delivery, archive_failure_code, archive_receipt, archive_user_message,
    archive_user_notice, valid_publication_sha256,
    validate_input_path, validate_output_path, validate_delivery_output,
)
from _artifact_runtime.artifact_files import _paths_alias

MAX_DIAGNOSTIC_SAMPLES = 12
_MISSING_QUESTION_ID_WARNING = 'Current host questionId is unavailable or invalid; archive not performed'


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


def compact_write_receipt(result):
    """Return a concise receipt for clean writes and safely completed partial writes."""
    delivery = result.get('delivery') if isinstance(result.get('delivery'), dict) else {}
    files = delivery.get('files') or []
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
    notice = result.get('ai_notice')
    if (isinstance(notice, dict) and notice.get('status') == 'applied'
            and isinstance(notice.get('sheet'), str) and isinstance(notice.get('cell'), str)):
        receipt['ai_notice'] = {'status': notice['status'], 'sheet': notice['sheet'], 'cell': notice['cell']}
    receipt.update(archive_receipt(
        delivery, outputs, attempted=attempted,
        sha256=published_sha256 if len(outputs) == 1 else None))
    if valid_publication_sha256(published_sha256) and 'sha256' not in receipt:
        receipt['sha256'] = published_sha256
    cleanup = result.get('cleanup')
    if isinstance(cleanup, dict) and isinstance(cleanup.get('cleanup_complete'), bool):
        receipt['cleanup_complete'] = cleanup['cleanup_complete']
    elif isinstance(result.get('cleanup_complete'), bool):
        receipt['cleanup_complete'] = result['cleanup_complete']
    elif isinstance(delivery.get('cleanup_complete'), bool):
        receipt['cleanup_complete'] = delivery['cleanup_complete']
    else:
        receipt['cleanup_complete'] = None
    residuals = delivery.get('temporary_residuals')
    if residuals:
        receipt['archive_temp_residual_count'] = len(residuals)
        receipt['cleanup_complete'] = False
    if result.get('input_warnings'):
        receipt['input_warnings'] = result['input_warnings']
    for key in ('reason_code', 'fallback_reason'):
        if delivery.get(key):
            receipt[key] = delivery[key]
    failures = [{'output': item.get('output') or result.get('output'),
                 'reason_code': item.get('reason_code') or item.get('error_code')}
                for item in files if item.get('archive_status') == 'failed']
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


def publish_output_bytes(path: Path, serialized: bytes, *, same_turn_identity: tuple[int, int] | None = None) -> None:
    """Publish serialized bytes exclusively, or atomically replace a verified same-turn output."""
    path = Path(path)
    if same_turn_identity is None:
        created = False
        try:
            with path.open("xb") as output:
                created = True
                output.write(serialized)
        except BaseException:
            if created:
                path.unlink(missing_ok=True)
            raise
        return
    if not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Safe same-turn replacement requires O_NOFOLLOW")
    stage = path.with_name(f".xlsx-stage-{secrets.token_hex(12)}.tmp")
    descriptor = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    tmp_info = os.fstat(descriptor)
    tmp_id = (tmp_info.st_dev, tmp_info.st_ino)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        current_stage = stage.lstat()
        if (current_stage.st_dev, current_stage.st_ino) != tmp_id or not stat.S_ISREG(current_stage.st_mode):
            raise ValueError("Staged output identity changed before replacement")
        try:
            existing = path.lstat()
        except FileNotFoundError as exc:
            raise ValueError("Output disappeared before same-turn replacement") from exc
        if not stat.S_ISREG(existing.st_mode) or (existing.st_dev, existing.st_ino) != same_turn_identity:
            raise ValueError("Output changed before same-turn replacement")
        authorize_stage(active_edit(path), tmp_id, hashlib.sha256(serialized).hexdigest())
        os.replace(stage, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            rem = stage.lstat()
            if (rem.st_dev, rem.st_ino) == tmp_id:
                stage.unlink()
        except OSError:
            pass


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
            output = validate_delivery_output(value, protected_inputs=effective_inputs)
            if output.exists() and not owned:
                raise ValueError('Output already exists; choose a new filename')


def finish_delivery(result, output, protected_inputs=(), *, expected_sha256=None):
    """Archive the exact published bytes; never reconstruct publication identity from disk."""
    try:
        protected = [Path(p) for p in protected_inputs if p is not None]
        out_path = Path(output)
        if active_edit(out_path) is not None:
            protected = [p for p in protected if not _paths_alias(out_path, p)]
        if expected_sha256 is None:
            expected_sha256 = result.get('sha256')
        delivery = archive_delivery([output], protected, expected_sha256=expected_sha256)
    except Exception as exc:
        delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                    'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                    'reason_code': 'archive_exception', 'diagnostic_code': archive_failure_code(exc, 'archive_exception'),
                    'files': [], 'warnings': [str(exc)]}
        delivery['archive_message'] = archive_user_message(delivery)
        delivery['archive_user_notice'] = archive_user_notice(delivery)
    result['delivery'] = delivery
    if not valid_publication_sha256(expected_sha256):
        result.pop('sha256', None)
    result.update(archive_receipt(
        delivery, [str(output)], attempted=True,
        sha256=expected_sha256 if valid_publication_sha256(expected_sha256) else None))
    result['cleanup_complete'] = delivery.get('cleanup_complete')
    if delivery.get('temporary_residuals'):
        result['cleanup_complete'] = False
    return result
