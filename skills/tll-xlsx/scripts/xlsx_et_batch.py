# SPDX-License-Identifier: MIT
"""Paired ET provider, single-snapshot plans and independent workbook receipts."""
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import sys

from _artifact_runtime.archive_delivery import validate_input_path
from _artifact_runtime.controlled_cleanup import _unique_object
from stdlib_xlsx import address
from xlsx_delivery import unused_output, compact_write_receipt
from xlsx_et_create import publish_values, _entry
from xlsx_et_plan import project
from xlsx_content_guard import ContentError
from xlsx_workflow_runtime import snapshot
from xlsx_wps_result import MAX_RESULT_BYTES, load_result_bytes


def _extract(raw, filename):
    """Use only the declared pair in the trusted Skill installation, never task or environment paths."""
    installation = Path(__file__).resolve().parents[2]
    root = installation / 'et'
    scripts = root / 'scripts'
    entry = scripts / 'read_et.py'
    marker = root / 'SKILL.md'
    task = Path.cwd().resolve()
    if root.is_relative_to(task) or task.is_relative_to(root) or root.is_symlink() or scripts.is_symlink():
        raise ValueError('Unsafe ET installation. Use separate task and trusted installation directories')
    if marker.is_symlink() or not marker.is_file() or not entry.is_file():
        raise ValueError('ET provider unavailable. Install et and tll-xlsx under the same trusted Skill root')
    header = marker.read_text(encoding='utf-8').split('---', 2)
    if len(header) != 3 or header[0].strip() or 'name: et' not in header[1].splitlines():
        raise ValueError('Invalid ET provider identity')
    if any(child.is_symlink() for child in scripts.iterdir() if child.name != '.venv'):
        raise ValueError('Linked ET runtime is not supported')
    spec = importlib.util.spec_from_file_location('psl_et_provider', entry)
    provider = importlib.util.module_from_spec(spec)
    previous = sys.path[:]
    try:
        spec.loader.exec_module(provider)
        if getattr(provider, 'ET_TRANSFER_VERSION', None) != 1 or not callable(getattr(provider, 'transfer_values', None)):
            raise ValueError('ET transfer v1 required')
        return provider.transfer_values(raw, filename, MAX_RESULT_BYTES)
    finally:
        sys.path[:] = previous


def _input(args):
    if args.from_et:
        filename, name = args.from_et
        outputs = [{'output': name}]
    else:
        filename = args.et_plan
        payload = sys.stdin.buffer.read(65537)
        if len(payload) > 65536:
            raise ValueError('ET plan exceeds 64 KiB')
        plan = json.loads(payload, object_pairs_hook=_unique_object, parse_float=Decimal, parse_constant=lambda token: (_ for _ in ()).throw(ValueError("Nonfinite ET filter")))
        if not isinstance(plan, dict) or set(plan) != {'outputs'}:
            raise ValueError('Expected an outputs array')
        outputs = plan['outputs']
    if not isinstance(outputs, list) or not 1 <= len(outputs) <= 12:
        raise ValueError('Expected 1 to 12 ET outputs')
    path = _source_path(filename)
    names = []
    for item in outputs:
        name = item.get('output') if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.lower().endswith('.xlsx') or name.casefold() in names:
            raise ValueError('Expected distinct XLSX filenames')
        unused_output(name, [path])
        names.append(name.casefold())
    source, digest = read_source(args, filename)
    return source, filename, digest, outputs


def _source_path(filename):
    if Path(filename).name != filename or not filename.lower().endswith(('.et', '.ett')):
        raise ValueError('Use a task-root ET or ETT filename')
    return validate_input_path(Path(filename))


def read_source(args, filename):
    """Share provider, coverage, precision and cache gates with template edits."""
    _source_path(filename)
    raw, digest = snapshot(filename)
    if args.expected_sha256 is not None and digest != args.expected_sha256:
        raise ValueError('ET source SHA-256 mismatch')
    raw = _extract(raw, filename)
    source = load_result_bytes(raw, address, for_creation=True)
    if source.wps_source_status == 'partial' and not args.accept_metadata_partial:
        raise ValueError('Run et_cli.py run <source> --profile full --summary. Only for complete values and permitted metadata gaps, retry with --accept-metadata-partial')
    for cells in source.cells.values():
        for cell in cells.values():
            _entry(cell, args.use_cached_values)
    return source, digest


def run_batch(args):
    """Keep each successful main file even if a later request or archive fails."""
    source, filename, digest, outputs = _input(args)
    source_cached = sum('formula' in cell for cells in source.cells.values() for cell in cells.values())
    receipts = []
    for request in outputs:
        name = request['output']
        try:
            target, metrics = project(source, request)
            if metrics is not None and args.header_rows not in (None, 1):
                raise ValueError('Derived ET plans have exactly one header row')
            if metrics is not None and metrics['output_data_rows'] == 0 and not args.allow_empty_data:
                raise ContentError('no_matching_rows', 'No matching ET rows. Check sheet, filters and source data', metrics)
            result = publish_values(target, args, filename, name, digest)
            if metrics is not None:
                result['et_transfer'].update(metrics)
                result['content_summary'].update(metrics)
                result['et_transfer']['source_cached_formulas_unverified'] = source_cached
            if args.from_et:
                return 0, result, args.verbose
            receipt = compact_write_receipt(result)
            for key in ('output_written', 'delivery_complete', 'business_complete', 'retry_archive_only', 'recovery_action',
                        'retry_allowed_now', 'business_content_verified', 'et_transfer'):
                receipt[key] = result[key]
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, ArithmeticError) as exc:
            if args.from_et:
                raise
            receipt = {'output': name, 'status': 'failed', 'output_may_exist': Path(name).exists(), 'message': str(exc)[:240], **getattr(exc, 'receipt', {})}
        receipts.append(receipt)
    written = [r['output'] for r in receipts if r.get('output_written') is True]
    archived = sum(r.get('archive_verified') is True for r in receipts)
    complete = all(r.get('delivery_complete') is True for r in receipts)
    code = 0 if complete else 4 if len(written) == len(outputs) else 1
    return code, {'schema_version': 'et_batch_v1', 'requested_count': len(outputs), 'generated_count': len(written),
                  'archived_count': archived, 'delivery_complete': complete, 'final_deliverables': written,
                  'files': receipts}, args.verbose
