"""Bounded CLI transport and registered temporary files for calculation."""
import argparse
from contextlib import ExitStack
from tabular_pages import PageWriter, publish_pages, read_page
from decimal import Decimal, DecimalException
import hashlib
import json
import os
import secrets
import stat
import sys
from zipfile import BadZipFile

from tabular_guidance import SelectionError, expectations, recommend, review
from tabular_compute import LookupDiagnosticError, compute, operation_capabilities
from tabular_compute_query import QUERY_SCHEMA, HeaderSelectionError, TypeConversionDiagnosticError, normalize_query, require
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
                if isinstance(value, dict) and value.get('schema_version') in ('tabular_batch_v1', 'tabular_workbook_batch_v1', 'tabular_multi_batch_v1'):
                    raise ValueError('Batch exceeds 32 KiB; split the plan into fewer regions')
                if isinstance(value, dict) and value.get('schema_version') == 'tabular_preview_v1':
                    raise ValueError('Preview exceeds 32 KiB stdout budget; reduce --range')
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
            'review_reasons': result['review_reasons'], 'review_required': result['review_required'], 'safe_for_automatic_handoff': result['safe_for_automatic_handoff'],
            'matched_rows': result['matched_rows'], 'reconciliation_status': result['reconciliation']['status'],
            'result_file': name, 'sha256': digest, 'bytes': len(data), 'cleanup_manifest': manifest,
            'archive_status': 'not_required'}


def main(load, dependencies, cleanup, argv, *, allow_recovery=False, pass_query=False, audit=None, stream_source=None, probe=None):
    """Run a spreadsheet provider's common compute command."""
    parser = argparse.ArgumentParser(prog='compute', description=__doc__)
    parser.add_argument('--query', help='Bare query filename; stdin by default')
    parser.add_argument('--output-temp', help='New temporary JSON filename')
    parser.add_argument('--output-differences', help='Complete one-to-one exception register in a new .jsonl file')
    parser.add_argument('--output-pages', help='Registered, SHA-256 bound grouped .jsonl result')
    parser.add_argument('--expected-sha256')
    parser.add_argument('--start', type=int)
    parser.add_argument('--limit', type=int)
    special = parser.add_mutually_exclusive_group()
    parser.add_argument('--sheet', help='Worksheet for probe, regions or preview')
    parser.add_argument('--range', dest='selection', help='Small A1 rectangle for --preview')
    special.add_argument('--review', action='store_true', help='Check a query and optional controls without publishing groups')
    parser.add_argument('--intent', choices=('content', 'cells', 'statistics', 'trust'), help='Choose a next step with --probe')
    special.add_argument('--batch', metavar='PLAN.json', help='Reconcile selected regions on up to 8 files and 8 sheets per file')
    special.add_argument('--business', metavar='WORKBOOK', help='Inspect header paths, units, periods and identifier risks')
    parser.add_argument('--header-rows', help='Physical rows for --business, e.g. 2:3')
    parser.add_argument('--base-date', help='ISO reference date for --business')
    special.add_argument('--trust', metavar='WORKBOOK', help='Page through formula checks and cell gaps in a physical range')
    special.add_argument('--preview', metavar='WORKBOOK', help='Inspect up to 256 cells with physical coordinates')
    special.add_argument('--regions', metavar='WORKBOOK', help='Scan a sheet for business regions and summary markers')
    special.add_argument('--probe', metavar='WORKBOOK', help='Discover candidate ranges without aggregating')
    special.add_argument('--capabilities', action='store_true')
    special.add_argument('--read-page', metavar='RESULT.jsonl')
    special.add_argument('--cleanup', metavar='CLEANUP_MANIFEST')
    if allow_recovery:
        parser.add_argument('--recover-xml', action='store_true', help='Allow bounded partial worksheet recovery with lxml')
    args = parser.parse_args(argv)
    try:
        recovery = getattr(args, 'recover_xml', False)
        require(args.intent is None or args.probe is not None, '--intent requires --probe')
        if args.review:
            require(audit is not None and not (args.output_pages or args.output_temp or args.output_differences or recovery), 'Review does not publish results or recover XML')
        if args.output_differences is not None:
            require(args.output_differences and stream_source and not (args.output_pages or args.output_temp or args.read_page or args.capabilities or args.cleanup or recovery),
                    'Use --output-differences FILE.jsonl separately from other output modes')
        require(not (args.output_pages and args.output_temp), 'Choose one calculation output mode')
        require(args.business is not None or args.header_rows is None and args.base_date is None, 'Header rows and base date require --business')
        if args.read_page or args.trust is not None or args.business is not None:
            require(not (args.query or args.output_temp or args.output_pages or recovery), 'Read pages separately from calculation')
        else:
            require(args.expected_sha256 is None and args.start is None and args.limit is None, 'Page arguments require --read-page or --trust or --business')
        if args.capabilities or args.cleanup:
            require(not (args.query or args.output_temp or args.output_pages or recovery), 'Capabilities and cleanup do not accept query options')
        inspection = any(option is not None for option in (args.preview, args.regions, args.probe, args.trust, args.business))
        require(args.sheet is None or inspection, '--sheet requires --probe, --regions, --preview or --trust or --business')
        require(args.selection is None or args.intent is not None or args.preview is not None or args.trust is not None or args.business is not None,
                '--range requires --preview or --trust or --business')
        if args.batch is not None:
            from tabular_batch import batch
            require(probe and stream_source and all(option is None for option in (args.query, args.output_pages, args.output_temp))
                    and not recovery, 'Use --batch separately')
            dependencies()
            plan = load_query(args.batch)
            if args.output_differences:
                from tabular_ledger import ledger_summary
                with ExitStack() as resources:
                    writer = PageWriter(resources)
                    report = batch(plan, stream_source, probe, writer=writer)
                    meta = ledger_summary(plan, report, writer.count)
                    protected = [args.batch, *meta['sources']]
                    result = publish_pages(args.output_differences, writer, meta, protected, cleanup)
            else:
                result = batch(plan, stream_source, probe)
        elif inspection:
            require(probe and stream_source and not (args.query or args.output_pages or args.output_differences or args.output_temp or recovery),
                    'Use inspection separately from calculation')
            dependencies()
            if args.business is not None:
                from tabular_business import business_page
                result = business_page(args, stream_source)
            elif args.trust is not None:
                from tabular_formula import trust_page
                result = trust_page(args, stream_source)
            elif args.preview is not None:
                from tabular_preview import preview
                require(args.sheet and args.selection, '--preview requires --sheet and --range')
                result = preview(args.preview, args.sheet, args.selection, stream_source)
            elif args.regions is not None:
                from tabular_regions import scan_regions
                result = scan_regions(args.regions, args.sheet, stream_source, probe)
            else:
                result = probe(args.probe, args.sheet)
                if args.intent:
                    recommend(result, args.intent, args.selection, args.sheet)
        elif args.read_page:
            result = read_page(args.read_page, args.expected_sha256, args.start if args.start is not None else 0, args.limit if args.limit is not None else 100)
        elif args.capabilities:
            result = {'interface_version': 1, 'query_schema': QUERY_SCHEMA, 'result_schema': RESULT_SCHEMA,
                      'probe': bool(probe), 'preview_max_cells': 256, 'regions': True, 'keyed_ledgers': True, 'dynamic_criteria': True,
                      'batch_max_files': 8, 'ledger_pages': True, 'split_ledgers': True, 'batch_max_sheets': 8, 'ledger_checks': True, 'conditional_summary_checks': True,
                      'batch_max_regions': 8, 'batch_max_metrics': 16, 'sum_reference_checks': True, 'external_period_change': True,
                      'header_row_count': True, 'comparison_default_count': True, 'difference_reports': bool(stream_source),
                      'supports_temporary_json': True, 'supports_xml_recovery': allow_recovery,
                      **operation_capabilities()}
            if stream_source is not None:
                result.update(streaming={'auto_above_positions': 200000, 'single_sheet': True, 'external_groups': True, 'paged_output': True,
                                         'lookups': ['many_to_one', 'one_to_one'], 'external_distinct': True,
                                         'max_header_rows': 64, 'fill_merged': True,
                                         'aggregates': ['count', 'count_distinct', 'sum', 'mean', 'min', 'max']})
            if audit is not None:
                result.update(review=True, probe_intents=True, business_types=['amount', 'identifier', 'period'], business_max_positions=200000, business_page_max_columns=6)
                result.update(trust_page_max_items=24, formula_policies=['cached', 'reject', 'verified', 'recover_safe'], formula_check_max_positions=200000,
                              metric_integrity_version=1, quality_options=['business_key', 'required_fields'])
        elif args.cleanup:
            require(args.cleanup.startswith('compute_cleanup_'), 'Expected the original compute cleanup receipt')
            result = cleanup.finalize_cleanup(bare_name(args.cleanup))
        else:
            dependencies()
            query = load_query(args.query)
            from tabular_guidance import SummaryRows
            expected = expectations(query) if args.review else None
            scan = SummaryRows(query) if args.review else None
            query = normalize_query(query)
            # Providers may use the validated source identity and query to check field coverage.
            from tabular_units import is_business
            from tabular_formula import STRICT, checked_frame
            fingerprints = {}

            def read_source(spec):
                if spec.get('formulas') in STRICT or is_business(spec):
                    require(not recovery, 'Formula verification or business conversion does not allow permissive XML recovery')
                    return checked_frame(spec, query, audit, stream_source, fingerprints)
                frame, meta = load(spec, recovery, query) if pass_query else load(spec, recovery)
                if 'sha256' in meta:
                    require(fingerprints.setdefault(spec['file'], meta['sha256']) == meta['sha256'], 'Workbook changed between sources')
                return frame, meta

            from tabular_stream import stream_bounds, stream_compute
            bounds = stream_bounds(query, binary_provider=allow_recovery) if stream_source is not None else None
            with ExitStack() as resources:
                writer = PageWriter(resources)
                if args.output_differences:
                    require(not any(source.get('formulas') in STRICT or is_business(source) for source in query['sources'].values()), 'Difference export requires saved values')
                    from tabular_differences import differences
                    require(bounds is not None, 'Difference reports require streaming and explicit source ranges')
                    result = differences(query, stream_source, writer)
                elif bounds:
                    require(not recovery, 'Streaming does not allow XML recovery')
                    result = stream_compute(query, bounds, stream_source, sink=writer, inspect_rows=scan)
                elif audit is not None:
                    audit.configure(query)
                    result = compute(query, read_source, audit=audit, inspect_rows=scan)
                else:
                    result = compute(query, read_source, inspect_rows=scan)
                result = review(query, result, expected, scan) if args.review else _deliver(args, query, result, writer, cleanup)
        data = encode(result, MAX_STDOUT_BYTES)
        sys.stdout.buffer.write(data)
        if result.get('cleanup_complete') is False:
            return 1
        return 3 if result.get('partial') is True else 0
    except (LookupDiagnosticError, TypeConversionDiagnosticError, HeaderSelectionError, SelectionError) as exc:
        error = {'status': 'error', 'error': str(exc)[:1000], 'diagnostics': exc.diagnostics}
    except (ValueError, OSError, OverflowError, TypeError, ImportError, KeyError, AttributeError, RecursionError,
            DecimalException, RuntimeError, BadZipFile) as exc:
        error = {'status': 'error', 'error': str(exc)[:1000]}
    sys.stdout.buffer.write(encode(error, MAX_STDOUT_BYTES))
    print('compute failed', file=sys.stderr)
    return 1

def _deliver(args, query, result, writer, cleanup):
    """Prefer complete inline results, with automatic paging for oversized group output."""
    protected = {spec['file'] for spec in query['sources'].values()}
    if args.query:
        protected.add(args.query)
    if args.output_differences:
        return publish_pages(args.output_differences, writer, result, sorted(protected), cleanup)
    if args.output_temp:
        require(writer.stream is None, 'External group output requires --output-pages FILE.jsonl')
        return publish_temporary(args.output_temp, encode(result, MAX_RESULT_BYTES), result, sorted(protected), cleanup)
    if not args.output_pages and writer.stream is None:
        try:
            encode(result, MAX_STDOUT_BYTES)
            return result
        except ValueError as exc:
            if 'stdout budget' not in str(exc) or 'groups' not in result or 'pivot' in result:
                raise
    require('groups' in result and 'pivot' not in result, 'Paged output requires grouped results without pivot')
    rows = result.pop('groups')
    if not writer.count:
        for row in rows:
            writer.add(row)
    name = args.output_pages or 'compute_groups_' + secrets.token_hex(12) + '.jsonl'
    return publish_pages(name, writer, result, sorted(protected), cleanup)
