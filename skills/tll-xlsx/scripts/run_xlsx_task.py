"""Run allowlisted XLSX file-producing CLIs with pre-registered stdin JSON configs."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from io import StringIO
import json
import os
from pathlib import Path
import re
import runpy
import sys
import secrets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _artifact_runtime.controlled_cleanup import TaskFiles, plan_cleanup, seal_cleanup, cleanup_task, finalize_failed_cleanup, _unique_object, _normalize_protected_path
from _artifact_runtime.archive_delivery import edit_destination, validate_output_path, validate_delivery_output
from xlsx_delivery import check_edit_source, compact_issues, compact_write_receipt, is_written_partial_edit, unused_output
from xlsx_ai_notice import (RUNNER_OPTIONS_ENV, RUNNER_TARGET_ENV, normalize_options,
                            require_delivery_notice, require_xlsx_output, verify_file_notice)

SCRIPTS = {'stdlib_xlsx.py', 'xlsx_tabular.py', 'xlsx_result_export.py', 'xlsx_management.py',
           'xlsx_dashboard.py', 'xlsx_deposits.py', 'xlsx_deposit_structure.py',
           'xlsx_customers.py', 'xlsx_reconcile.py', 'xlsx_management_policy.py',
           'xlsx_workflow.py'}
NOTICE_CAPABLE_SCRIPTS = {
    'stdlib_xlsx.py', 'xlsx_tabular.py', 'xlsx_result_export.py', 'xlsx_management.py',
    'xlsx_dashboard.py', 'xlsx_deposits.py', 'xlsx_deposit_structure.py',
    'xlsx_customers.py', 'xlsx_reconcile.py', 'xlsx_management_policy.py',
    'xlsx_workflow.py',
}
MAX_SPEC_BYTES = 2 * 1024 * 1024


def _stream_evidence(value, *, structured=False):
    """Do not echo arbitrary child diagnostics, which may contain task data or secrets."""
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    value = value or ''
    return {'text': '' if not value else None, 'original_characters': len(value),
            'omitted': bool(value), 'truncated': False,
            'reason': 'structured_result_returned' if structured else 'sensitive_child_output'}


def _run_child(script, arguments, *, output=None, notice_options=None):
    """Preserve process outcome and explicit stream evidence without raw log leakage."""
    invocation = secrets.token_hex(16)
    environment = {RUNNER_OPTIONS_ENV: None, RUNNER_TARGET_ENV: None}
    if notice_options is not None:
        if output is None:
            raise ValueError('AI notice runner context requires the final output path')
        environment[RUNNER_OPTIONS_ENV] = json.dumps(notice_options, ensure_ascii=False, separators=(',', ':'))
        environment[RUNNER_TARGET_ENV] = str(Path(output).resolve(strict=False))
    try:
        returncode, stdout, stderr = _invoke_entry(Path(__file__).with_name(script), arguments, environment)
    except (OSError, ImportError):
        return 1, {'status': 'failed', 'task_status': 'recovery_pending',
                   'error_code': 'child_not_started', 'child_execution': {
                       'invocation_id': invocation, 'state': 'not_started', 'exit_code': None,
                       'stdout': _stream_evidence(None), 'stderr': _stream_evidence(None)}}
    valid = False
    try:
        result = json.loads(stdout)
        valid = isinstance(result, dict)
    except (ValueError, RecursionError):
        result = None
    if not valid:
        result = {'status': 'failed', 'task_status': 'recovery_pending',
                  'error_code': 'child_argument_error' if returncode == 2 and 'usage:' in stderr
                  else 'child_invalid_result'}
    result['child_execution'] = {
        'invocation_id': invocation, 'state': 'exited', 'exit_code': returncode, 'signal': None,
        'stdout': _stream_evidence(stdout, structured=valid),
        'stderr': _stream_evidence(stderr)}
    code = returncode or (0 if valid else 1)
    if notice_options is not None and result.get('output_written') is True:
        try:
            result['ai_notice'] = verify_file_notice(output, notice_options)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            result.update(status='failed', output_written=False, output_may_exist=Path(output).exists(),
                          error_code='ai_notice_verification_failed',
                          message='The published workbook is missing the requested AI notice')
            code = code or 1
    return code, result


def _invoke_entry(entry, arguments, environment):
    """Run an allowlisted local CLI and restore caller state even on SystemExit."""
    argv, search_path = sys.argv, sys.path[:]
    saved_env = {name: os.environ.get(name) for name in environment}
    stdout, stderr = StringIO(), StringIO()
    try:
        for name, value in environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        sys.argv = [str(entry), *arguments]
        code = 0
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_path(str(entry), run_name='__main__')
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
                if exc.code is not None and not isinstance(exc.code, int):
                    print(exc.code, file=sys.stderr)
            except Exception:
                # Preserve a failed producer receipt without exposing local traces.
                code = 1
                print('Producer failed', file=sys.stderr)
    finally:
        sys.argv = argv
        sys.path[:] = search_path
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    return code % 256, stdout.getvalue(), stderr.getvalue()


def output_argument_index(script, arguments):
    if script == 'stdlib_xlsx.py':
        positions = {'create': 2, 'edit': 3, 'calculate': 2}
        if not arguments or arguments[0] not in positions:
            raise ValueError('Only create/edit/calculate are task writes')
        return positions[arguments[0]]
    if script == 'xlsx_tabular.py':
        if not arguments or arguments[0] not in ('import', 'export'):
            raise ValueError('Only import/export are task writes')
        return 2
    if script == 'xlsx_result_export.py':
        return 1
    flag = '--output' if script == 'xlsx_workflow.py' else '--xlsx'
    aliases = [item for item in arguments if item.startswith('--')
               and flag.startswith(item.split('=', 1)[0]) and item not in (flag, '--')]
    if arguments.count(flag) != 1 or aliases:
        raise ValueError(f'Task requires exactly one unabbreviated {flag} output')
    return arguments.index(flag) + 1


def audit_argument(script, arguments):
    if script != 'xlsx_workflow.py':
        return None
    if any(item.startswith('--au') and item != '--audit' for item in arguments):
        raise ValueError('Use the exact --audit flag for workflow audit output')
    if arguments.count('--audit') > 1:
        raise ValueError('Workflow apply task requires exactly one --audit')
    if not arguments.count('--audit'):
        return None
    index = arguments.index('--audit') + 1
    if index >= len(arguments):
        raise ValueError('Missing --audit filename')
    return arguments[index]


def final_argument(script, arguments):
    return arguments[output_argument_index(script, arguments)]


def _run_task(specification, *, notice_options=None, exact_copy=False, formal_delivery=False):
    if (not isinstance(specification, dict)
            or set(specification) - {'script', 'arguments', 'configs', 'output', 'audit', 'inputs', 'verbose'}
            or 'arguments' not in specification):
        raise ValueError('Expected arguments and optional script, output, configs/inputs')
    arguments = specification['arguments']
    if not isinstance(arguments, list) or not all(isinstance(x, str) and '\0' not in x for x in arguments):
        raise ValueError('Invalid task arguments')
    script_omitted = 'script' not in specification
    script = specification.get('script', 'stdlib_xlsx.py')
    if script_omitted and (not arguments or arguments[0] not in ('create', 'edit', 'calculate')):
        raise ValueError('Only stdlib_xlsx.py create/edit/calculate tasks may omit script')
    configs, inputs = specification.get('configs', {}), specification.get('inputs', [])
    if (not isinstance(script, str) or script not in SCRIPTS
            or not isinstance(configs, dict) or len(configs) > 16
            or not all(isinstance(k, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}', k) for k in configs)
            or not isinstance(inputs, list) or not all(isinstance(x, str) for x in inputs)):
        raise ValueError('Invalid task script, arguments, config names or inputs')
    try:
        command_output = final_argument(script, arguments)
    except IndexError as exc:
        raise ValueError('Missing command arguments') from exc
    command_output = validate_delivery_output(command_output)
    if formal_delivery:
        require_delivery_notice(command_output, notice_options)
    if (script == 'stdlib_xlsx.py' and arguments[0] == 'create'
            and any(Path(name).suffix.lower() in ('.xlsx', '.xlsm') for name in inputs)):
        from xlsx_format_guard import FormatError
        raise FormatError('Creating from declared workbooks would discard their formatting. Use --sort, --rows, --edit or --apply-plan with the original workbook')
    if script == 'stdlib_xlsx.py' and arguments[0] in ('edit', 'calculate'):
        check_edit_source(arguments[1])
    if notice_options is not None:
        require_xlsx_output(command_output, notice_options)
        if script not in NOTICE_CAPABLE_SCRIPTS:
            raise ValueError('AI notice requires a report command that publishes through the native Workbook writer')
        if script == 'xlsx_tabular.py' and arguments[0] != 'import':
            raise ValueError('AI notice cannot be applied to CSV/TSV export')
        if script in ('stdlib_xlsx.py', 'xlsx_workflow.py') and any(
                item in ('--ai-notice', '--ai-notice-cell') for item in arguments):
            raise ValueError('Use the outer --ai-notice option or child CLI notice options, not both')
    audit_output = None
    if script == 'xlsx_workflow.py':
        if not arguments or arguments[0] != 'apply':
            raise ValueError('Only xlsx_workflow.py apply is a task write')
        if notice_options is None:
            raise ValueError('Formal workflow delivery requires outer --ai-notice-cell SHEET CELL or --ai-notice')
        audit_name = audit_argument(script, arguments)
        audit_output = validate_delivery_output(audit_name) if audit_name is not None else None
        if 'audit' in specification:
            if not isinstance(specification['audit'], str):
                raise ValueError('Declared audit must be a bare filename string')
            declared_audit = validate_delivery_output(specification['audit'])
            if audit_output is None or str(audit_output) != str(declared_audit):
                raise ValueError('Declared audit must match the command --audit exactly')
        if audit_output is not None and str(command_output) == str(audit_output):
            raise ValueError('Output XLSX and audit JSON must be distinct filenames')
    if 'output' in specification:
        if not isinstance(specification['output'], str):
            raise ValueError('Declared output must be a bare filename string')
        output = validate_delivery_output(specification['output'])
        if str(command_output) != str(output):
            raise ValueError('Declared output must match the command output exactly')
    else:
        if script != 'stdlib_xlsx.py':
            raise ValueError('Only stdlib_xlsx.py tasks may omit output')
        output = command_output
    if exact_copy and (script != 'stdlib_xlsx.py' or arguments[0] != 'edit' or arguments[1] == str(output)):
        raise ValueError('A new edit copy requires a separate exact output filename')
    # Existing CLI arguments are inputs, never inferred disposable files.
    protected = list(inputs)
    output_index = output_argument_index(script, arguments)
    audit_index = arguments.index('--audit') + 1 if audit_output is not None else None
    for index, item in enumerate(arguments):
        if index in (output_index, audit_index):
            continue
        if not item.startswith(('-', '@')) and Path(item).is_file():
            protected.append(item)
    if script == 'xlsx_workflow.py' and isinstance(configs.get('plan'), dict):
        plan_cfg = configs['plan']
        sources_cfg = plan_cfg.get('sources')
        if isinstance(sources_cfg, dict):
            for src in sources_cfg.values():
                if isinstance(src, dict) and isinstance(src.get('path'), str):
                    protected.append(src['path'])
        target_cfg = plan_cfg.get('target')
        if isinstance(target_cfg, dict) and isinstance(target_cfg.get('path'), str):
            protected.append(target_cfg['path'])
    protected = list(dict.fromkeys(protected))
    for item in protected:
        _normalize_protected_path(item)  # Validate raw spelling before Path normalizes it.
        validate_output_path(Path(item))
    if script == 'xlsx_workflow.py':
        if audit_output is not None:
            unused_output(audit_output, protected)
    if script == 'stdlib_xlsx.py' and arguments[0] in ('edit', 'calculate') and arguments[1] == str(output):
        source = arguments[1]
        if '--continue-current' not in arguments:
            output = Path(edit_destination(source, str(output)))
        if output == Path(source):
            protected = [item for item in protected if item != source]
            validate_delivery_output(output, protected)
        else:
            unused_output(output, protected)
    else:
        unused_output(output, protected)
    arguments = list(arguments)
    arguments[output_index] = output.as_posix()
    workspace = 'tll-xlsx-task-' + secrets.token_hex(16)
    manifest = workspace + '.cleanup.json'
    paths = {key: workspace + '.' + key + '.json' for key in configs}
    resolved = []
    for item in arguments:
        if item.startswith('@'):
            if item[1:] not in paths:
                raise ValueError('Unknown config reference: ' + item)
            resolved.append(paths[item[1:]])
        else:
            resolved.append(item)
    if script == 'stdlib_xlsx.py' and '--verbose' not in resolved:
        resolved.append('--verbose')
    if set(paths) - {item[1:] for item in arguments if item.startswith('@')}:
        raise ValueError('Unused task config')
    if not paths:
        if notice_options is None:
            code, result = _run_child(script, resolved)
        else:
            code, result = _run_child(script, resolved, output=output, notice_options=notice_options)
        result.setdefault('task_status', 'no_intermediates')
        result['output_may_exist'] = output.exists()
        return code, result
    deliverables = [output.as_posix()]
    if audit_output is not None:
        deliverables.append(audit_output.as_posix())
    plan_cleanup(manifest, files=list(paths.values()), directories=(),
                 protected=list(dict.fromkeys(protected)), deliverables=deliverables)
    result = None
    primary_complete = False
    try:
        with TaskFiles() as task:
            for key, path in paths.items():
                if script == 'xlsx_workflow.py' or (isinstance(configs[key], dict) and configs[key].keys() & {'sort_rows', 'select_rows'}):
                    from xlsx_workflow_runtime import encode_plan
                    payload = encode_plan(configs[key]).encode('utf-8')
                else:
                    payload = json.dumps(configs[key], ensure_ascii=False, allow_nan=False).encode('utf-8')
                with task.parent(path) as (parent, name):
                    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                    with os.fdopen(descriptor, 'wb') as handle:
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
        if notice_options is None:
            code, result = _run_child(script, resolved)
        else:
            code, result = _run_child(script, resolved, output=output, notice_options=notice_options)
        if result.get('task_status') == 'recovery_pending':
            result.update(manifest=manifest, output_may_exist=output.exists())
            return code, result
        delivery = result.get('delivery')
        verified_edit = code == 3 and is_written_partial_edit(result)
        verified_workflow_partial = (
            script == 'xlsx_workflow.py' and code == 3
            and result.get('status') == 'partial'
            and result.get('output_written') is True
            and result.get('audit_written') is (audit_output is not None)
        )
        verified_incomplete = (
            code == 2 and result.get('status') == 'incomplete'
            and result.get('output_written') is True
            and isinstance(result.get('sha256'), str)
            and re.fullmatch(r'[0-9a-f]{64}', result['sha256']) is not None
        )
        if script != 'xlsx_workflow.py':
            audit_ready = True
        elif audit_output is None:
            audit_ready = (
                result.get('audit_written') is False
                and 'audit' not in result
                and 'audit_sha256' not in result
                and result.get('final_deliverables') == [output.as_posix()]
            )
        else:
            audit_ready = (
                audit_output.is_file()
                and result.get('audit_written') is True
                and isinstance(result.get('audit_sha256'), str)
            )
        if (code == 0 or verified_edit or verified_workflow_partial or verified_incomplete
                or result.get('business_cleanup_complete') is False
                ) and output.is_file() and audit_ready and isinstance(delivery, dict):
            if not verified_incomplete:
                primary_complete = True
            with TaskFiles() as task:
                expected = task.inspect(output.as_posix(), contents=True)
                expected_audit = (
                    task.inspect(audit_output.as_posix(), contents=True)
                    if audit_output is not None else None
                )
                publication_matches = (
                    result.get('sha256') == expected.get('sha256')
                    and (expected_audit is None or result.get('audit_sha256') == expected_audit.get('sha256'))
                )
                if publication_matches:
                    primary_complete = True
                    seal_cleanup(manifest, outcome='success', verified=True, archive_status=delivery['archive_status'])
                    cleanup = cleanup_task(manifest)
                    if task.inspect(output.as_posix(), contents=True) != expected or (
                            expected_audit is not None
                            and task.inspect(audit_output.as_posix(), contents=True) != expected_audit):
                        primary_complete = False
                        raise ValueError('Final output changed during cleanup; inspect before delivery')
                    result.update(task_status='completed' if cleanup['cleanup_complete'] else 'cleanup_incomplete',
                                  manifest=manifest, cleanup=cleanup)
                    if cleanup['cleanup_complete']:
                        fingerprint = task.inspect(manifest, contents=True)
                        if fingerprint['links'] != 1:
                            raise ValueError('Manifest is not a single owned file')
                        with task.parent(manifest) as (parent, name):
                            if task.inspect(manifest, contents=True) != fingerprint:
                                raise ValueError('Manifest changed before retirement')
                            os.unlink(name, dir_fd=parent)
                        cleanup.update(manifest_retained=None, manifest_removed=True)
                        cleanup['deleted'].append({'path':manifest,'reason':'removed'})
                        result['manifest'] = None
                    return (code if cleanup['cleanup_complete'] and not delivery.get('temporary_residuals') else 3), result
        seal_cleanup(manifest, outcome='retry')
        result.update(task_status='retained_for_review', manifest=manifest,
                      next_action='inspect_original_task',
                      cleanup=cleanup_task(manifest))
        return code or 1, result
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        if primary_complete:
            result.update(task_status='cleanup_incomplete', manifest=manifest,
                          cleanup={'cleanup_complete': False, 'status': 'failed', 'message': str(exc)})
            return 3, result
        # Do not regenerate or infer success after interruption. Retain helpers for review.
        return 1, {'status': 'failed', 'task_status': 'recovery_pending', 'manifest': manifest,
                   'message': str(exc), 'output_may_exist': output.exists()}


def run_task(spec, *, ai_notice=False, ai_notice_cell=None, exact_copy=False, formal_delivery=False):
    notice_options = normalize_options(ai_notice, ai_notice_cell)
    code, result = _run_task(spec, notice_options=notice_options, exact_copy=exact_copy, formal_delivery=formal_delivery)
    manifest = result.get('manifest')
    delivery = result.get('delivery')
    residuals = delivery.get('temporary_residuals') if isinstance(delivery, dict) else None
    if code and manifest and not residuals and result.get('task_status') != 'cleanup_incomplete':
        try:
            report = finalize_failed_cleanup(manifest)
            result.update(cleanup=report, manifest=None if report.get('manifest_removed') else manifest,
                          task_status='failed_cleaned' if report['cleanup_complete'] else 'cleanup_incomplete',
                          next_action='correct_request_and_start_new_task')
            result['cleanup_complete'] = report['cleanup_complete']
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            result.update(task_status='cleanup_incomplete', cleanup={
                'cleanup_complete': False, 'status': 'failed', 'message': str(exc)}, cleanup_complete=False)
    if residuals:
        cleanup = result.setdefault('cleanup', {})
        cleanup.update(cleanup_complete=False, status='failed', temporary_residuals=residuals)
        cleanup.setdefault('message', 'Archive temporary cleanup is incomplete')
        result.update(task_status='cleanup_incomplete', cleanup_complete=False)
        return code or 3, result
    cleanup = result.get('cleanup')
    if isinstance(cleanup, dict) and isinstance(cleanup.get('cleanup_complete'), bool):
        result['cleanup_complete'] = cleanup['cleanup_complete'] and result.get('cleanup_complete') is not False
    elif result.get('task_status') == 'no_intermediates':
        result.setdefault('cleanup_complete', True)
    if result.get('business_cleanup_complete') is False:
        result['task_status'] = 'cleanup_incomplete'
        return code or 3, result
    return code, result


def _source_cleanup_plans(args, sources):
    """Bind producer receipts to named handoffs before the consumer runs."""
    if not args.cleanup_manifest:
        return []
    if not isinstance(sources, dict) or len(args.cleanup_manifest) > 16:
        raise ValueError('Expected up to 16 producer manifests')
    prefix = 'compute_cleanup_' if args.from_compute else 'et_read_cleanup_'
    plans = []
    used = set()
    with TaskFiles() as task:
        for name in args.cleanup_manifest:
            if not re.fullmatch(prefix + r'[a-f0-9]{24}[.]json', name):
                raise ValueError('Expected an original producer cleanup manifest')
            data = task.load(name)
            if (not isinstance(data, dict) or data.get('phase') != 'sealed' or data.get('outcome') != 'stopped'
                    or data.get('task_identity') != task.identity or data.get('manifest') != name or data.get('verified') is not True
                    or data.get('deliverables') != [] or len(data.get('entries', [])) != 1 or name in sources):
                raise ValueError('Invalid temporary handoff ownership')
            entry = data['entries'][0]
            path = entry['path']
            if (path in used or path not in sources or Path(path).name != path or not path.lower().endswith(('.json', '.jsonl') if args.from_compute else '.json')
                    or entry.get('absent_at_plan') is not True or entry.get('kind') != 'file' or entry.get('retain_reason')
                    or entry.get('fingerprint') != task.inspect(path, contents=True)
                    or entry['fingerprint']['sha256'] != sources[path]):
                raise ValueError('Expected a unique, unchanged temporary source used by this operation')
            plans.append((name, task.inspect(name, contents=True)))
            used.add(path)
    return plans


def _finish_sources(result, plans):
    """Clean only the confirmed input handoffs after verified publication."""
    from _artifact_runtime.controlled_cleanup import finalize_cleanup
    if not plans:
        return
    pending = [name for name, _ in plans]
    if ((result.get('status') != 'partial' or result.get('accepted_metadata_only') is True)
            and result.get('business_content_verified') is True and result.get('archive_verified') is True
            and result.get('archive_status') == 'success' and result.get('cleanup_complete') is True
            and result.get('task_status') in ('completed', 'no_intermediates')):
        for name, expected in plans:
            try:
                with TaskFiles() as task:
                    if task.inspect(name, contents=True) != expected:
                        continue
                if finalize_cleanup(name)['cleanup_complete']:
                    pending.remove(name)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                continue
    result.update(source_cleanup_complete=not pending, pending_source_manifests=pending)
    if pending:
        result['cleanup_complete'] = False


def _dispatch(args):
    """File handoff never waits for stdin and never reinterprets a plan as cells."""
    from xlsx_content_guard import options, validate
    row_source = args.sort if args.sort is not None else args.rows
    if row_source is not None:
        if args.from_et_edit is not None or args.from_compute is not None or args.preserve_caches or args.legacy_exit or not args.output:
            raise ValueError('--sort/--rows require --output COPY, strict delivery and recalculation without other data sources')
        args.edit = row_source
    if args.header_draft:
        if args.create is None or args.legacy_exit or args.from_et_edit is not None:
            raise ValueError('--header-draft requires a strict --create operation')
        args.allow_empty_data = True
    policy = options(args)
    validate(policy)
    if args.from_compute is not None:
        if (args.from_et or args.et_plan or args.create or args.apply_plan or args.continue_edit or not args.output
                or args.from_et_edit or args.allow_clear or args.allow_empty_data or args.use_cached_values or args.preserve_caches
                or args.accept_metadata_partial or args.legacy_exit or args.header_rows not in (1, None)):
            raise ValueError('Calculation export requires complete data, one header and strict delivery')
        from xlsx_result_export import publish_groups
        require_delivery_notice(args.output, normalize_options(args.ai_notice, args.ai_notice_cell))
        if not re.fullmatch('[0-9a-f]{64}', args.expected_sha256 or ''):
            raise ValueError('Copy the full 64-character sha256 from the original compute receipt into --expected-sha256. No output or cleanup performed.')
        plans = _source_cleanup_plans(args, {args.from_compute: args.expected_sha256})
        if args.edit and (not args.result_sheet or args.pivot_result):
            raise ValueError('Template fill requires --result-sheet for the calculation source and a mapping on stdin')
        result = publish_groups(args)
        _finish_sources(result, plans)
        return 0, result, args.verbose
    if args.result_sheet is not None or args.metric_scale or args.metric_unit or args.pivot_result:
        raise ValueError('Result sheet and metric scale require --from-compute')
    if args.from_et_edit is not None:
        from xlsx_et_edit import run_edit
        return run_edit(args)
    if args.from_et is not None or args.et_plan is not None:
        if args.allow_clear:
            raise ValueError('--allow-clear requires an edit')
        from xlsx_et_batch import run_batch
        if args.output is not None or args.preserve_caches or args.legacy_exit:
            raise ValueError('ET delivery refuses legacy or edit options')
        return run_batch(args)
    if args.expected_sha256 is not None or args.use_cached_values or (args.accept_metadata_partial and args.apply_plan is None):
        raise ValueError('ET options require --from-et or --et-plan')
    raw = sys.stdin.buffer.read(MAX_SPEC_BYTES + 1)
    if len(raw) > MAX_SPEC_BYTES:
        raise ValueError('Task specification exceeds 2 MiB')
    spec = json.loads(raw, object_pairs_hook=_unique_object,
                      parse_float=Decimal if args.apply_plan is not None or row_source is not None else None,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonstandard JSON constant')))
    if isinstance(spec, dict) and (spec.get('script') == 'xlsx_workflow.py' or spec.keys() & {'sort_rows', 'select_rows'}) and args.apply_plan is None:
        spec = json.loads(raw, object_pairs_hook=_unique_object, parse_float=Decimal,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonstandard JSON constant')))
    if row_source is not None:
        spec = {'sort_rows' if args.sort is not None else 'select_rows': spec}
    if (args.output is None) != (args.edit is None):
        raise ValueError('Specify --edit SOURCE and --output COPY together')
    if (args.edit is not None or args.continue_edit is not None) and isinstance(spec, dict) and 'sheets' not in spec:
        from xlsx_content_guard import ContentError
        if spec.get('mode') == 'fill_rows' or {'sheet', 'target', 'key', 'columns'} <= spec.keys():
            operation = '--continue-edit FILE SHA256' if args.continue_edit else '--edit TEMPLATE --output COPY'
            raise ContentError('et_edit_source_required',
                               'ET mapping requires --from-et-edit SOURCE.et ' + operation +
                               '. Verify source and latest receipt, keep the same mapping on stdin. No file changed.')
        if 'arguments' in spec and 'configs' in spec:
            raise ContentError('edit_patch_required', 'Send only the sheets patch without arguments/configs. For ET mapping add --from-et-edit SOURCE.et. No file changed.')
    plans = []
    if args.apply_plan is not None:
        # Direct plans already validate metadata-only gaps on the ET original.
        # Never propagate this acknowledgement into a source's accept_partial.
        if args.accept_metadata_partial:
            sources = spec.get('sources') if isinstance(spec, dict) else None
            direct = isinstance(sources, dict) and any(isinstance(item, dict) and item.get('et_transfer') is True for item in sources.values())
            if not direct and not (isinstance(spec, dict) and spec.get('schema_version') == 'et_sum_fill_v1'):
                raise ValueError('--accept-metadata-partial requires direct ET sources in --apply-plan')
        if args.cleanup_manifest:
            sources = spec.get('sources')
            if not isinstance(sources, dict) or not all(isinstance(item, dict) for item in sources.values()):
                raise ValueError('Expected named workflow sources for cleanup')
            plans = _source_cleanup_plans(args, {item['path']: item['sha256'] for item in sources.values()})
        validate_delivery_output(args.apply_plan)
        if args.audit is not None:
            validate_delivery_output(args.audit)
        workflow_arguments = ['apply', '@plan', '--output', args.apply_plan]
        if args.audit is not None:
            workflow_arguments.extend(['--audit', args.audit])
        spec = {
            'script': 'xlsx_workflow.py',
            'arguments': workflow_arguments,
            'output': args.apply_plan,
            'configs': {'plan': spec},
        }
        if args.audit is not None:
            spec['audit'] = args.audit
    if args.edit is not None:
        validate_delivery_output(args.edit)
        arguments = ['edit', args.edit, '@patch', args.output]
        if args.preserve_caches:
            arguments.append('--preserve-caches')
        spec = {'arguments': arguments, 'configs': {'patch': spec}}
    if args.preserve_caches and args.continue_edit is None and args.edit is None:
        raise ValueError('Outer --preserve-caches requires --edit or --continue-edit')
    if args.continue_edit is not None:
        name, digest = args.continue_edit
        validate_delivery_output(name)
        if not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('--continue-edit requires the SHA-256 from the previous write receipt')
        arguments = ['edit', name, '@patch', name, '--continue-current', '--expected-input-sha256', digest]
        if args.preserve_caches:
            arguments.append('--preserve-caches')
        spec = {'arguments': arguments, 'configs': {'patch': spec}}
    if args.create is not None:
        if isinstance(spec, dict) and (spec.get('status') == 'selected' or spec.keys() & {'sort', 'filters', 'deduplicate', 'delete_rows', 'sort_rows', 'select_rows', 'source'}):
            from xlsx_format_guard import FormatError
            raise FormatError('Use --rows SOURCE.xlsx --output COPY.xlsx with the original query or --sort for sorting. Do not recreate rows from JSON')
        if not isinstance(spec, dict) or 'sheets' not in spec or spec.keys() - {'sheets', 'appearance', 'column_widths'}:
            raise ValueError('--create requires a JSON object with sheets and optional appearance or column_widths. For ET use --from-et or --et-plan with the original file')
        if 'appearance' in spec and 'column_widths' in spec:
            raise ValueError('Choose appearance or column_widths, not both')
        arguments = ['create', '@spec', args.create]
        configs = {'spec': {'sheets': spec['sheets']}}
        for field in ('appearance', 'column_widths'):
            if field in spec:
                if not isinstance(spec[field], dict):
                    raise ValueError(field + ' must be a JSON object')
                arguments.extend(['--' + field.replace('_', '-'), '@' + field])
                configs[field] = spec[field]
        spec = {'arguments': arguments, 'configs': configs}
    if policy:
        if not isinstance(spec, dict) or spec.get('script', 'stdlib_xlsx.py') not in ('stdlib_xlsx.py', 'xlsx_workflow.py'):
            raise ValueError('Business data options require a workbook creation, edit or template plan')
        if not isinstance(spec.get('arguments'), list):
            raise ValueError('Expected task arguments list')
        for key, value in policy.items():
            spec['arguments'].append('--' + key.replace('_', '-'))
            if value is not True:
                spec['arguments'].append(str(value))
    verbose = args.verbose or (isinstance(spec, dict) and spec.get("verbose") is True)
    code, result = run_task(spec, ai_notice=args.ai_notice, ai_notice_cell=args.ai_notice_cell,
                            exact_copy=args.edit is not None, formal_delivery=True)
    _finish_sources(result, plans)
    return code, result, verbose


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'compute':
        from xlsx_compute import main as compute_main
        return compute_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rows', metavar='SOURCE.xlsx', help='Filter, deduplicate, drop or sort complete original rows into --output COPY.xlsx')
    mode.add_argument('--sort', metavar='SOURCE.xlsx', help='Sort complete rows by a JSON plan on stdin into --output COPY.xlsx')
    mode.add_argument('--edit', metavar='SOURCE', help='Apply stdin patch to a protected input, creating an exact named copy')
    parser.add_argument('--output', metavar='COPY', help='Required unused exact output filename with --edit, --rows or --sort')
    mode.add_argument('--continue-edit', nargs=2, metavar=('WORKBOOK', 'SHA256'),
                      help='Apply the stdin patch to the exact verified workbook from this turn')
    parser.add_argument('--preserve-caches', action='store_true', help='Keep saved formula caches with --edit or --continue-edit')
    mode.add_argument('--create', metavar='OUTPUT.xlsx',
                        help='New independent workbook only. Use --sort, --rows or --edit to retain an existing workbook')
    mode.add_argument('--from-et', nargs=2, metavar=('SOURCE.et', 'OUTPUT.xlsx'), help='Use the host-installed ET provider in memory')
    parser.add_argument('--from-et-edit', metavar='SOURCE.et', help='Map ET columns into --edit or --continue-edit using a JSON plan on stdin')
    parser.add_argument('--from-differences', metavar='REPORT.jsonl', help='Publish a review-only difference register')
    parser.add_argument('--from-compute', metavar='RESULT.json', help='Publish verified tabular groups using --expected-sha256 and --output')
    parser.add_argument('--result-sheet', help='Worksheet for --from-compute')
    parser.add_argument('--metric-unit', nargs=3, action='append', metavar=('METRIC', 'FROM', 'TO'))
    parser.add_argument('--pivot-result', action='store_true')
    parser.add_argument('--metric-scale', nargs=2, action='append', metavar=('METRIC', 'FACTOR'))
    mode.add_argument('--et-plan', metavar='SOURCE', help='Read an ET export plan from stdin')
    parser.add_argument('--expected-sha256', help='Optional SHA-256 of the original ET/ETT/XLS file')
    parser.add_argument('--accept-metadata-partial', action='store_true', help='Accept ET metadata gaps only with complete cell coverage')
    parser.add_argument('--use-cached-values', action='store_true', help='Allow unverified saved formula values from ET')
    delivery_mode = parser.add_mutually_exclusive_group()
    delivery_mode.add_argument('--require-delivery', action='store_true', help='Strict delivery (default)')
    delivery_mode.add_argument('--legacy-exit', action='store_true', help='Preserve the old exit and compact receipt for non-ET writes')
    from xlsx_content_guard import add_options
    add_options(parser)
    mode.add_argument('--apply-plan', metavar='OUTPUT.xlsx',
                        help='Apply a multi-source workflow plan from stdin to an existing XLSX template')
    parser.add_argument('--cleanup-manifest', action='append', help='Sealed temporary source manifest, once per consumed file')
    parser.add_argument('--audit', metavar='AUDIT.json',
                        help='Optional audit JSON bare filename with --apply-plan')
    parser.add_argument('--ai-notice', action='store_true',
                        help='Add the fixed AI notice to the published XLSX/XLSM workbook')
    parser.add_argument('--ai-notice-cell', nargs=2, metavar=('SHEET', 'CELL'),
                        help='Use an empty visible cell for the AI notice; implies --ai-notice')
    parser.add_argument('--header-draft', action='store_true', help='Save an intermediate header workbook for subsequent filling with --create')
    parser.add_argument('--verbose', action='store_true', help='Emit full diagnostics and uncompacted write receipt')
    args = parser.parse_args()
    verbose = args.verbose
    try:
        if args.from_differences is not None:
            if args.from_compute is not None or not args.from_differences.endswith('.jsonl') or args.edit or args.rows or args.sort:
                raise ValueError('Use --from-differences with a dedicated report and a new workbook')
            args.from_compute = args.from_differences
        if args.cleanup_manifest and (not args.apply_plan and not args.from_compute or args.legacy_exit):
            raise ValueError('Cleanup requires strict --apply-plan or --from-compute delivery')
        if args.audit is not None and args.apply_plan is None:
            raise ValueError('Outer --audit requires --apply-plan OUTPUT.xlsx')
        code, result, verbose = _dispatch(args)
    except json.JSONDecodeError as exc:
        code, result = 1, {
            'status': 'failed', 'reason_code': 'invalid_json', 'line': exc.lineno, 'column': exc.colno,
            'message': exc.msg, 'next_action': 'correct_stdin_json',
        }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, ImportError, ArithmeticError) as exc:
        code, result = 1, {'status': 'failed', 'message': str(exc), **getattr(exc, 'receipt', {})}
    if result.get('schema_version') == 'et_batch_v1':
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return code
    from xlsx_delivery import delivery_flags
    delivery_flags(result)
    if result['business_complete'] and not args.legacy_exit:
        summary = result.get('content_summary') or {}
        result['requires_continuation'] = args.header_draft
        result['task_complete'] = result['delivery_complete'] and not args.header_draft
        if summary.get('header_only') and summary.get('output_data_rows') == 0:
            result['content_status'] = 'header_only'
            if result['delivery_complete'] and result.get('same_turn_edit_ready'):
                result['next_action'] = ('Only deliver as-is if an empty template was requested. For ET rows use --from-et-edit SOURCE.et '
                                         '--continue-edit FILE SHA256 with mode=fill_rows. Verify source, latest receipt and final row count.')
    strict = not args.legacy_exit
    accepted_workflow = (code == 3 and result.get('schema_version') == 'table_workflow_receipt_v1'
                         and result.get('accepted_metadata_only') is True and result['business_complete']
                         and result.get('cleanup_complete') is True and not result.get('archive_verified'))
    if (code == 0 or accepted_workflow) and strict and not result['delivery_complete']:
        code = 4
    if not verbose and isinstance(result, dict):
        if result.get('issues'):
            sampled, summary, omitted = compact_issues(result['issues'])
            result['issues_summary'] = summary
            if omitted > 0:
                result['issues'] = sampled
                result['omitted_count'] = omitted
        delivery = result.get('delivery')
        cleanup = result.get('cleanup')
        written_incomplete = code == 2 and result.get('status') == 'incomplete' and result.get('output_written') is True
        written_partial = code == 3 and (
            is_written_partial_edit(result)
            or (result.get('schema_version') == 'table_workflow_receipt_v1'
                and result.get('status') == 'partial'
                and result.get('output_written') is True
                and (result.get('audit_written') is True
                     or (result.get('audit_written') is False
                         and 'audit' not in result
                         and 'audit_sha256' not in result
                         and result.get('final_deliverables') == [result.get('output')]))
            )
        )
        clean_with_issues = (
            (written_incomplete or written_partial)
            and isinstance(delivery, dict)
            and not delivery.get('temporary_residuals')
            and (
                result.get('task_status') == 'no_intermediates'
                or (result.get('task_status') == 'completed'
                    and isinstance(cleanup, dict)
                    and cleanup.get('cleanup_complete') is True)
            )
        )
        if clean_with_issues and result.get('task_status') == 'no_intermediates':
            try:
                with TaskFiles() as task:
                    publication = task.inspect(result['output'], contents=True)
                clean_with_issues = (
                    isinstance(result.get('sha256'), str)
                    and re.fullmatch(r'[0-9a-f]{64}', result['sha256']) is not None
                    and result['sha256'] == publication.get('sha256')
                )
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                clean_with_issues = False
        clean_success = (code in (0, 4) and result.get('output_written')
                         and result.get('cleanup_complete') is True
                         and result.get('task_status') in ('completed', 'no_intermediates'))
        if clean_success or clean_with_issues:
            receipt = compact_write_receipt(result)
            if not strict:
                receipt.pop('format_preservation', None)
                receipt.pop('content_summary', None)
                receipt.pop('business_content_verified', None)
            if strict:
                for key in ('output_written', 'business_complete', 'delivery_complete', 'retry_archive_only', 'business_content_verified', 'et_transfer',
                            'recovery_action', 'retry_allowed_now', 'task_complete', 'requires_continuation', 'content_status',
                            'accepted_metadata_only', 'verified_region_count', 'verified_regions', 'source_cleanup_complete', 'pending_source_manifests', 'next_action'):
                    if key in result:
                        receipt[key] = result[key]
            print(json.dumps(receipt, ensure_ascii=False, separators=(',', ':')))
            return code
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
