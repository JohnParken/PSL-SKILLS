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
from xlsx_provider import resolve_et
from xlsx_content_guard import ContentError
from xlsx_workflow_runtime import snapshot
from xlsx_wps_result import MAX_RESULT_BYTES, load_result_bytes


def _extract(raw, filename):
    """Use only the declared pair in the trusted Skill installation, never task or environment paths."""
    entry = resolve_et(Path(__file__).resolve().parents[2])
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
        if not isinstance(plan, dict) or 'outputs' not in plan or set(plan) - {'outputs', 'lookups'}:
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
    dimensions = _join_sources(args, source, filename, [] if args.from_et else plan.get('lookups', []))
    source.dimension_inputs = dimensions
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
    if source.wps_source_status == 'partial' and not (source.auto_metadata or args.accept_metadata_partial):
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
            if any(snapshot(path)[1] != original for path, original in source.dimension_inputs.items()):
                raise ValueError('Dimension changed before publication')
            result = publish_values(target, args, filename, name, digest)
            if source.dimension_inputs:
                result['et_transfer']['dimension_sha256'] = source.dimension_inputs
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


def _lookup_key(row, columns):
    values = [row.get(col, {}) for col in columns]
    if any(item.get('formula') is not None or item.get('value') is None
           or isinstance(item['value'], str) and not item['value'].strip() for item in values):
        raise ValueError('Lookup keys must be nonblank literals')
    return tuple((type(item['value']), item['value']) for item in values)


def _join_sheet(source, dimension, spec):
    from stdlib_xlsx import MAX_CELLS
    from xlsx_et_plan import _table
    from xlsx_tabular import column_name
    fact = source.cells[spec['sheet']]
    other = dimension.cells[spec['dimension']]
    left, rows = _table(fact)
    right, records = _table(other)
    keys = spec['on']
    names = spec['select']
    if (not isinstance(keys, dict) or not 1 <= len(keys) <= 16 or not isinstance(names, dict) or not 1 <= len(names) <= 64
            or not keys.keys() <= left.keys() or not set(keys.values()) <= right.keys()
            or not names.keys() <= right.keys() or len(set(names.values())) != len(names)
            or any(not isinstance(label, str) or not label.strip() or label in left for label in names.values())):
        raise ValueError('Lookup needs unique on (fact to dimension) and select (dimension to new label) mappings')
    end = max(address(ref)[1] for ref in fact)
    if end + len(names) > 16384 or len(fact) + (len(rows) + 1) * len(names) > MAX_CELLS:
        raise ValueError('Lookup result exceeds worksheet bounds')
    lookup = {}
    for record in records.values():
        identity = _lookup_key(record, [right[field] for field in keys.values()])
        if identity in lookup:
            raise ValueError('Repeated dimension key would duplicate fact amounts')
        lookup[identity] = record
    result = dict(fact)
    for offset, label in enumerate(names.values(), 1):
        result[column_name(end + offset) + '1'] = dict(type='text', value=label)
    for index, row in rows.items():
        identity = _lookup_key(row, [left[field] for field in keys])
        if identity not in lookup:
            raise ValueError('No dimension match at fact row ' + str(index))
        for offset, field in enumerate(names, 1):
            value = lookup[identity].get(right[field])
            if value is None or 'formula' in value:
                raise ValueError('Expected literal nonblank dimension values')
            result[column_name(end + offset) + str(index)] = value
    source.cells[spec['sheet']] = result
    return len(rows)


def _join_sources(args, source, filename, specs):
    from copy import copy
    if not isinstance(specs, list) or len(specs) > 4:
        raise ValueError('Expected up to four many-to-one lookups')
    inputs = {}
    for spec in specs:
        required = {'sheet', 'dimension', 'on', 'select'}
        if not isinstance(spec, dict) or not required <= spec.keys() <= required | {'file', 'sha256'}:
            raise ValueError('Expected sheet, dimension, on, select and optional file, sha256')
        path = spec.get('file', filename)
        if path == filename:
            if 'sha256' in spec:
                raise ValueError('Use outer --expected-sha256 for the primary file')
            other = source
        else:
            options = copy(args)
            options.expected_sha256 = spec.get('sha256')
            other, digest = read_source(options, path)
            if inputs.setdefault(path, digest) != digest:
                raise ValueError('Dimension changed during lookup')
            if source.date1904 != other.date1904:
                raise ValueError('Inconsistent workbook date systems')
            if other.wps_source_status != 'ok' and not other.auto_metadata:
                raise ValueError('Incomplete dimension source')
        _join_sheet(source, other, spec)
    return inputs
