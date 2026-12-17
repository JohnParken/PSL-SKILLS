"""Isolate workbook snapshots, then reconcile totals and the requested key relationships."""
from contextlib import ExitStack
from decimal import Context, Decimal, DecimalException, Inexact, localcontext
import re
from zipfile import BadZipFile

from tabular_compute_query import fields, require
from tabular_package import Workbook
from tabular_result_input import bare_name

SOURCE_ERRORS = (ValueError, OSError, OverflowError, DecimalException, BadZipFile)
COORDINATES = ('file', 'sheet', 'range', 'column')


def _ref(ref, allowed, multi):
    names = COORDINATES if multi else COORDINATES[1:]
    fields(ref, names)
    key = tuple(ref[name] for name in names)
    require(all(isinstance(v, str) and v for v in key) and key[:-2] in allowed, 'Invalid or undeclared ledger reference')
    return key


def _labels(names):
    require(isinstance(names, list) and 1 <= len(names) <= 8 and all(isinstance(v, str) and v.strip() for v in names)
            and len(set(names)) == len(names), 'Expected 1 to 8 distinct key fields')
    return names


def _references(spec, allowed, columns, multi):
    """A split side must have an independently checkable line identifier."""
    fields(spec, ('total', 'parts'), ('keys', 'cardinality', 'line_keys'))
    require(isinstance(spec['parts'], list) and 1 <= len(spec['parts']) <= 16, 'Expected 1 to 16 ledger parts')
    refs = [_ref(r, allowed, multi) for r in [spec['total'], *spec['parts']]]
    require(len(set(refs)) == len(refs), 'Duplicate ledger reference')
    mode = spec.get('cardinality', 'one_to_one')
    require(mode in ('one_to_one', 'one_to_many', 'many_to_one'), 'Invalid ledger cardinality')
    require(('line_keys' in spec) == (mode != 'one_to_one'), 'Specify line_keys only and always for a split ledger')
    if 'keys' not in spec:
        require('cardinality' not in spec, 'Ledger cardinality requires keys')
        return refs
    keys = _labels(spec['keys'])
    line = _labels(spec['line_keys']) if 'line_keys' in spec else []
    require(not set(keys).intersection(line), 'Line fields must be distinct from parent fields')
    for pos, ref in enumerate(refs):
        split = mode == ('many_to_one' if pos == 0 else 'one_to_many')
        binding = (keys, line if split else [])
        require(ref[-1] not in keys + binding[1] and columns.setdefault(ref, binding) == binding, 'Conflicting keys or amount used as key')
    return refs


def _reconcile(refs, index, store, mode, emit):
    entries = [index.get(ref, {}) for ref in refs]
    unavailable = []
    for ref, entry in zip(refs, entries):
        if (entry.get('sum') is None or entry.get('missing_operands') or entry.get('gap_cells')
                or entry.get('reconciliation') != 'balanced' or entry.get('status') == 'error'):
            unavailable.append(dict(zip(COORDINATES[-len(ref):], ref)))
    extra = {}
    review = any(entry.get('review_required', True) for entry in entries)
    if store is not None:
        if all(entry.get('status') in ('ok', 'partial') and not entry.get('gap_cells') and not entry.get('key_error') for entry in entries):
            detail = store.compare(refs[0], refs[1:], cardinality=mode, emit=emit)
        else:
            detail = dict(status='unverified', reason='source_unavailable')
        extra.update(by_key=detail, cardinality=mode)
        review |= detail['status'] != 'balanced'
    if unavailable:
        return dict(status='unverified', unavailable=unavailable, review_required=True, **extra)
    with localcontext(Context(prec=4096)) as context:
        context.traps[Inexact] = True
        total = Decimal(entries[0]['sum'])
        parts = sum((Decimal(entry['sum']) for entry in entries[1:]), Decimal(0))
        difference = total-parts
    status = 'mismatch' if difference else 'balanced'
    if store is not None:
        extra['amount_status'] = status
        if detail['status'] != 'balanced':
            status = detail['status']
    return dict(status=status, total=str(total), parts=str(parts), difference=str(difference),
                review_required=review or bool(difference), **extra)


def _plans(request):
    multi = 'workbooks' in request
    if multi:
        fields(request, ('workbooks',), ('ledgers',))
    books = request.get('workbooks', [request])
    require(isinstance(books, list) and 1 <= len(books) <= 8, 'Expected 1 to 8 workbooks')
    files = set()
    allowed = set()
    for book in books:
        fields(book, ('file', 'sha256', 'sheets'), () if multi else ('ledgers',))
        name = bare_name(book['file'])
        require(name not in files, 'Duplicate workbook')
        files.add(name)
        require(isinstance(book['sha256'], str) and re.fullmatch('[0-9a-f]{64}', book['sha256']), 'Expected full SHA-256')
        sheets = book['sheets']
        require(isinstance(sheets, list) and 1 <= len(sheets) <= 8, 'Expected 1 to 8 sheets')
        for plan in sheets:
            fields(plan, ('sheet', 'regions'))
            sheet = plan['sheet']
            key = (name, sheet) if multi else (sheet,)
            require(isinstance(sheet, str) and sheet.strip() and key not in allowed, 'Duplicate or invalid sheet')
            allowed.add(key)
    ledgers = request.get('ledgers', [])
    require(isinstance(ledgers, list) and len(ledgers) <= 8, 'Expected at most 8 ledger checks')
    columns = {}
    refs = [_references(spec, allowed, columns, multi) for spec in ledgers]
    return books, columns, list(zip(ledgers, refs))


def _read_book(plan, run_sheet, book):
    """Do not publish any source metrics until its immutable snapshot is verified."""
    results = []
    index = {}
    for sheet in plan['sheets']:
        name = sheet['sheet']
        try:
            result = run_sheet(dict(sheet, file=plan['file'], sha256=plan['sha256']), book)
        except SOURCE_ERRORS as exc:
            if 'SHA-256 mismatch' in str(exc) or 'Workbook changed' in str(exc) or 'Workbook or sheet changed' in str(exc):
                raise
            results.append(dict(sheet=name, status='error', error=str(exc)[:240], review_required=True))
            continue
        for region in result['regions']:
            for entry in region.get('metrics', [region]):
                if 'column' in entry:
                    index[book.prefix+(name, region['range'], entry['column'])] = entry
        results.append({key: value for key, value in result.items() if key not in ('schema_version', 'file', 'sha256')})
    require(any('regions' in result for result in results), results[0].get('error', 'No readable sheet'))
    book.verify(plan['file'])
    review = any(entry['review_required'] for entry in results)
    return dict(file=plan['file'], sha256=plan['sha256'], status='partial' if review else 'ok', review_required=review,
                sheets=results, preflight=book.stats), index


def _books(plans, run_sheet, store, columns, multi):
    """Release the package and SST before opening the next file. Keep only small identities."""
    reports = []
    index = {}
    identities = {}
    for plan in plans:
        filename = plan['file']
        try:
            with ExitStack() as stack:
                book = Workbook(stack)
                book.store, book.columns = store, columns
                book.prefix = (filename,) if multi else ()
                report, local = _read_book(plan, run_sheet, book)
                identities[filename] = book.identity
            reports.append(report)
            index.update(local)
        except SOURCE_ERRORS as exc:
            if not multi:
                raise
            reports.append(dict(file=filename, status='error', review_required=True, error=str(exc)[:240]))
    require(bool(identities), 'No readable workbook')
    return reports, index, identities


def _checks(ledgers, index, store, writer):
    for number, (spec, refs) in enumerate(ledgers, 1):
        def emit(row, ledger=number):
            writer.add(dict(row, ledger=ledger))

        before = writer.count if writer else 0
        check = _reconcile(refs, index, store if 'keys' in spec else None, spec.get('cardinality', 'one_to_one'), emit if writer else None)
        if writer:
            require(check['by_key'].get('difference_rows', 0) == writer.count-before, 'Ledger row coverage mismatch')
        yield dict(index=number, **check)


def workbook_batch(request, run_sheet, writer=None):
    """Keep valid files available, but never reconcile an unavailable source as zero."""
    multi = 'workbooks' in request
    plans, columns, ledgers = _plans(request)
    if writer:
        require(ledgers and all('keys' in spec for spec, _ in ledgers), 'Difference pages require keyed ledgers')
    with ExitStack() as resources:
        store = None
        if columns:
            from tabular_keyindex import KeyIndex
            from tabular_store import workspace
            store = KeyIndex(resources.enter_context(workspace()))
        reports, index, identities = _books(plans, run_sheet, store, columns, multi)
        checks = list(_checks(ledgers, index, store, writer))
        for name, identity in identities.items():
            if identity is not None:
                require(Workbook.identity_of(name) == identity, 'Workbook changed during batch')
    review = any(entry['review_required'] for entry in reports+checks)
    result = dict(workbooks=reports) if multi else reports[0]
    result.update(schema_version='tabular_multi_batch_v1' if multi else 'tabular_workbook_batch_v1',
                  status='partial' if review else 'ok', partial=review, review_required=review, safe_for_automatic_handoff=False,
                  coverage='requested_sheets_and_regions_only', ledgers=checks)
    return result


def ledger_summary(plan, result, count):
    """A complete register may contain business discrepancies, never source failures."""
    from tabular_pages import LEDGER_RESULT
    books = result.get('workbooks', [result])
    # A single workbook shares the outer status with its ledger discrepancies.
    require(all(book.get('sheets') and all(sheet['status'] == 'ok' for sheet in book['sheets']) for book in books),
            'Source needs review. Run --batch without --output-differences first')
    sources = {book['file']: dict(sha256=book['sha256'], status='ok') for book in books}
    totals = []
    for check in result['ledgers']:
        detail = check['by_key']
        require('difference_rows' in detail and 'difference' in check, 'Incomplete key comparison')
        totals.append({key: value for key, value in detail.items() if key != 'examples' and isinstance(value, (int, str))})
    require(count == sum(item['difference_rows'] for item in totals), 'Ledger row count mismatch')
    return dict(schema_version=LEDGER_RESULT, status='ok', partial=False, review_required=True, safe_for_automatic_handoff=False,
                review_reasons=['ledger_difference_report_only'], sources=sources, ledgers=plan['ledgers'], group_count=count,
                matched_rows=sum(item['matched'] for item in totals), totals=totals)
