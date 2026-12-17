#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""CLI parser and command dispatcher for tll-xlsx (stdlib_xlsx.py & xlsx_cli.py run)."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import struct
import sys
from xml.etree import ElementTree as ET
import zipfile


def _run_write_probe():
    from _artifact_runtime.archive_delivery import environment_check
    from _artifact_runtime.controlled_cleanup import TaskFiles

    try:
        with TaskFiles():
            environment_check()
    except RuntimeError as exc:
        raise ValueError(str(exc)) from exc
    return 'passed'


READ_STDOUT_MAX_BYTES = 32768


def _emit_read_result(result, cache=None):
    """Keep ordinary read stdout as one complete UTF-8 JSON record within 32 KiB."""
    from tl_content_page import encode_compact
    if (result.get('schema_version') in ('xlsx_read_view_v1', 'tl_xlsx_content_page_v1')
            or result.get('error_code') == 'unknown_worksheet'):
        encoded = encode_compact(result)
    else:
        encoded = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if len((encoded + '\n').encode('utf-8')) > READ_STDOUT_MAX_BYTES:
        if cache is not None:
            cache.discard()
        result = {
            'status': 'failed', 'error_code': 'output_view_error', 'output_written': False,
            'message': 'Complete read output exceeds 32768 UTF-8 bytes; use bounded paging or narrow --sheet/--range.',
        }
        encoded = encode_compact(result)
    payload = (encoded + '\n').encode('utf-8')
    stdout_buffer = getattr(sys.stdout, 'buffer', None)
    if stdout_buffer is not None:
        stdout_buffer.write(payload)
        stdout_buffer.flush()
    else:
        sys.stdout.write(payload.decode('utf-8'))
        sys.stdout.flush()
    return result


def _handle_read(args, parser, core, cache):
    from tl_content import extract_csv_content, extract_workbook_content
    from tl_read_cache import workbook_binding
    from tl_content_page import (
        DEFAULT_OUTPUT_BUDGET, DEFAULT_PAGE_SIZE, OutputViewError,
        build_continuation_arguments, project_content_page, project_summary,
    )
    from xlsx_read_view import read_view, snapshot

    if args.max_output_bytes is not None and args.max_output_bytes > DEFAULT_OUTPUT_BUDGET:
        parser.error('--max-output-bytes must be 512..32768 for CLI stdout')

    suffix = Path(args.input).suffix.lower()
    if suffix in ('.wps', '.et', '.ett'):
        raise core.UnsupportedInputError(core.WPS_UNSUPPORTED_MESSAGE)
    if suffix not in ('.xlsx', '.xlsm', '.csv', '.tsv'):
        raise ValueError('Only .xlsx, .xlsm, .csv and .tsv files are supported')

    caching = args.cache or args.cache_token is not None
    if caching and (
        suffix not in ('.xlsx', '.xlsm') or args.all_content or args.summary
        or args.profile == 'full' or args.legacy_view or args.streaming
    ):
        parser.error('Read cache is only available for ordinary native XLSX/XLSM content pages')
    if (args.cache and args.cursor is not None) or (args.cache_token is not None and args.cursor is None):
        parser.error('--cache starts a new read; --cache-token requires --cursor')

    page_opts = any((
        args.sheet is not None, args.cell_range is not None,
        args.page_size is not None, args.cursor is not None,
        args.max_output_chars is not None, args.max_output_bytes is not None,
    ))
    if args.all_content and (args.content_page or args.summary or args.profile == 'full' or args.legacy_view or args.cell_items or page_opts):
        parser.error('--all-content cannot be combined with paging, summary, full profile or legacy view')
    if args.content_page and (args.summary or args.profile == 'full' or args.legacy_view):
        parser.error('--content-page cannot be combined with --summary, --profile full or --legacy-view')
    if args.profile == 'full' and (args.summary or args.visible_only or args.legacy_view or args.cell_items or page_opts):
        parser.error('--profile full is a workbook-wide diagnostic. For --sheet, --range or other view or '
                     'visibility options, remove --profile full to use bounded content output.')
    if args.legacy_view and (args.summary or args.visible_only or args.cell_items):
        parser.error('--legacy-view cannot be combined with --summary, --visible-only or --cell-items')
    preview_rows = getattr(args, 'preview_rows', None)
    if preview_rows is not None and (not args.summary or not 1 <= preview_rows <= 5):
        parser.error('--preview-rows requires --summary and a row count in 1..5; '
                     'example: read input.xlsx --summary --preview-rows 5')
    if args.summary and (args.cell_range is not None or args.cell_items):
        parser.error('--summary cannot be combined with --range or --cell-items')

    if args.profile == 'full':
        if suffix in ('.csv', '.tsv'):
            return core.read_csv(args.input, args.encoding, '\t' if suffix == '.tsv' else ',')
        return core.Workbook.load(args.input).inspect()

    if args.legacy_view:
        if suffix not in ('.xlsx', '.xlsm'):
            raise ValueError('--legacy-view requires native XLSX/XLSM')
        data = snapshot(args.input)
        return read_view(
            core.Workbook.from_bytes(data, args.input), data,
            summary=False, sheet=args.sheet, cell_range=args.cell_range,
            page_size=200 if args.page_size is None else args.page_size,
            cursor=args.cursor,
            max_chars=DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars,
            max_bytes=DEFAULT_OUTPUT_BUDGET if args.max_output_bytes is None else args.max_output_bytes,
        )

    data = snapshot(args.input)
    max_chars = DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars
    max_bytes = DEFAULT_OUTPUT_BUDGET if args.max_output_bytes is None else args.max_output_bytes
    cell_layout = 'cells' if args.cell_items else 'rows'
    summary_args = ['--summary', '--max-output-chars', str(max_chars), '--max-output-bytes', str(max_bytes)]
    if preview_rows is not None:
        summary_args.extend(['--preview-rows', str(preview_rows)])
    if args.sheet is not None:
        summary_args.append('--sheet=' + args.sheet)
    if args.visible_only:
        summary_args.append('--visible-only')
    if suffix in ('.csv', '.tsv'):
        summary_args.extend(['--encoding', args.encoding])

    if suffix in ('.xlsx', '.xlsm') and getattr(args, 'streaming', False):
        from tl_streaming_read import streaming_read_sheet_page, streaming_summary
        try:
            if args.summary:
                return streaming_summary(data, args.input, sheet=args.sheet, cursor=args.cursor,
                                         continuation_args=[*summary_args, '--streaming'], max_chars=max_chars, max_bytes=max_bytes,
                                         preview_rows=preview_rows, visible_only=args.visible_only)
            page_size = DEFAULT_PAGE_SIZE if args.page_size is None else args.page_size
            cont_args = build_continuation_arguments(
                sheet=args.sheet, cell_range=args.cell_range, page_size=page_size,
                max_chars=max_chars, max_bytes=max_bytes, visible_only=args.visible_only,
                cell_layout=cell_layout,
            ) + ['--streaming']
            return streaming_read_sheet_page(
                data, args.input, sheet=args.sheet, cell_range=args.cell_range,
                page_size=page_size, cursor=args.cursor, max_chars=max_chars, max_bytes=max_bytes,
                cell_layout=cell_layout, candidate_visible_only=args.visible_only, continuation_args=cont_args,
            )
        except OutputViewError as exc:
            return {'status': 'failed', 'error_code': 'output_view_error', 'output_written': False, 'message': str(exc)}

    cache_binding = None
    existing = None
    if caching:
        cache_binding = workbook_binding(data, args.input, visible_only=args.visible_only)
        if args.cache_token is not None:
            existing = cache.read(args.cache_token, binding=cache_binding)

    if suffix in ('.csv', '.tsv'):
        if args.visible_only:
            raise ValueError('--visible-only applies only to native XLSX/XLSM workbooks')
        delimiter = '\t' if suffix == '.tsv' else ','
        content = extract_csv_content(
            args.input, encoding=args.encoding, delimiter=delimiter, data=data
        )
        parse_options = {
            'format': content['format'],
            'encoding': args.encoding,
            'delimiter': delimiter,
        }
    else:
        try:
            content = existing[1] if existing else extract_workbook_content(data, args.input, visible_only=args.visible_only)
        except (ValueError, IndexError, KeyError, ET.ParseError, InvalidOperation, OverflowError) as exc:
            # The CLI and imported reader can load the same exception class under different module names.
            if isinstance(exc, core.UnsupportedInputError) or type(exc).__name__ == 'UnsupportedInputError':
                raise
            if (args.summary and 'DTD/entity' not in str(exc) and 'Merged cell area exceeds' not in str(exc)
                    and 'Too many cells' not in str(exc) and 'exceeds cell limit' not in str(exc)):
                from xlsx_scope import recover_directory
                return recover_directory(data, args, summary_args, max_chars, max_bytes)
            if (args.sheet and args.cell_range and not (args.visible_only or caching)
                    and 'DTD/entity' not in str(exc) and 'Merged cell area exceeds' not in str(exc)
                    and 'Too many cells' not in str(exc) and 'exceeds cell limit' not in str(exc)):
                from xlsx_scope import recover_content
                content = recover_content(data, args.input, args.sheet, args.cell_range)
            elif (not (args.visible_only or args.cell_range or args.all_content or caching)
                  and not any(reason in str(exc) for reason in ('DTD/entity', 'exceeds', 'Too many cells', 'limit', 'Unsupported input'))):
                from xlsx_scope import recover_workbook
                content = recover_workbook(data, args.input, args.sheet)
            elif ('Too many cells' not in str(exc) and 'exceeds cell limit' not in str(exc)) or args.all_content:
                raise
            else:
                from tl_streaming_read import streaming_read_sheet_page, streaming_summary
                if args.summary:
                    return streaming_summary(data, args.input, sheet=args.sheet, cursor=args.cursor,
                                             continuation_args=[*summary_args, '--streaming'], max_chars=max_chars, max_bytes=max_bytes,
                                             preview_rows=preview_rows, visible_only=args.visible_only)
                page_size = DEFAULT_PAGE_SIZE if args.page_size is None else args.page_size
                cont_args = build_continuation_arguments(
                    sheet=args.sheet, cell_range=args.cell_range, page_size=page_size,
                    max_chars=max_chars, max_bytes=max_bytes, visible_only=args.visible_only,
                    cell_layout=cell_layout,
                ) + ['--streaming']
                return streaming_read_sheet_page(
                    data, args.input, sheet=args.sheet, cell_range=args.cell_range,
                    page_size=page_size, cursor=args.cursor, max_chars=max_chars, max_bytes=max_bytes,
                    cell_layout=cell_layout, candidate_visible_only=args.visible_only, continuation_args=cont_args,
                )
        parse_options = None

    if args.all_content:
        return content

    try:
        if args.summary:
            return project_summary(content, data, sheet=args.sheet, cursor=args.cursor, continuation_args=summary_args,
                                   max_chars=max_chars, max_bytes=max_bytes, preview_rows=preview_rows)
        page_size = DEFAULT_PAGE_SIZE if args.page_size is None else args.page_size
        cont_args = build_continuation_arguments(
            sheet=args.sheet, cell_range=args.cell_range, page_size=page_size,
            max_chars=max_chars, max_bytes=max_bytes, visible_only=args.visible_only,
            cell_layout=cell_layout,
            encoding=args.encoding if suffix in ('.csv', '.tsv') else None,
        )
        def project(token=None):
            replay = cont_args if token is None else [*cont_args, '--cache-token=' + token]
            return project_content_page(
                content, data, sheet=args.sheet, cell_range=args.cell_range,
                page_size=page_size, cursor=args.cursor,
                max_chars=max_chars, max_bytes=max_bytes,
                visible_only=args.visible_only, cell_layout=cell_layout,
                continuation_args=replay, parse_options=parse_options,
            )
        if existing:
            page = project(args.cache_token)
            if not page.get('has_more'):
                cache.remove(existing[0])
            return page

        page = project()
        if args.cache and page.get('has_more'):
            token = cache.store(cache_binding, content)
            if token is not None:
                try:
                    return project(token)
                except OutputViewError:
                    # The original stateless page still fits the requested budget.
                    cache.discard()
        return page
    except OutputViewError as exc:
        return {'status': 'failed', 'error_code': 'output_view_error', 'output_written': False, 'message': str(exc)}


def _handle_preview(args, parser, cache):
    from tl_read_cache import workbook_binding
    from tl_xlsx_preview_audit import preview_region, project_preview
    from xlsx_read_view import snapshot

    options = dict(sheet=args.sheet, cell_range=args.cell_range, max_rows=args.max_rows)
    data = None
    if args.cache_token is not None:
        if Path(args.input).suffix.lower() not in ('.xlsx', '.xlsm'):
            parser.error('Preview cache reuse requires native XLSX/XLSM')
        data = snapshot(args.input)
        entry = cache.read(args.cache_token, binding=workbook_binding(data, args.input, visible_only=False))
        if entry is not None:
            return project_preview(entry[1], **options)

    if not args.streaming:
        try:
            return preview_region(args.input, data=data, **options)
        except ValueError as exc:
            if 'Too many cells' not in str(exc) and 'exceeds cell limit' not in str(exc):
                raise
    from tl_streaming_read import streaming_preview_region
    return streaming_preview_region(snapshot(args.input) if data is None else data, args.input, **options)


def build_parser(doc):
    parser = argparse.ArgumentParser(description=doc)
    commands = parser.add_subparsers(dest='command', required=True)
    chk = commands.add_parser('check', help='TLL-XLSX runtime, openpyxl/pandas and template self-check')
    chk.add_argument('--write', action='store_true', help='Verify exclusive write/readback/cleanup in ./')

    read = commands.add_parser('read', help='Bounded visible-content pagination (default) or full inspection')
    read.add_argument('input')
    read.add_argument('--encoding', default='utf-8-sig', help='CSV/TSV encoding')
    read.add_argument('--profile', choices=('content', 'full'), default='content')
    read.add_argument('--content-page', action='store_true')
    read.add_argument('--all-content', action='store_true')
    read.add_argument('--visible-only', action='store_true')
    read.add_argument('--cell-items', action='store_true', help='Emit one item per cell instead of compact row records')
    read.add_argument('--legacy-view', action='store_true')
    read.add_argument('--summary', action='store_true')
    read.add_argument('--preview-rows', type=int, help='With --summary, sample the first 1..5 rows from the same read')
    read.add_argument('--streaming', action='store_true', help='Use streaming read_only mode for oversized workbooks')
    read.add_argument('--sheet')
    read.add_argument('--range', dest='cell_range')
    read.add_argument('--page-size', type=int)
    read.add_argument('--cursor')
    read_cache = read.add_mutually_exclusive_group()
    read_cache.add_argument('--cache', action='store_true', help='Opt in to a private task-local parsed snapshot')
    read_cache.add_argument('--cache-token', help='Replay only the cache token from next_arguments')
    release_cache = commands.add_parser('release-cache', help='Remove a validated task-local read snapshot')
    release_cache.add_argument('token')

    read.add_argument('--max-output-chars', type=int)
    read.add_argument('--max-output-bytes', type=int)

    prev = commands.add_parser('preview', help='2D rectangular header/layout preview')
    prev.add_argument('input')
    prev.add_argument('--sheet')
    prev.add_argument('--range', dest='cell_range')
    prev.add_argument('--max-rows', type=int, default=10)
    preview_source = prev.add_mutually_exclusive_group()
    preview_source.add_argument('--streaming', action='store_true', help='Force streaming read_only preview')
    preview_source.add_argument('--cache-token', help='Reuse an ordinary unfiltered read snapshot without consuming it')

    bsum = commands.add_parser('batch-summary', help='Summarize 1..16 spreadsheet files in one bounded call')
    bsum.add_argument('inputs', nargs='+')
    bsum.add_argument('--encoding', default='utf-8-sig')
    bsum.add_argument('--max-output-chars', type=int)
    bsum.add_argument('--max-output-bytes', type=int)

    pprof = commands.add_parser('pandas-profile', help='Bounded pandas/openpyxl structure and quality profile')
    pprof.add_argument('input')
    pprof.add_argument('--sheet')
    pprof.add_argument('--encoding', default='utf-8-sig')
    pprof.add_argument('--preview-rows', type=int, default=5)

    faudit = commands.add_parser('audit-formulas', help='Static read-only audit of formulas, error cells and names')
    faudit.add_argument('input')
    faudit.add_argument('--sheet')

    layout = commands.add_parser('check-layout', help='Read-only structural layout checks using JSON expectations on stdin')
    layout.add_argument('input')
    layout.add_argument('--sheet', required=True)

    for name in ('create', 'edit', 'calculate'):
        sub = commands.add_parser(name)
        if name != 'create':
            sub.add_argument('input')
            sub.add_argument('--expected-input-sha256', help='Require the input digest from the previous write receipt')
        if name != 'calculate':
            sub.add_argument('spec', help='JSON sheet/cell specification')
        sub.add_argument('output')
        if name in ('create', 'edit'):
            from xlsx_content_guard import add_options
            add_options(sub)
        if name == 'create':
            sub.add_argument('--appearance', help='Default or readable appearance JSON; new workbooks only')
            sub.add_argument('--column-widths', help='Per-sheet column width JSON for the default report layout')
            sub.add_argument('--values-only', action='store_true')
        if name == 'edit':
            sub.add_argument('--continue-current', action='store_true',
                             help='Require the exact current-turn working file and previous publication digest')
            sub.add_argument('--allow-shared-formulas', action='store_true',
                             help='Allow editing plain cells on sheets that contain untouched shared/array formulas')
            sub.add_argument('--preserve-caches', action='store_true',
                             help='Edit ordinary cells without recalculating formulas or replacing saved formula values')
        sub.add_argument('--ai-notice', action='store_true',
                         help='Append a visible AI notice worksheet to the published workbook')
        sub.add_argument('--ai-notice-cell', nargs=2, metavar=('SHEET', 'CELL'),
                         help='Write the AI notice into an empty cell on a visible sheet; implies --ai-notice')
        sub.add_argument('--verbose', action='store_true', help='Emit full diagnostics and uncompacted write receipt')
    wf = commands.add_parser('workflow', help='Multi-source inspect, names, plan, and template apply')
    wf.add_argument('workflow_args', nargs=argparse.REMAINDER, help='Subcommand (inspect|names|plan|apply) and options')
    return parser


def run_cli(core, *, formal_delivery=False):
    parser = build_parser(core.__doc__)
    args = parser.parse_args()
    args.strict_delivery = formal_delivery
    if args.command == 'workflow':
        from xlsx_workflow import main as workflow_main
        return workflow_main(args.workflow_args, formal_delivery=formal_delivery)
    from tl_read_cache import ReadCache
    cache = ReadCache()
    try:
        return _run_cli(core, args, parser, cache, formal_delivery=formal_delivery)
    finally:
        cache.close()


def _run_cli(core, args, parser, cache, *, formal_delivery=False):
    try:
        if formal_delivery and args.command in ('create', 'edit', 'calculate'):
            from xlsx_ai_notice import require_delivery_notice
            require_delivery_notice(args.output, args.ai_notice or args.ai_notice_cell)
        if args.command in ('edit', 'calculate'):
            from _artifact_runtime.archive_delivery import edit_destination, editing
            from xlsx_delivery import check_edit_source
            check_edit_source(args.input)
            if getattr(args, 'continue_current', False):
                if args.input != args.output or not args.expected_input_sha256:
                    raise ValueError('Continuation requires the same input/output and prior publication SHA-256')
                # editing() under the directory lock rejects an unowned or stale source.
            else:
                args.output = edit_destination(args.input, args.output)
            with editing(args.input, args.output, args.expected_input_sha256):
                return _run_validated(core, args, parser, cache)
        return _run_validated(core, args, parser, cache)
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({'status': 'failed', 'output_written': False, 'message': str(exc)}), flush=True)
        return 1


def _run_validated(core, args, parser, cache):
    from xlsx_delivery import compact_issues, compact_write_receipt, finish_delivery, is_written_partial_edit, validate_cli_paths
    from tl_read_cache import CacheError
    from xlsx_read_view import WorksheetSelectionError
    try:
        validate_cli_paths(args)
        if args.command == 'check':
            from tl_pandas_tabular import check_tl_dependencies
            dep_info = check_tl_dependencies()
            book = core.Workbook.create({'sheets': [{'name': 'Check', 'cells': {
                'A1': {'value': Decimal('0.1')}, 'A2': {'value': Decimal('0.2')},
                'B1': {'formula': 'SUMIF(A1:A2,">0")'},
                'B2': {'formula': 'COUNTIFS(A1:A2,">0")'},
                'B3': {'formula': 'SUMIFS(A1:A2,A1:A2,">0")'},
                'C1': {'formula': 'SUMPRODUCT(A1:A2,A1:A2)'},
                'D1': {'formula': 'ROUND(1.005,2)'}, 'D2': {'formula': 'IF(TRUE,"",0)'},
            }}]})
            calc = book.calculate()
            expected = {'B1': Decimal('0.3'), 'B2': Decimal(2), 'B3': Decimal('0.3'),
                        'C1': Decimal('0.05'), 'D1': Decimal('1.01'), 'D2': ''}
            if (calc['calculated_count'] != len(expected) or calc['issues']
                    or any(book.cells['Check'][ref]['value'] != value for ref, value in expected.items())):
                raise ValueError('Calculation self-check failed')
            write_status = _run_write_probe() if args.write else 'not_run'
            result = {
                'status': 'ready',
                'python': dep_info['python'],
                'expat': dep_info['expat'],
                'dependencies': dep_info['dependencies'],
                'minimum_compatible': dep_info['minimum_compatible'],
                'content_pagination': 'tl_xlsx_content_page_v1',
                'check_kind': 'environment',
                'artifact_validation': 'not_run',
                'task_write_check': write_status,
            }
        elif args.command == 'read':
            result = _handle_read(args, parser, core, cache)
        elif args.command == 'release-cache':
            entry = cache.read(args.token, content_required=False)
            removed = entry is not None and cache.remove(entry[0])
            result = {'status': 'released' if removed else 'already_absent'}
        elif args.command == 'batch-summary':
            from xlsx_delivery import validate_input_path
            from tl_content_page import DEFAULT_OUTPUT_BUDGET, OutputViewError
            from tl_streaming_read import batch_summarize_files
            for item in args.inputs:
                validate_input_path(Path(item))
            max_chars = DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars
            max_bytes = DEFAULT_OUTPUT_BUDGET if args.max_output_bytes is None else args.max_output_bytes
            try:
                result = batch_summarize_files(
                    args.inputs, encoding=args.encoding, max_chars=max_chars, max_bytes=max_bytes
                )
            except OutputViewError as exc:
                result = {'status': 'failed', 'error_code': 'output_view_error',
                          'output_written': False, 'message': str(exc)}
        elif args.command == 'preview':
            result = _handle_preview(args, parser, cache)
        elif args.command == 'pandas-profile':
            from tl_pandas_tabular import PandasProfileUnavailable, profile_table
            try:
                result = profile_table(args.input, sheet=args.sheet, encoding=args.encoding, preview_rows=args.preview_rows)
            except PandasProfileUnavailable as exc:
                result = {'status': 'failed', 'error_code': 'pandas_profile_unavailable', 'output_written': False, 'message': str(exc)}
        elif args.command == 'audit-formulas':
            from tl_xlsx_preview_audit import audit_formulas
            result = audit_formulas(args.input, sheet=args.sheet)
        elif args.command == 'check-layout':
            from tl_layout_check import check_layout
            from xlsx_read_view import snapshot
            raw = sys.stdin.buffer.read(16385)
            if len(raw) > 16384:
                raise ValueError('Layout expectation JSON exceeds 16 KiB')
            expectations = core.parse_spec(raw.decode('utf-8-sig'))
            data = snapshot(args.input)
            book = core.Workbook.from_bytes(data, args.input)
            if args.sheet not in book.sheets:
                raise WorksheetSelectionError(args.sheet, book.sheets)
            result = check_layout(book, args.sheet, expectations)
            result['source_sha256'] = hashlib.sha256(data).hexdigest()
        else:
            from xlsx_ai_notice import normalize_options, require_xlsx_output
            notice_options = normalize_options(args.ai_notice, args.ai_notice_cell)
            require_xlsx_output(args.output, notice_options)
            spec_data = core.read_spec(args.spec) if args.command in ('create', 'edit') else None
            appearance = core.read_spec(args.appearance, max_bytes=65536) if args.command == 'create' and args.appearance else None
            if args.command == 'create':
                widths = core.read_spec(args.column_widths, max_bytes=65536) if args.column_widths else None
                if args.column_widths and not isinstance(widths, dict):
                    raise ValueError('column_widths must be a JSON object')
                book = core.Workbook.create(spec_data, appearance=appearance, column_widths=widths)
            elif args.input == args.output:
                from _artifact_runtime.archive_delivery import active_edit
                from xlsx_read_view import snapshot
                source_bytes = snapshot(args.input)
                if hashlib.sha256(source_bytes).hexdigest() != active_edit(args.input)[1]:
                    raise ValueError('Edit conflict: workbook changed during input read')
                book = core.Workbook.from_bytes(source_bytes, args.input)
            else:
                book = core.Workbook.load(args.input)
            from xlsx_content_guard import options
            book.content_policy = options(args)
            book.continuing_delivery = bool(getattr(args, 'continue_current', False))
            if args.command == 'create' and book.content_policy.get('allow_clear'):
                raise ValueError('--allow-clear requires an edit')
            preserve_caches = args.command == 'edit' and args.preserve_caches
            preserve_special_caches = args.command == 'edit' and args.allow_shared_formulas
            sort_check = None
            if args.command == 'edit' and isinstance(spec_data, dict) and spec_data.keys() & {'sort_rows', 'select_rows'}:
                from xlsx_sort import sort_workbook
                if not args.input.lower().endswith('.xlsx'):
                    raise ValueError('Sort requires an existing .xlsx workbook')
                if len(spec_data) != 1 or preserve_caches or preserve_special_caches:
                    raise ValueError('Use sort_rows or select_rows alone with full recalculation')
                select = 'select_rows' in spec_data
                sort_check = sort_workbook(book, spec_data['select_rows' if select else 'sort_rows'], select=select)
                book.format_rows = (sort_check.sheet, sort_check.mapping)
            elif args.command == 'edit':
                book.extend_columns = True
                book.patch(spec_data, allow_shared_formulas=preserve_special_caches, preserve_caches=preserve_caches)
            if preserve_caches:
                result = {'status': 'edited', 'calculation_status': 'not_run',
                          'retained_unverified_formula_cache_count': sum(
                              cell['cache_status'] == 'unverified' for cells in book.cells.values() for cell in cells.values())}
            else:
                result = book.calculate(values_only=getattr(args, 'values_only', False),
                                        preserve_special_caches=preserve_special_caches)
            if args.command in ('create', 'edit') and getattr(book, 'input_warnings', None):
                result['input_warnings'] = book.input_warnings
            if getattr(book, 'appearance_report', None) is not None:
                result['appearance'] = book.appearance_report
            if sort_check and result['status'] != 'calculated_subset':
                raise ValueError('Sort requires successful formula recalculation after moving rows')
            if result['status'] != 'failed':
                result['sha256'] = book._save_for_delivery(
                    args.output, ai_notice=args.ai_notice, ai_notice_cell=args.ai_notice_cell, verify_content=sort_check)
                if sort_check:
                    result.update(business_content_verified=True, content_summary=sort_check.summary)
                result.update(book.publication)
                if getattr(book, 'ai_notice_result', None) is not None:
                    result['ai_notice'] = book.ai_notice_result
                result['output'] = args.output
                if (preserve_special_caches and result['status'] == 'incomplete'
                        and result['issues'] and all(issue['code'] == 'unsupported'
                        and issue['message'] == core.SPECIAL_FORMULA_NOT_EVALUATED for issue in result['issues'])):
                    result.update(status='partial', retained_special_formulas_unverified=True)
        if args.command in ('create', 'edit', 'calculate') and result.get('issues') and not getattr(args, 'verbose', False):
            sampled, summary, omitted = compact_issues(result['issues'])
            result['issues_summary'] = summary
            if omitted > 0:
                result['issues'] = sampled
                result['omitted_count'] = omitted
        if args.command in ('create', 'edit', 'calculate'):
            finish_delivery(result, args.output, [getattr(args, field, None) for field in
                                                  ('input', 'spec', 'appearance', 'column_widths')])
        if args.command == 'read':
            result = _emit_read_result(result, cache=cache)
        elif args.command in ('preview', 'batch-summary', 'pandas-profile', 'audit-formulas', 'check-layout'):
            from tl_content_page import encode_compact
            print(encode_compact(result), flush=True)
        else:
            if (args.command in ('create', 'edit', 'calculate')
                    and not getattr(args, 'verbose', False)
                    and result.get('output_written') is True
                    and result.get('cleanup_complete') is True
                    and result.get('publication_outcome') == 'published_verified'
                    and (result.get('status') in ('calculated_subset', 'edited', 'incomplete') or is_written_partial_edit(result))):
                print(json.dumps(compact_write_receipt(result), ensure_ascii=False, separators=(',', ':')), flush=True)
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
        # stdout accepted the continuation token; the caller now owns it.
        cache.handoff()
        status = result.get('status')
        if status in ('failed', 'errors_found'):
            return 1
        if status == 'incomplete':
            return 2
        if status == 'partial' or result.get('business_cleanup_complete') is False:
            return 3
        if args.strict_delivery and args.command in ('create', 'edit', 'calculate') and not result.get('delivery_complete'):
            return 4
        return 0
    except WorksheetSelectionError as exc:
        if args.command == 'read':
            _emit_read_result(exc.receipt(max_chars=min(4096, args.max_output_chars or 4096),
                                          max_bytes=min(4096, args.max_output_bytes or 4096)), cache=cache)
        else:
            from tl_content_page import encode_compact
            print(encode_compact(exc.receipt()), flush=True)
        return 1
    except CacheError as exc:
        print(json.dumps({'status': 'failed', 'error_code': 'read_cache_error', 'message': str(exc)}), flush=True)
        return 1
    except core.UnsupportedInputError as exc:
        result = {'status': 'unsupported', 'output_written': False, 'message': str(exc)}
        if args.command == 'check':
            result.update(check_kind='environment', artifact_validation='not_run')
        if args.command == 'read':
            _emit_read_result(result, cache=cache)
        else:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        return 1
    except (ValueError, csv.Error, LookupError, OSError, struct.error, OverflowError, InvalidOperation, zipfile.BadZipFile, ET.ParseError) as exc:
        status = 'unsupported' if type(exc).__name__ == 'UnsupportedInputError' else 'failed'
        result = {'status': status, 'output_written': False, 'message': str(exc)}
        result.update(getattr(exc, 'receipt', {}))
        publication = getattr(exc, 'publication', None)
        if publication is not None and args.command in ('create', 'edit', 'calculate'):
            result.update(publication)
            finish_delivery(result, args.output)
        if args.command == 'check':
            result.update(check_kind='environment', artifact_validation='not_run')
        if args.command == 'read':
            _emit_read_result(result, cache=cache)
        else:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        return 1
