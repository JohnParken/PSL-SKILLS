"""Confirm non-overlapping sheet regions and reconcile stored totals in one bounded request."""
from contextlib import ExitStack
from decimal import Context, Decimal, DecimalException, Inexact, localcontext

from tabular_compute_query import QUERY_SCHEMA, blank, metric_number, fields, labels, marker_kind, require
from tabular_controls import ADDRESS, Catalog, FormulaAudit
from tabular_regions import scan_regions
from tabular_stream import BLOCK_CELLS, StreamTotals, _layout, _letter, data_blocks, stream_bounds


class Control:
    """An exact running sum whose uncertainty survives missing operands."""

    def __init__(self):
        self.amount = Decimal(0)
        self.rows = 0
        self.unknown = False
        self.start = None
        self.intervals = []
        self.truncated = False

    def add(self, row, value):
        """Count real operands and distinguish empty values from zero."""
        if self.start is None:
            self.start = row
        self.rows += 1
        if self.intervals and self.intervals[-1][1] == row-1:
            self.intervals[-1] = (self.intervals[-1][0], row)
        elif len(self.intervals) < 256:
            self.intervals.append((row, row))
        else:
            self.truncated = True
        if value is None:
            self.unknown = True
        else:
            self.amount += value


class SummaryCheck:
    """Check a segment since the last subtotal and the cumulative detail independently."""

    def __init__(self, item, index, audit):
        self.item = item
        self.index = index
        self.audit = audit
        self.key_sink = None
        self.key_error = None
        self.levels = item.get('levels', [])
        self.controls = [Control() for _ in range(max(1, len(self.levels)))]
        self.by_level = {}
        self.total = Control()
        self.counts = dict(balanced=0, mismatch=0, unverified=0)
        self.examples = []
        self.problems = []
        self.references = dict(matched=0, mismatch=0, unverified=0, examples=[])

    def observe(self, row, names, cells, gaps, current):
        """Observe original operands before exclusion, retaining state across stream blocks."""
        columns = list(names.values())
        marker = cells[columns.index(self.item['marker'])][0]
        value = cells[columns.index(self.item['column'])][0]
        if not gaps and all(isinstance(cell[0], str) and cell[0].strip() == name for name, cell in zip(columns, cells)):
            return
        kind = marker_kind(marker, self.item.get('confirmed_labels', []))
        require(kind != 'possible_section_rows', f'Unconfirmed summary label at row {row}')
        if kind:
            label = marker.strip()
            level = next((i for i, group in enumerate(self.levels) if label in group), None)
            if level is None and (label.endswith('小计') or label == '本页合计' or label in self.item.get('section_labels', [])):
                level = 0
            control = self.total if level is None else self.controls[level]
            letter = list(names)[columns.index(self.item['column'])]
            formula = current.get(self.index, (None, None, False))[2]
            report, computed = self.audit.check(row, formula, control)
            if formula or report:
                self.reference(row, letter, formula, control, report)
            if report is None:
                computed = None if control.unknown or not control.rows else control.amount
            self.check(row, label, value, level, control, computed)
            if level is not None:
                for position in range(level+1):
                    self.controls[position] = Control()
            return
        if not gaps and all(blank(cell[0]) for cell in cells):
            return
        operand = None if blank(value) else metric_number(value)
        if self.key_sink:
            store, source, positions, size = self.key_sink
            key = [None if current.get(col, (None, None, False))[2] else cells[pos][0] for pos, col in positions]
            store.add(source, row, key[:size], operand, line=key[size:] or None)
        self.audit.add(row, cells, value)
        for control in (*self.controls, self.total):
            control.add(row, operand)

    def reference(self, row, letter, formula, control, report):
        """Check actual physical detail intervals, independently from the saved result."""
        from tabular_sumrefs import check_sum
        if report is None:
            if control.truncated:
                report = dict(status='unverified', reason='detail_interval_limit')
            else:
                report = check_sum(formula if isinstance(formula, str) else None, letter, control.intervals)
        self.references[report['status']] += 1
        if report['status'] != 'matched' and len(self.references['examples']) < 3:
            self.references['examples'].append(dict(cell=letter+str(row), **report))

    def check(self, row, label, value, level, control, expected):
        """Report signed stored-minus-computed differences without rounding or tolerances."""
        try:
            saved = metric_number(value)
        except ValueError:
            saved = None
        difference = None if saved is None or expected is None else saved - expected
        state = 'unverified' if difference is None else 'mismatch' if difference else 'balanced'
        self.counts[state] += 1
        if self.levels:
            key = 'cumulative' if level is None else str(level+1)
            counts = self.by_level.setdefault(key, dict(balanced=0, mismatch=0, unverified=0))
            counts[state] += 1
        target = self.examples if state == 'balanced' else self.problems
        if len(target) < 3:
            entry = dict(row=row, label=label[:60], scope='section' if level is not None else 'cumulative', level=None if level is None else level+1,
                         first_detail_row=control.start, detail_rows=control.rows, status=state)
            for key, amount in [('stored', saved), ('computed', expected), ('difference', difference)]:
                entry[key] = None if amount is None else str(amount)
            target.append(entry)

    def report(self):
        """Prioritize contradictions over matched examples."""
        examples = (self.problems + self.examples)[:3]
        return dict(**self.counts, by_level=self.by_level, examples=examples, truncated=sum(self.counts.values()) > len(examples))


def _report(item, query, check, result):
    """Keep row reconciliation separate from the workbook's own control totals."""
    source = result['sources']['f']
    require(source['sha256'] == query['sources']['f']['sha256'], 'Workbook changed during batch')
    detail = source.get('detail_rows', {})
    checks = check.report()
    if check.audit.expected:
        check.references['unverified'] += len(check.audit.expected)
        check.references['missing_expected_rows'] = sorted(check.audit.expected)[:3]
    amount = result['groups'][0]['values']['amount']['raw'] if result['groups'] else None
    integrity = result['metric_integrity']['amount']
    if amount is not None and not check.total.unknown:
        require(Decimal(amount) == check.total.amount, 'Detail sum differs from independent row control')
    reasons = list(result['review_reasons'])
    for reason, count in [('summary_mismatch', checks['mismatch']), ('summary_unverified', checks['unverified']),
                          ('cached_formula', source['formula_caches_used']), ('gap_cells', source['gap_cells']),
                          ('missing_operands', check.total.unknown), ('no_sum', amount is None)]:
        if count:
            reasons.append(reason)
    for key in ('mismatch', 'unverified'):
        if check.references[key]:
            reasons.append('formula_reference_' + key)
    review = bool(reasons or result['review_required'] or not result['safe_for_automatic_handoff'])
    return dict(status='partial' if review else 'ok', review_required=review, column=item['column'], matched_rows=result['matched_rows'],
                valid_rows=integrity['valid_rows'], excluded_rows=detail.get('excluded_rows', 0), repeated_headers=detail.get('repeated_header_rows', 0),
                sum=amount, reconciliation=result['reconciliation']['status'], summary_checks=checks, formula_checks=check.references,
                formula_caches_used=source['formula_caches_used'],
                gap_cells=source['gap_cells'], review_reasons=reasons, missing_operands=check.total.unknown)


class Metric:
    """Keep a separate typed aggregate and control for each requested measure."""

    def __init__(self, region, column, resources):
        item = region.item
        self.item = dict(item, column=column)
        self.error = None
        self.spec = dict(region.source, header_rows=region.header, types={column: 'decimal'})
        self.query = {'schema_version': QUERY_SCHEMA, 'from': 'f', 'sources': {'f': self.spec},
                      'detail_policy': dict(column=item['marker'], mode='exclude', confirmed_labels=item.get('confirmed_labels', [])),
                      'aggregates': {'amount': dict(op='sum', column=column)}}
        index = region.bounds[1]+region.names.index(column)
        audit = FormulaAudit(region.catalog, region.layout[1], _letter(index), region.bounds, item.get('expected_formulas', {}))
        self.check = SummaryCheck(self.item, index, audit)
        source = (region.book.prefix if region.book else ()) + (region.source['sheet'], item['range'], column)
        keys, line = region.book.columns.get(source, ([], [])) if region.book else ([], [])
        if keys and not all(key in region.names for key in keys + line):
            self.check.key_error = 'Unknown ledger key field'
        elif keys:
            positions = [(region.names.index(key), region.bounds[1]+region.names.index(key)) for key in keys + line]
            self.check.key_sink = region.book.store, source, positions, len(keys)
        self.totals = StreamTotals(self.query, resources)
        resources.callback(self.totals.distinct.close)
        self.evidence = dict(region.meta, execution='streaming', fill_merged=[], field_integrity={}, stored_rows=0,
                             formula_caches_used=0, gap_cells=0, gap_examples=[], formula_cache_basis='stored; freshness unverified')

    def consume(self, region, end):
        """Reuse the ordinary stream parser, conversion rules and integrity checks."""
        if self.error is not None:
            return
        rows = iter(region.buffer)
        first, cells = next(rows, (None, {}))
        schema, names, starts = region.layout
        layout = (schema, names, starts.copy(), first, cells)
        bounds = (region.next_row, region.bounds[1], end, region.bounds[3])
        try:
            for frame, names, gaps in data_blocks(rows, layout, bounds, self.spec, self.evidence, self.query, self.check.observe):
                self.totals.consume(frame, names, gaps, self.evidence)
        except (ValueError, OverflowError, DecimalException) as exc:
            self.error = str(exc)[:300]

    def finish(self, expected):
        """Isolate invalid values without substituting zero or publishing a partial sum."""
        if self.error is None:
            try:
                result = self.totals.finish(self.evidence, expected, None)
                report = _report(self.item, self.query, self.check, result)
                if self.check.key_error:
                    report.update(key_error=self.check.key_error, review_required=True, status='partial')
                    report['review_reasons'].append('missing_business_key_column')
                return report
            except (ValueError, OverflowError, DecimalException) as exc:
                self.error = str(exc)[:300]
        return dict(status='error', column=self.item['column'], review_required=True, error=self.error)


class Selection:
    """Buffer at most a block of selected cells per disjoint region."""

    def __init__(self, request, item):
        fields(item, ('range', 'marker'), ('column', 'columns', 'confirmed_labels', 'section_labels', 'levels', 'expected_formulas'))
        require(('column' in item) != ('columns' in item), 'Use either column or columns')
        self.columns = item['columns'] if 'columns' in item else [item['column']]
        require(isinstance(self.columns, list) and 1 <= len(self.columns) <= 8, 'Expected 1 to 8 measure columns')
        require(isinstance(item['range'], str), 'Expected a physical range')
        self.source = dict(file=request['file'], sheet=request['sheet'], sha256=request['sha256'], range=item['range'])
        self.bounds = stream_bounds({'from': 'f', 'sources': {'f': self.source}, 'streaming': True})
        require(self.bounds[3] <= 256, 'Range exceeds discovery width')
        confirmed = item.get('confirmed_labels', [])
        sections = item.get('section_labels', [])
        require(isinstance(confirmed, list) and len(confirmed) <= 128 and all(isinstance(s, str) and marker_kind(s) for s in confirmed),
                'Invalid confirmed_labels')
        require(isinstance(sections, list) and len(sections) <= 128 and all(isinstance(s, str) and marker_kind(s, confirmed) == 'total_rows' for s in sections),
                'Confirm custom section_labels first')
        levels = item.get('levels', [])
        require(isinstance(levels, list) and len(levels) <= 6 and all(isinstance(group, list) and 1 <= len(group) <= 32 for group in levels), 'Invalid levels')
        flat = [label for group in levels for label in group]
        require(all(isinstance(label, str) and marker_kind(label) and label.strip() == label for label in flat)
                and len(set(flat)) == len(flat) and not set(flat).intersection(sections), 'Duplicate or invalid level labels')
        formulas = item.get('expected_formulas', {})
        require(isinstance(formulas, dict) and len(formulas) <= 32 and all(isinstance(text, str) and len(text) <= 8192 for text in formulas.values()),
                'Invalid expected_formulas')
        self.item = dict(item, confirmed_labels=list(dict.fromkeys(confirmed+flat)))
        require(len(set(confirmed)) == len(confirmed) and len(self.item['confirmed_labels']) <= 128, 'Duplicate or excessive labels')
        self.book = self.catalog = None
        self.metrics = []
        self.buffer = []
        self.block_limit = BLOCK_CELLS // len(request['regions'])
        self.text_limit = 1048576 // len(request['regions'])
        self.text_size = 0
        self.error = None
        self.names = []
        self.header = self.layout = self.next_row = self.meta = None

    def begin(self, dispatch, band):
        """Use the same merge and header rules as the ordinary stream reader."""
        top, left, bottom, right = self.bounds
        self.catalog = dispatch.catalog
        self.book = dispatch.book
        self.header = band.header
        self.names = band.labels
        labels([self.item['marker'], *self.columns], self.names)
        merges = [area for area in dispatch.merges if area[0] <= bottom and area[2] >= top and area[1] <= right and area[3] >= left]
        self.meta = dict(self.source, date_system=dispatch.epoch, source_status=dispatch.source_status, coverage='selected_range_only', _merges=merges)
        rows = band.header_rows
        letters = [_letter(col) for col in range(left, right+1)]
        try:
            layout = _layout(iter(rows), self.bounds, {'header_rows': self.header}, self.meta, letters)
            self.layout = layout[:3]
            require(list(layout[1].values()) == self.names, 'Header selection changed')
            measures = {_letter(left+self.names.index(column)) for column in self.columns}
            for ref in self.item.get('expected_formulas', {}):
                match = ADDRESS.fullmatch(ref)
                require(match and match[1] in measures and band.last < int(match[2]) <= bottom, 'Expected formula must address a selected measure')
            self.next_row = band.last+1
            self.metrics = [Metric(self, column, dispatch.resources) for column in self.columns]
        except ValueError as exc:
            self.error = str(exc)[:300]

    def push(self, row, cells):
        """Feed one physical row to every measure without reopening the workbook."""
        _, left, bottom, right = self.bounds
        if not self.metrics or not self.next_row <= row <= bottom:
            return
        selected = {col: cell for col, cell in cells.items() if left <= col <= right}
        if selected:
            self.buffer.append((row, selected))
            self.text_size += sum(len(part) for cell in selected.values() for part in (cell[0], cell[2]) if isinstance(part, str))
        if (row-self.next_row+1)*(right-left+1) >= self.block_limit or self.text_size >= self.text_limit or row == bottom:
            self.flush(row)

    def flush(self, end):
        """Copy only the mutable merge index for each independent measure."""
        schema, names, starts = self.layout
        for metric in self.metrics:
            metric.consume(self, end)
        self.layout = (schema, names, {row: spans for row, spans in starts.items() if row > end})
        self.buffer.clear()
        self.text_size = 0
        self.next_row = end+1

    def finish(self, candidate):
        """Reject unconfirmed boundaries before any result is released."""
        require(candidate and not candidate['columns_truncated'] and candidate['columns'] == self.names, 'Expected exact discovered range and headers')
        if self.error is not None:
            return dict(range=self.item['range'], status='error', review_required=True, error=self.error)
        require(self.metrics and self.next_row == self.bounds[2]+1, 'Incomplete batch coverage')
        expected = self.bounds[2]-self.meta['header_rows'][1]
        entries = [metric.finish(expected) for metric in self.metrics]
        if 'column' in self.item:
            return dict(range=self.item['range'], **entries[0])
        review = any(entry['review_required'] for entry in entries)
        return dict(range=self.item['range'], status='partial' if review else 'ok', review_required=review, metrics=entries)


class Dispatch:
    """Validate the plan before opening the one shared source iterator."""

    def __init__(self, request, resources, book=None):
        self.book = book
        self.expected = [text for item in request['regions'] if isinstance(item, dict) and isinstance(item.get('expected_formulas'), dict) for text in item['expected_formulas'].values()]
        self.digest = request['sha256']
        self.resources = resources
        self.selections = []
        self.merges = []
        self.epoch = self.source_status = self.catalog = None
        for item in request['regions']:
            selection = Selection(request, item)
            top, left, bottom, right = selection.bounds
            for other in self.selections:
                first, low, last, high = other.bounds
                require(bottom < first or last < top or high < left or right < low, 'Duplicate or overlapping regions')
            self.selections.append(selection)
        require(sum(len(part.columns) for part in self.selections) <= 16, 'Expected at most 16 measures')

    def bind(self, evidence):
        """Keep source details through EOF without retaining worksheet rows."""
        self.catalog = evidence.get('_catalog') or Catalog()
        self.epoch = evidence['date_system']
        self.merges = evidence.get('_merges', [])
        self.source_status = evidence.get('source_status', 'selected_sheet_only')

    def accept(self, number, cells, _following, active):
        """Attach only to a detected header at the requested physical position."""
        for part in self.selections:
            top, left, _, right = part.bounds
            if number == top:
                for band in active:
                    if (band.top, band.left, band.right) == (top, left, right):
                        part.begin(self, band)
                        break
            part.push(number, cells)


def batch(request, stream_source, probe, *, book=None, writer=None):
    """Confirm the entire batch before publishing any independently verified metrics."""
    if isinstance(request, dict) and ('sheets' in request or 'workbooks' in request):
        from tabular_ledger import workbook_batch
        return workbook_batch(request, lambda plan, shared: batch(plan, stream_source, probe, book=shared), writer)
    require(writer is None, "Difference reports require workbook ledgers")
    fields(request, ('file', 'sheet', 'sha256', 'regions'))
    require(isinstance(request['regions'], list) and 1 <= len(request['regions']) <= 8, 'Expected 1 to 8 regions')
    require(all(isinstance(request[key], str) and request[key] for key in ('file', 'sheet', 'sha256')), 'Expected workbook, sheet and digest')
    with ExitStack() as resources, localcontext(Context(prec=4096)) as context:
        context.traps[Inexact] = True
        dispatch = Dispatch(request, resources, book)
        inventory = scan_regions(request['file'], request['sheet'], stream_source, probe, batch=dispatch)
        require(inventory['sha256'] == request['sha256'] and inventory['sheet'] == request['sheet'], 'Workbook or sheet changed; repeat --regions')
        candidates = {entry['range']: entry for entry in inventory['regions']}
        results = [part.finish(candidates.get(part.item['range'])) for part in dispatch.selections]
    review = inventory['partial'] or any(entry['review_required'] for entry in results)
    return dict(schema_version='tabular_batch_v1', status='partial' if review else 'ok', partial=review,
                file=request['file'], sheet=request['sheet'], sha256=request['sha256'], coverage='requested_regions_only',
                discovered_count=inventory['region_count'], discovery_partial=inventory['partial'], regions=results,
                shared_data_passes=1, review_required=review, safe_for_automatic_handoff=False)
