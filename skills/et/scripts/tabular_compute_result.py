"""Bounded CLI transport and registered temporary files for calculation."""
import argparse
from decimal import Decimal, DecimalException
import hashlib
import json
import os
import secrets
import stat
import sys
from zipfile import BadZipFile

from tabular_compute import LookupDiagnosticError, compute, operation_capabilities
from tabular_compute_query import QUERY_SCHEMA, TypeConversionDiagnosticError, require
from tabular_result_input import MAX_RESULT_BYTES, RESULT_SCHEMA, bare_name, unique_object

MAX_QUERY_BYTES = 2 * 1024 * 1024
MAX_STDOUT_BYTES = 32768


def snapshot(name, *, limit):
    """Read a bounded immutable task-file snapshot without following links."""
    descriptor = os.open(bare_name(name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        initial = os.fstat(stream.fileno())
        require(stat.S_ISREG(initial.st_mode) and initial.st_size <= limit, 'Task file is not regular or exceeds its byte limit')
        data = stream.read(initial.st_size + 1)
        final = os.fstat(stream.fileno())
    require(len(data) == initial.st_size == final.st_size and initial.st_mtime_ns == final.st_mtime_ns
            and initial.st_ctime_ns == final.st_ctime_ns, 'Task input changed during read')
    return data, hashlib.sha256(data).hexdigest()


def reject_constant(value):
    """Reject nonstandard JSON constants."""
    raise ValueError('Nonfinite JSON constant: ' + value)


def load_query(filename):
    """Read bounded strict JSON from the named task file or stdin."""
    raw = snapshot(filename, limit=MAX_QUERY_BYTES)[0] if filename else sys.stdin.buffer.read(MAX_QUERY_BYTES + 1)
    require(len(raw) <= MAX_QUERY_BYTES, 'Compute query exceeds 2 MiB')
    query = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_float=Decimal,
                       parse_constant=reject_constant)
    pending = [(query, 0)]
    while pending:
        value, depth = pending.pop()
        require(depth <= 32, 'Query nesting exceeds 32 levels')
        if isinstance(value, dict):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return query


def encode(value, limit):
    """Encode a complete result with a serialized UTF-8 budget."""
    chunks = bytearray()
    for part in json.JSONEncoder(ensure_ascii=False, separators=(',', ':'), allow_nan=False).iterencode(value):
        chunks.extend(part.encode('utf-8'))
        if len(chunks) >= limit:
            if limit == MAX_STDOUT_BYTES:
                raise ValueError('Result exceeds stdout budget; use --output-temp for a complete handoff')
            raise ValueError('Complete result exceeds the 16 MiB temporary handoff limit')
    return bytes(chunks) + b'\n'


def publish_temporary(name, data, result, protected, cleanup, *, extraction=False):
    """Register an unused slot, write exclusively, and seal cleanup ownership."""
    bare_name(name)
    require(name.lower().endswith('.json'), 'Temporary result must have a .json suffix')
    manifest = ('et_read_cleanup_' if extraction else 'compute_cleanup_') + secrets.token_hex(12) + '.json'
    require(name not in protected, 'Temporary result conflicts with a protected input')
    cleanup.plan_cleanup(manifest, files=(name,), protected=protected)
    created = False
    try:
        with open(name, 'xb') as stream:
            created = True
            opened = os.fstat(stream.fileno())
            stream.write(data)
            stream.flush()
            opened = os.fstat(stream.fileno())
        check, digest = snapshot(name, limit=MAX_RESULT_BYTES)
        seen = os.lstat(name)
        require(opened.st_ino == seen.st_ino and opened.st_dev == seen.st_dev and seen.st_nlink == 1
                and check == data, 'Temporary result changed before publication')
        # Internal handoff has no final deliverable; seal the closed producer task.
        cleanup.seal_cleanup(manifest, outcome='stopped', verified=True, archive_status='not_required')
    except (OSError, ValueError, RuntimeError):
        if created:
            # A failed partial write belongs to this call only while its identity is confirmed.
            current = os.lstat(name) if os.path.lexists(name) else None
            if (current is not None and 'opened' in locals() and current.st_nlink == 1
                    and (opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino)):
                cleanup.finalize_failed_cleanup(manifest)
            else:
                raise ValueError('Temporary write ownership is uncertain; recovery manifest: ' + manifest) from None
        else:
            # Never accept a path another process created between plan and exclusive open.
            cleanup.seal_cleanup(manifest, outcome='failed', retain={name: 'exclusive creation did not succeed'})
            cleanup.finalize_cleanup(manifest)
        raise
    if extraction:
        return {'schema_version': 'et_temporary_read_v1', 'source_schema_version': result['schema_version'],
                'status': result['status'], 'partial': result['status'] == 'partial', 'result_file': name,
                'sha256': digest, 'bytes': len(data), 'cleanup_manifest': manifest, 'archive_status': 'not_required',
                'cell_value_coverage': result.get('cell_value_coverage'), 'omissions_affect_cell_values': result.get('omissions_affect_cell_values')}
    return {'schema_version': 'tabular_compute_receipt_v1', 'result_schema': RESULT_SCHEMA,
            'status': result['status'], 'partial': result['partial'], 'group_count': result['group_count'],
            'matched_rows': result['matched_rows'], 'reconciliation_status': result['reconciliation']['status'],
            'result_file': name, 'sha256': digest, 'bytes': len(data), 'cleanup_manifest': manifest,
            'archive_status': 'not_required'}


def main(load, dependencies, cleanup, argv, *, allow_recovery=False, pass_query=False, audit=None, stream_source=None):
    """Run a spreadsheet provider's common compute command."""
    parser = argparse.ArgumentParser(prog='compute', description=__doc__)
    parser.add_argument('--query', help='Bare query filename; stdin by default')
    parser.add_argument('--output-temp', help='New temporary JSON filename')
    special = parser.add_mutually_exclusive_group()
    special.add_argument('--capabilities', action='store_true')
    special.add_argument('--cleanup', metavar='CLEANUP_MANIFEST')
    if allow_recovery:
        parser.add_argument('--recover-xml', action='store_true', help='Allow bounded partial worksheet recovery with lxml')
    args = parser.parse_args(argv)
    try:
        recovery = getattr(args, 'recover_xml', False)
        if args.capabilities or args.cleanup:
            require(not (args.query or args.output_temp or recovery), 'Capabilities and cleanup do not accept query options')
        if args.capabilities:
            result = {'interface_version': 1, 'query_schema': QUERY_SCHEMA, 'result_schema': RESULT_SCHEMA,
                      'supports_temporary_json': True, 'supports_xml_recovery': allow_recovery,
                      **operation_capabilities()}
            if stream_source is not None:
                result.update(streaming={'auto_above_positions': 200000, 'single_sheet': True,
                                         'aggregates': ['count', 'sum', 'mean', 'min', 'max']})
            if audit is not None:
                result.update(metric_integrity_version=1, quality_options=['business_key', 'required_fields'])
        elif args.cleanup:
            require(args.cleanup.startswith('compute_cleanup_'), 'Expected the original compute cleanup receipt')
            result = cleanup.finalize_cleanup(bare_name(args.cleanup))
        else:
            dependencies()
            query = load_query(args.query)
            # Providers may use the validated source identity and query to check field coverage.
            def read_source(spec):
                return load(spec, recovery, query) if pass_query else load(spec, recovery)

            from tabular_stream import stream_bounds, stream_compute
            bounds = stream_bounds(query) if stream_source is not None else None
            if bounds:
                require(not recovery, 'Streaming does not allow XML recovery')
                result = stream_compute(query, bounds, stream_source)
            elif audit is not None:
                audit.configure(query)
                result = compute(query, read_source, audit=audit)
            else:
                result = compute(query, read_source)
            if args.output_temp:
                protected = {spec['file'] for spec in query['sources'].values()}
                if args.query:
                    protected.add(args.query)
                result = publish_temporary(args.output_temp, encode(result, MAX_RESULT_BYTES), result, sorted(protected), cleanup)
        data = encode(result, MAX_STDOUT_BYTES)
        sys.stdout.buffer.write(data)
        if result.get('cleanup_complete') is False:
            return 1
        return 3 if result.get('partial') is True else 0
    except (LookupDiagnosticError, TypeConversionDiagnosticError) as exc:
        error = {'status': 'error', 'error': str(exc)[:1000], 'diagnostics': exc.diagnostics}
    except (ValueError, OSError, OverflowError, TypeError, ImportError, KeyError, AttributeError, RecursionError,
            DecimalException, RuntimeError, BadZipFile) as exc:
        error = {'status': 'error', 'error': str(exc)[:1000]}
    sys.stdout.buffer.write(encode(error, MAX_STDOUT_BYTES))
    print('compute failed', file=sys.stderr)
    return 1
