"""Stable CLI failure categories and replayable read continuations.

Continuation values are argument data, never shell syntax. Replay against the
same validated caller-supplied task-relative input.
"""

import argparse
import errno
import json
from zipfile import BadZipFile


MAX_SPEC = 16 * 1024 * 1024
CAPABILITIES = ['read-docx', 'read-dotx', 'source-bound-pages', 'create-docx', 'edit-docx', 'validate', 'archive',
                'threaded-comments', 'official-signature', 'nested-section-page', 'classic-comment-add',
                'modern-thread-status', 'named-list-start', 'versioned-output', 'resume-cleanup', 'pagination-audit',
                'raw-ooxml', 'revision-views', 'report-export', 'table-header-mapping', 'template-replacement',
                'native-role-styles', 'parse-cache', 'tracked-text-replacement', 'part-bundle-roundtrip', 'layout-audit',
                'lossless-record-fragments', 'content-first-read', 'default-content-read', 'full-record-read',
                'visible-content-v2', 'stored-chart-annotations', 'creation-content-verification',
                'format-run-preservation-guard', 'cache-output-handoff', 'addressed-cell-run-edit',
                'addressed-header-footer-run-edit', 'structured-errors', 'complete-read-continuation',
                'external-format-check', 'guarded-merged-cell-origin-edit', 'bounded-resource-screening',
                'edit-paragraph-postcondition', 'create-draft', 'tables-only-read', 'table-rows-v2', 'fill-table-by-key',
                'batch-template-row-insert', 'merged-header-row-insert']


class ContractError(ValueError):
    """A failure classified at its actual validation boundary."""

    def __init__(self, code, message, next_action, *, retryable=False, details=None):
        super().__init__(message)
        self.code = code
        self.next_action = next_action
        self.retryable = retryable
        self.details = details


class EditGuardMismatch(ValueError):
    """An exact edit precondition failed without copying document text into diagnostics."""

    def __init__(self, field, message='Edit target no longer matches its expected value'):
        super().__init__(message)
        self.field = field


EDIT_OPERATION_TYPES = frozenset({
    'add_comment', 'delete_comment', 'delete_row', 'fill_table_by_key', 'format_cell_run', 'format_run',
    'format_story_run', 'insert_paragraph', 'insert_row', 'merge_runs', 'replace_cell_run_text',
    'replace_cell_text', 'replace_image', 'replace_run_text', 'replace_story_run_text',
    'tracked_replace_run', 'update_comment',
})
EDIT_GUARD_FIELDS = frozenset({'expected_text', 'expected_run_text', 'expected_paragraph_after', 'expected_sha256'})


class UsageError(SystemExit):
    """Preserve parser callers' SystemExit contract without echoing input."""

    def __init__(self, message='Invalid command arguments.', *, action='check_help'):
        super().__init__(2)
        self.message = message
        self.action = action


class ContractParser(argparse.ArgumentParser):
    """Keep help unchanged, but do not print arbitrary invalid argument values."""

    def error(self, message):
        raise UsageError()


def draft_arguments(actions):
    """Register the CLI steps for a managed long create specification."""
    draft = actions.add_parser('draft', help='prepare a long create specification across multiple calls')
    steps = draft.add_subparsers(dest='draft_action', required=True)
    for operation in ('start', 'append', 'discard'):
        command = steps.add_parser(operation)
        command.add_argument('draft_id')
        if operation == 'append':
            command.add_argument('offset', type=int)


def table_read_arguments(reader):
    """Register the dedicated bounded body-table read selector."""
    reader.add_argument('--tables-only', action='store_true', help='read all physical rows of top-level body tables with bounded pagination')
    reader.add_argument('--table-index', type=int, help='select a zero-based top-level body table with --tables-only')


def validate_table_read_arguments(args, parser):
    """Keep the table-only selector separate from existing read views."""
    if args.table_index is not None and (not args.tables_only or args.table_index < 0):
        parser.error('--table-index requires --tables-only and a nonnegative index')
    if args.tables_only and any((args.report, args.compact_json, args.tables, args.table_header, args.summary,
                                 args.headings, args.paragraph_range, args.section, args.content, args.full,
                                 args.details, args.format != 'json', args.all_content)):
        parser.error('--tables-only cannot be combined with another explicit read view')


def failure(exc, action):
    """Return bounded diagnostics without exposing filesystem exception paths.

    retryable means a corrected request/environment may be retried as directed,
    not that a write may be automatically repeated. Unknown errors fail closed.
    """
    if isinstance(exc, ContractError):
        code, message, retryable, next_action = exc.code, str(exc), exc.retryable, exc.next_action
    elif isinstance(exc, UsageError):
        code, message, retryable, next_action = ('invalid_arguments', exc.message, False, {'action': exc.action})
    elif isinstance(exc, ImportError):
        code, message, retryable, next_action = ('dependency_unavailable', 'A required component is unavailable.', False,
                                                {'action': 'repair_environment'})
    elif isinstance(exc, FileNotFoundError):
        code, message, retryable, next_action = ('input_unavailable', 'A required task file is unavailable.', False,
                                                {'action': 'verify_task_input'})
    elif isinstance(exc, PermissionError):
        code, message, retryable, next_action = ('access_denied', 'Required file access was denied.', False,
                                                {'action': 'verify_access'})
    elif isinstance(exc, BadZipFile):
        code, message, retryable, next_action = ('invalid_package', 'The input package is invalid.', False,
                                                {'action': 'verify_task_input'})
    elif isinstance(exc, OSError):
        transient_read = action == 'read' and exc.errno in (errno.EAGAIN, errno.EINTR, errno.EBUSY)
        code, message, retryable, next_action = ('io_error', 'A filesystem operation failed.', transient_read,
                                                {'action': 'retry_read' if transient_read else 'inspect_operation_state'})
    elif isinstance(exc, (ValueError, TypeError, KeyError, IndexError, SyntaxError, OverflowError)):
        code, message, retryable, next_action = ('invalid_input', str(exc), False,
                                                {'action': 'review_input'})
    else:
        code, message, retryable, next_action = ('operation_failed', 'The operation could not be completed.', False,
                                                {'action': 'inspect_operation_state'})
    safe_message = message.encode('utf-8', errors='replace').decode('utf-8')
    result = {'status': 'error', 'action': action, 'error': safe_message, 'error_code': code,
              'retryable': retryable, 'next_action': next_action}
    details = getattr(exc, 'details', None)
    if isinstance(details, dict):
        operation_index = details.get('operation_index')
        operation_type = details.get('operation_type')
        failed_field = details.get('failed_field')
        if (type(operation_index) is int and operation_index > 0
                and isinstance(operation_type, str) and operation_type in EDIT_OPERATION_TYPES
                and isinstance(failed_field, str) and failed_field in EDIT_GUARD_FIELDS):
            result.update(operation_index=operation_index, operation_type=operation_type, failed_field=failed_field)
    if safe_message != message:
        result['error_encoding_replaced'] = True
    # Failures remain valid JSON even at the minimum supported read budget.
    # Preserve ordinary diagnostics but explicitly mark oversized text.
    while len((json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')) > 512:
        result['error'] = result['error'][:len(result['error']) // 2]
        result['error_truncated'] = True
    return result


def read_continuation(args, budget, cache=None):
    """Capture all effective read flags without output/publication effects."""
    flags = [f'--max-output-bytes={budget}'] if budget is not None else []
    for name in ('format', 'revisions', 'section', 'section_occurrence', 'paragraph_range', 'tables', 'table_index'):
        value = getattr(args, name, None)
        if value is not None and not (name == 'format' and value == 'json'):
            flags.append(f"--{name.replace('_', '-')}={value}")
    if getattr(args, 'include_related', None) is not None:
        flags.append('--include-related' if args.include_related else '--body-only')
    for name in ('content', 'full', 'details', 'headings', 'summary', 'report', 'compact_json',
                 'fragment_records', 'tables_only'):
        if getattr(args, name, False):
            flags.append('--' + name.replace('_', '-'))
    for name in ('xml_part', 'table_header'):
        flags.extend(f"--{name.replace('_', '-')}={value}" for value in (getattr(args, name, None) or ()))
    if cache is not None and 'token' in cache:
        flags.append(f"--cache-token={cache['token']}")
    return flags
