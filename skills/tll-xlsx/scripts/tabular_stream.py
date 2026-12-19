# SPDX-License-Identifier: MIT
"""Bounded fact-table aggregation using the standard query and audit contracts."""
from collections import Counter
from contextlib import ExitStack, closing
from datetime import date
from errno import EACCES, EPERM, EROFS
from heapq import merge
from struct import pack, unpack
from tempfile import TemporaryFile
from decimal import Context, Decimal, Inexact, ROUND_HALF_EVEN, localcontext
import re
import sys

from tabular_compute import (add_buckets, aggregates, apply_lookup, collect_unallocated, group_rows, prepare_metrics, record_original_sums, render_result, scalar, sum_operand, validate_amount)
from tabular_compute_query import (QUERY_SCHEMA, blank, column_names, metric_number, fields, labels, prepare_condition,
                                   prepare_frame, read_source_spec, require, require_metric)
from tabular_store import GroupStore, workspace
from tabular_quality import MetricQuality, required_names, counts_need_review

STREAM_OPS = {'sum', 'count', 'min', 'max', 'mean', 'count_distinct'}
MAX_STREAM_POSITIONS = 16000000
BLOCK_CELLS = 8192


def _letter(index):
    result = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _column(text):
    number = 0
    for char in text:
        number = number * 26 + ord(char) - 64
    return number


def stream_bounds(query, *, binary_provider=False):
    """Route oversized ranges before materializing a workbook or a rectangular frame."""
    require(isinstance(query, dict), 'Expected a calculation query object')
    require(type(query.get('streaming', True)) is bool, 'streaming must be boolean')
    mode = query.pop('streaming', None)
    sources = query.get('sources')
    routed = isinstance(sources, dict) and 1 <= len(sources) <= 16 and query.get('from') in sources
    spec = sources[query['from']] if routed else {}
    selection = spec.get('range') if isinstance(spec, dict) else None
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6}):([A-Z]{1,3})([1-9][0-9]{0,6})', selection or '')
    if not match or mode is False:
        require(not mode, 'Streaming needs a fact source and an explicit A1 range')
        return None
    left, top, right, bottom = match.groups()
    top, left, bottom, right = int(top), _column(left), int(bottom), _column(right)
    size = (bottom - top + 1) * (right - left + 1)
    joins = query.get('lookups', [])
    comparison = isinstance(joins, list) and any(isinstance(j, dict) and 'compare' in j for j in joins)
    large = bottom-top > 10000 and (bool(query.get('group_by')) or binary_provider and size >= 100000)
    for source in sources.values():
        if isinstance(source, dict):
            area = re.fullmatch(r'([A-Z]{1,3})([0-9]{1,7}):([A-Z]{1,3})([0-9]{1,7})', str(source.get('range', '')))
            if area and (int(area[4])-int(area[2]) > 10000 and joins or
                         (int(area[4])-int(area[2])+1)*(_column(area[3])-_column(area[1])+1) > 200000):
                large = True
    supported = (not set(query).intersection(('pivot', 'row_products', 'business_types', 'visible_only', 'exclude_totals'))
                 and all(isinstance(item, dict) and not set(item).intersection(('business_types','visible_only','exclude_totals'))
                         and item.get('formulas') != 'calculate' for item in sources.values())
                 and isinstance(query.get('aggregates'), dict)
                 and all(isinstance(item, dict) and item.get('op') in STREAM_OPS for item in query['aggregates'].values()))
    if not mode and size <= 200000 and not comparison and not (large and supported):
        return None
    require(top < bottom <= 1048576 and left <= right <= 16384 and right-left < 256
            and size <= MAX_STREAM_POSITIONS, 'Invalid streaming range or more than 256 columns / 16000000 positions')
    return top, left, bottom, right


def _layout(iterator, bounds, spec, evidence, letters):
    """Map each header coordinate to one anchor and data spans to their physical start."""
    top, left, bottom, right = bounds
    rows = list(map(int, str(spec['header_rows']).split(':')))
    first, last = rows[0], rows[-1]
    require(top <= first <= last < bottom and last-first < 64, 'Expected 1 to 64 header rows inside selection followed by data')
    header = {}
    number, cells = next(iterator, (None, {}))
    while number is not None and number <= last:
        if number >= first:
            header[number] = cells
        number, cells = next(iterator, (None, {}))
    anchors, starts, ends, vertical = {}, {}, {}, set()
    evidence.update(header_rows=[first, last], header_merge_count=0, inherited_cells=0)
    merges = sorted(evidence.pop('_merges', []))
    for start, low, end, high in merges:
        if end < first:
            continue
        if not (first <= start <= end <= bottom and left <= low <= high <= right):
            if spec.get('file') and spec.get('range') and spec.get('sheet') and evidence.get('sha256') and not spec.get('_include_heading'):
                from tabular_guidance import selection_error
                raise selection_error('Clipped merge in selection', spec, bounds, header, merges, evidence)
            raise ValueError('Clipped merge in selection')
        if start > last:
            require(low == high or start == end, 'Ambiguous rectangular data merge')
            for col in range(low, high+1):
                require(start > ends.get(col, last), 'Overlapping data merges')
                ends[col] = end
            if low == high:
                vertical.add(low)
            starts.setdefault(start, {})[low] = (end, high)
            continue
        require(end <= last, 'Merge crosses header and data')
        evidence['header_merge_count'] += 1
        title = start == end and low == left and high == right and first != last and not spec.get('_include_heading')
        require(not blank(header.get(start, {}).get(low, (None,))[0]), 'Missing merged header anchor')
        for row in range(start, end+1):
            for col in range(low, high+1):
                require((row, col) not in anchors, 'Overlapping merged headers')
                anchors[row, col] = (start, low, title)
    schema = {'columns': []}
    for col, letter in enumerate(letters, left):
        path = []
        for row in range(first, last+1):
            value, reason, formula = header.get(row, {}).get(col, (None, None, False))
            require(not reason and not formula, 'Uncertain streaming header at ' + letter + str(row))
            start, low, title = anchors.get((row, col), (row, col, False))
            require((row, col) == (start, low) or blank(value), 'Conflicting value in merged header')
            if row == start and not title:
                path.append({'value': header.get(start, {}).get(low, (None,))[0], 'cell': _letter(low)+str(start)})
        schema['columns'].append({'column': letter, 'path': path})
    require(any(not blank(token['value']) for item in schema['columns'] for token in item['path']), 'Missing streaming header row')
    names = column_names(schema)
    fill = labels(spec.get('fill_merged', []), set(names.values()))
    require(spec.get('_business') or all(names[_letter(col)] in fill for col in vertical), 'Declare vertical text merges with fill_merged')
    return schema, names, starts, number, cells


def _inherit(current, active, starts, row, evidence):
    """Carry only declared text anchors through their exact vertical merge spans."""
    for col, (end, high) in starts.pop(row, {}).items():
        if high > col:
            for index in range(col+1, high+1):
                item, issue, cached = current.get(index, (None, None, False))
                require(blank(item) and not issue and not cached, 'Conflicting horizontal data merge')
            evidence['horizontal_merges'] = evidence.get('horizontal_merges', 0)+1
            continue
        value, reason, formula = current.get(col, (None, None, False))
        require(isinstance(value, str) and value.strip() and not reason and not formula, 'Merged data anchor must be literal nonempty text')
        active[col] = (end, value)
    for col, (end, value) in list(active.items()):
        if end < row:
            del active[col]
            continue
        previous, reason, formula = current.get(col, (None, None, False))
        require(not reason and not formula and (blank(previous) or previous == value), 'Conflicting merged data at '+_letter(col)+str(row))
        if blank(previous):
            current[col] = (value, None, False)
            evidence['inherited_cells'] += 1


def _blocks(iterator, bounds, spec, evidence, query, observe=None):
    """Account for each declared row once, including physically absent blank rows."""
    _, left, bottom, right = bounds
    letters = [_letter(i) for i in range(left, right+1)]
    from tabular_formula import STRICT, check_rows
    if spec.get('formulas') in STRICT:
        iterator = check_rows(iterator, bounds, spec, evidence)
    from tabular_units import is_business
    if is_business(spec):
        from tabular_business import project
        iterator, layout, _ = project(iterator, bounds, spec, evidence, query)
    else:
        layout = _layout(iterator, bounds, spec, evidence, letters)
    def forward(row, names, values, gaps, _current):
        observe(row, names, values, gaps)
    yield from data_blocks(iterator, layout, (evidence['header_rows'][1]+1, left, bottom, right), spec, evidence, query, forward if observe else None)


def data_blocks(iterator, layout, bounds, spec, evidence, query, observe):
    """Consume a physical interval using an already validated layout and its pending first row."""
    first, left, bottom, right = bounds
    letters = [_letter(i) for i in range(left, right+1)]
    schema, names, starts, number, cells = layout
    required = required_names(query, query['from'], query.get('quality', {}))
    active = {}
    batch, gaps = [], {}
    for row in range(first, bottom+1):
        require(number is None or number >= row, 'Unordered worksheet row')
        current = cells if number == row else {}
        if number == row:
            evidence['stored_rows'] += 1
        _inherit(current, active, starts, row, evidence)
        values = []
        for index, letter in enumerate(letters, left):
            value, reason, formula = current.get(index, (None, None, False))
            if reason:
                require(evidence.get('required_gap_policy') != 'reject' or names[letter] not in required,
                        'Incomplete required operand at '+letter+str(row)+': '+reason)
                gaps.setdefault(row, {})[letter] = reason
                value = None
                evidence['gap_cells'] += 1
                if len(evidence['gap_examples']) < 8:
                    evidence['gap_examples'].append({'cell': letter + str(row), 'reason': reason, 'column_name': names[letter][:80]})
            if formula and names[letter] in required:
                require(spec.get('formulas') != 'reject', 'Formula rejected at '+letter+str(row))
                if 'formula_audit' in evidence:
                    evidence['checked_formula_operands'] = evidence.get('checked_formula_operands', 0) + int(not reason)
                    if formula == 'recovered':
                        evidence['recovered_formula_operands'] = evidence.get('recovered_formula_operands', 0) + 1
                else:
                    evidence['formula_caches_used'] += int(not reason)
            values.append((value, None))
        if observe is not None:
            observe(row, names, values, gaps.get(row), current)
        batch.append((row, values))
        if number == row:
            number, cells = next(iterator, (None, {}))
        if len(batch) * len(letters) >= BLOCK_CELLS or row == bottom:
            frame = prepare_frame(schema, batch, spec, evidence['date_system'], query=query, gaps=gaps, evidence=evidence)
            yield frame, names, gaps
            batch, gaps = [], {}
    require(number is None, 'Unexpected row outside selection')


def _merge_report(target, source):
    """Accumulate counts and bounded examples without retaining any row identity."""
    for key, value in source.items():
        if type(value) is int:
            target[key] = target.get(key, 0) + value
        elif key == 'reasons':
            target[key] = sorted(set(target.get(key, [])) | set(value))
        elif key == 'affected_cell_examples':
            target[key] = list(dict.fromkeys(target.get(key, []) + value))[:4]
        elif key == 'status':
            if target.get(key) != 'unverified':
                target[key] = value
        elif key in ('review_required', 'counts_provisional'):
            target[key] = target.get(key, False) or value
        elif key == 'scope_verified':
            target[key] = target.get(key, True) and value
        elif key != 'message':
            target[key] = value


class ExactKeys:
    """Merge sorted bounded runs of full typed keys without retaining row identities."""

    memory_limit = 16 * 1024**2
    disk_limit = 1024**3

    def __init__(self):
        self.pending = set()
        self.runs = []
        self.files = ExitStack()
        self.memory = 0
        self.written = 0
        self.read_only = False

    def close(self):
        """Release all private task-local files on success or failure."""
        self.files.close()

    @staticmethod
    def encode(value):
        """Match typed_key equality, including signed zero and decimal scale."""
        if isinstance(value, Decimal):
            text = format(value, 'f') if value else '0'
            return b'd' + (text.rstrip('0').rstrip('.') if '.' in text else text).encode()
        if type(value) is str:
            return b's' + value.encode('utf-8')
        if type(value) is date:
            return b't' + value.isoformat().encode()
        require(type(value) in (bool, int), 'Unsupported distinct operand')
        return (b'b' if type(value) is bool else b'i') + str(value).encode()

    def add(self, slot, value):
        """Namespace by group and metric, deduplicating before every spill."""
        token = pack('>I', slot) + self.encode(value)
        require(len(token) <= 4*1024**2+5, 'Distinct token too large')
        if token in self.pending:
            return
        self.pending.add(token)
        self.memory += sys.getsizeof(token) + 96
        if self.memory >= self.memory_limit:
            if not self.read_only:
                self._flush()
            require(self.memory <= 320 * 1024**2, 'Exact distinct needs writable task storage')

    def _flush(self):
        require(len(self.runs) < 128, 'Exact distinct run limit exceeded')
        try:
            stream = self.files.enter_context(TemporaryFile(dir='.', prefix='compute_keys_'))
        except OSError as error:
            if self.runs or error.errno not in (EACCES, EPERM, EROFS):
                raise
            self.read_only = True
            return
        for token in sorted(self.pending):
            self.written += len(token)+4
            require(self.written <= self.disk_limit, 'Exact distinct disk budget exceeded')
            stream.write(pack('>I', len(token)))
            stream.write(token)
        stream.seek(0)
        self.runs.append((stream, len(self.pending)))
        self.pending.clear()
        self.memory = 0

    @staticmethod
    def _read(stream, count):
        for _ in range(count):
            header = stream.read(4)
            require(len(header) == 4, 'Incomplete distinct run')
            size = unpack('>I', header)[0]
            require(5 <= size <= 4*1024**2+5, 'Invalid distinct token length')
            token = stream.read(size)
            require(len(token) == size, 'Incomplete distinct token')
            yield token
        require(not stream.read(1), 'Unexpected trailing distinct data')

    def counts(self, evidence, db=None):
        """Compare full bytes across runs so collisions never affect the total."""
        counts = Counter()
        if db is not None:
            db.execute('CREATE TABLE uniques (slot INTEGER PRIMARY KEY, total INTEGER)')
        streams = [self._read(stream, count) for stream, count in self.runs]
        previous = None
        for token in merge(sorted(self.pending), *streams):
            if token != previous:
                slot = unpack('>I', token[:4])[0]
                if db is not None and counts and slot not in counts:
                    db.executemany('INSERT INTO uniques VALUES (?,?)', counts.items())
                    counts.clear()
                counts[slot] += 1
                previous = token
        evidence['distinct_storage'] = {'runs': len(self.runs), 'temporary_bytes': self.written, 'exact': True}
        if db is not None:
            db.executemany('INSERT INTO uniques VALUES (?,?)', counts.items())
        return counts


class StreamTotals:
    """Retain only per-group sufficient statistics and independent per-block controls."""

    def __init__(self, query, resources, inspect_rows=None):
        self.inspect_rows = inspect_rows
        self.query = query
        self.resources = resources
        self.groups = GroupStore(resources)
        self.disk = None
        self.controls = {}
        self.audit = MetricQuality()
        self.audit.report = {'business_quality': {}, 'group_integrity': {}, 'metric_integrity': {}}
        self.matched = 0
        self.cleaning = Counter()
        self.unavailable = Counter()
        self.columns = set()
        self.buckets = {}
        self.metrics = {}
        self.keys = []
        self.distinct = ExactKeys()
        self.dimensions = {}
        self.sources = {}
        self.indexes = {}
        self.joins = []

    def load_dimensions(self, stream_source):
        """Build bounded, complete dimensions once; keep the large fact table streaming."""
        query = self.query
        joins = query.get('lookups', [])
        require(isinstance(joins, list) and len(joins) <= 16, 'Too many lookups')
        aliases = set(query['sources']) - {query['from']}
        for lookup in joins:
            require(isinstance(lookup, dict) and lookup.get('source') in aliases and lookup.get('cardinality') in ('many_to_one', 'one_to_one'),
                    'Streaming requires many_to_one or one_to_one from separate dimensions')
        require(aliases == {lookup['source'] for lookup in joins}, 'Unused streaming dimension')
        positions = 0
        disk = any(j['cardinality'] == 'one_to_one' or 'compare' in j for j in joins)
        for alias in aliases:
            area = stream_bounds({'from': alias, 'sources': {alias: query['sources'][alias]}, 'streaming': True})
            positions += (area[2]-area[0]+1)*(area[3]-area[1]+1)
            disk |= area[2]-area[0] > 10000
        require(positions <= MAX_STREAM_POSITIONS, 'Dimensions exceed 16000000 positions')
        if disk or positions > 200000:
            from tabular_joins import DiskJoins
            self.disk = DiskJoins(self.resources.enter_context(workspace()), joins)
        for alias in query['sources']:
            if alias not in aliases:
                continue
            require(isinstance(query['sources'][alias], dict), 'Invalid dimension source')
            spec = query['sources'][alias].copy()
            fill = spec.pop('fill_merged', [])
            read_source_spec(spec)
            spec['fill_merged'] = fill
            local = {'from': alias, 'streaming': True, 'sources': {alias: spec}, 'aggregates': {}, 'lookups': joins}
            bounds = stream_bounds(local)
            rows, physical = [], []
            length = 0
            with stream_source(spec, bounds) as (iterator, meta), closing(iterator):
                meta.update(execution='dimension', stored_rows=0, gap_cells=0, gap_examples=[], formula_caches_used=0,
                            formula_cache_basis='stored; freshness unverified', partial=False, status='ok')
                names = {}
                cleaning = Counter()
                for frame, names, gaps in _blocks(iterator, bounds, spec, meta, local):
                    cleaning.update(frame.cleaning_applied or {})
                    needed = required_names(local, alias, {})
                    selected = {col for col, label in names.items() if label in needed}
                    require(not any(selected.intersection(missing) for missing in gaps.values()), 'Incomplete streaming dimension')
                    length += len(frame.index)
                    if self.disk is not None:
                        self.disk.add(alias, frame.to_dict('records'), list(frame.index), set(frame.columns))
                    else:
                        rows.extend(frame.to_dict('records'))
                        physical.extend(frame.index)
                require(names and length == bounds[2]-meta['header_rows'][1], 'Incomplete dimension row coverage')
                needed = required_names(local, alias, {})
                selected = [col for col, label in names.items() if label in needed]
                meta.update(range_integrity={'status': 'unverified' if meta['gap_cells'] else 'complete'}, field_integrity={'status': 'complete', 'required_columns': selected}, dimension_rows=length)
                if cleaning:
                    meta['cleaning_applied'] = dict(cleaning)
                self.dimensions[alias] = rows, set(names.values()), physical
                self.sources[alias] = meta

    def join(self, rows, physical, types):
        """Reuse validated right-side indexes and accumulate missing rows across batches."""
        joins = self.query.get('lookups', [])
        if self.disk is not None:
            self.disk.apply(rows, list(physical), self.columns)
        else:
            evidence = apply_lookup(rows, physical, self.columns, joins, self.dimensions, indexes=self.indexes)
            if not self.joins:
                self.joins = evidence
            else:
                for total, part in zip(self.joins, evidence):
                    total['unmatched_rows'] += part['unmatched_rows']
        for lookup in joins:
            declared = self.query['sources'][lookup['source']].get('types', {})
            types.update({key: declared[val] for key, val in lookup['select'].items() if val in declared})

    def consume(self, frame, names, gaps, evidence):
        """Apply the shared typed predicates and field-level gap audit to a bounded block."""
        query = self.query
        alias = query['from']
        spec = query['sources'][alias]
        audit = MetricQuality()
        audit.filters = self.audit.filters
        audit.selection = self.audit.selection
        audit.configure({'quality': query.get('quality', {})})
        audit.names = names
        audit.dependencies = {name: {letter} for letter, name in names.items()}
        audit.gaps = gaps
        audit.states = {(row, col): reason for row, missing in gaps.items() for col, reason in missing.items()}
        required = required_names(query, alias, audit.quality)
        part = {'field_integrity': {'required_columns': [col for col, name in names.items() if name in required]}}
        diagnostics = {alias: part}
        rows = frame.to_dict('records')
        self.cleaning.update(frame.cleaning_applied or {})
        self.columns = set(frame.columns)
        types = dict(spec.get('types', {}))
        self.join(rows, frame.index, types)
        self.buckets = add_buckets(rows, self.columns, query.get('date_buckets', []))
        predicate = prepare_condition(query['where'], self.columns, column_types=types) if 'where' in query else None
        rows = audit.select(query, rows, frame.index, predicate, diagnostics, types)
        self.keys = labels(query.get('group_by', []), self.columns)
        metrics = prepare_metrics(query['aggregates'], self.columns, column_types=types)
        require(all(m[0] in STREAM_OPS for m in metrics.values()), 'Streaming supports count, count_distinct, sum, mean, min and max only')
        for op, column, _, _ in metrics.values():
            require(op in ('count', 'count_distinct') or column not in evidence.get('fill_merged', []), 'Cannot inherit numeric metric operands')
        policy = validate_amount(query, metrics)
        collect_unallocated(query, metrics, audit, self.audit.unallocated_sums, policy)
        audit.assess(query, rows, metrics, diagnostics, self.columns)
        record_original_sums(rows, metrics, policy, self.audit.original_sums)
        self.metrics = metrics
        if self.inspect_rows:
            self.inspect_rows(rows, self.keys, audit)
        self.matched += len(rows)
        self.unavailable.update(part['unavailable'])
        _merge_report(evidence['field_integrity'], part['field_integrity'])
        for key in ('business_quality', 'group_integrity'):
            _merge_report(self.audit.report[key], audit.report[key])
        for name, report in audit.report['metric_integrity'].items():
            _merge_report(self.audit.report['metric_integrity'].setdefault(name, {}), report)
        controls = aggregates(rows, {name: metric for name, metric in metrics.items() if metric[0] in ('sum', 'count')}, policy)
        for name, value in controls.items():
            self.controls.setdefault(name, None)
            if value is not None:
                self.controls[name] = (self.controls[name] or 0) + value
        for key, members in group_rows(rows, self.keys).items():
            state, seq = self.groups.acquire(key, metrics)
            state[0] += len(members)
            for name, (op, column, condition, _) in metrics.items():
                pair = state[1][name]
                for row in members:
                    if condition and not condition(row):
                        continue
                    value = row[column] if column is not None else 1
                    if blank(value):
                        continue
                    pair[0] += 1
                    if op == 'count_distinct':
                        self.distinct.add(pair[1], value)
                        continue
                    if op == 'count':
                        continue
                    require_metric(value)
                    value = sum_operand(value, column, policy) if op == 'sum' else metric_number(value)
                    if pair[1] is None:
                        pair[1] = value
                    elif op in ('sum', 'mean'):
                        pair[1] += value
                    elif op == 'min':
                        pair[1] = min(pair[1], value)
                    else:
                        pair[1] = max(pair[1], value)

            self.groups.save(state, seq)

    def finish(self, evidence, expected, sink):
        """Finalize weighted means only once and verify the full selected interval."""
        summary = self.audit.report['business_quality']
        require(summary['physical_rows'] + evidence.get('detail_rows', {}).get('excluded_rows', 0) == expected, 'Streaming range incomplete')
        incomplete = evidence['field_integrity']['status'] != 'complete'
        evidence['range_integrity'] = {'status': 'unverified' if evidence['gap_cells'] else 'complete'}
        evidence.update(status='partial' if incomplete else 'ok', partial=incomplete,
                        unavailable=dict(self.unavailable), absent_rows=expected-evidence['stored_rows'])
        if self.cleaning:
            evidence['cleaning_applied'] = dict(self.cleaning)
        summary['review_required'] = incomplete or counts_need_review(summary)
        summary['message'] = ('存在未核实字段，请核对缺口和筛选条件。' if incomplete else '已核对所选范围的行数和统计字段，空白不按零填补。')
        if counts_need_review(summary):
            summary['message'] += '业务键或必填字段有空白或未核实值，请核对填报情况。'
        if self.disk is not None:
            self.joins = self.disk.finish()
            for item in self.joins:
                for field in ('matched_left_total', 'matched_right_total', 'amount_difference'):
                    if field in item:
                        item[field] = scalar(item[field])
        for join in self.joins:
            total = summary['physical_rows']
            require(join.get('fact_rows', total) == total, 'Lookup input row count mismatch')
            join.setdefault('fact_rows', total)
            join.setdefault('matched_rows', total - join['unmatched_rows'])
            require(join['matched_rows'] + join['unmatched_rows'] == total, 'Lookup coverage mismatch')
        evidence['group_storage'] = 'external' if self.groups.db is not None else 'memory'
        counts = Counter()
        bulk = None
        records = []
        if self.groups.db is None:
            records = list(self.final_rows(evidence, counts))
        else:
            from tabular_bulk import BulkRecords
            require(sink is not None, 'Large grouped output needs a paged result sink')
            require(self.query.get('output', {}) in ({}, {'layout': 'groups'}), 'Use groups output for external aggregation')
            bulk = BulkRecords(self.groups.db, self.query, self.metrics, self.keys, self.buckets)
            bulk.prepare(self.final_rows(evidence, counts), self.controls, self.query.get('amount_policy'), self.audit)
            require(bulk.size == self.groups.size, 'External group count mismatch')
            bulk.write(sink)
        for name, report in self.audit.report['metric_integrity'].items():
            require(counts[name] == report['valid_rows'], 'Aggregate operand count mismatch')
        result = render_result(self.query, {self.query['from']: evidence, **self.sources}, self.joins, [], self.columns, self.buckets, self.keys,
                               self.metrics, records, self.matched, self.controls, self.audit, bulk=bulk)
        if bulk is not None:
            result.update(group_count=sink.count, groups=sink.rows)
        if any(j.get('different_amount_rows') or j.get('unmatched_rows') or
               (j.get('unmatched_dimension_rows') and 'amount_difference' in j) for j in self.joins):
            result['review_reasons'].append('lookup_discrepancy')
            result.update(review_required=True, safe_for_automatic_handoff=False)
            result['reconciliation']['review_required'] = True
            summary['review_required'] = True
        return result

    def final_rows(self, evidence, counts):
        """Read back a single bounded aggregate at a time, dividing only after merging."""
        db = self.groups.db
        distinct = self.distinct.counts(evidence, db) if any(m[0] == 'count_distinct' for m in self.metrics.values()) else {}
        for key, (size, states) in self.groups.items(self.metrics):
            values = {}
            for name, (count, value) in states.items():
                op = self.metrics[name][0]
                counts[name] += count
                if op == 'count_distinct':
                    if db is None:
                        value = distinct[value]
                    else:
                        found = db.execute('SELECT total FROM uniques WHERE slot=?', (value,)).fetchone()
                        value = found[0] if found else 0
                    require(0 <= value <= count and bool(value) == bool(count), 'Distinct count inconsistent with valid rows')
                if op == 'mean' and count:
                    with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
                        value /= count
                values[name] = count if op == 'count' else value
            yield {'group': dict(zip(self.keys, (value for _, value in key))), 'values': values, 'row_count': size}



def stream_compute(query, bounds, stream_source, *, sink=None, observe=None, inspect_rows=None):
    """Validate streaming semantics before opening a single selected worksheet."""
    fields(query, ('schema_version', 'from', 'sources', 'aggregates'),
           ('fill_merged', 'lookups', 'where', 'date_buckets', 'group_by', 'derived', 'formats', 'order_by', 'top_n', 'output', 'quality', 'type_errors', 'detail_policy', 'amount_policy'))
    require(query['schema_version'] == QUERY_SCHEMA, 'Unsupported calculation query schema')
    spec = query['sources'][query['from']]
    require(isinstance(spec, dict), 'Expected source object')
    spec = spec.copy()
    fill = spec.pop('fill_merged', query.get('fill_merged', []))
    read_source_spec(spec)
    spec['fill_merged'] = fill
    buckets = query.get('date_buckets', [])
    require(isinstance(buckets, list), 'date_buckets must be an array of objects with column, unit and as')
    require(len(buckets) <= 16, 'Too many date buckets (maximum 16)')
    with ExitStack() as resources:
        return _run_stream(query, bounds, stream_source, spec, sink, resources, observe, inspect_rows)


def _run_stream(query, bounds, stream_source, spec, sink, resources, observe, inspect_rows):
    fill = spec['fill_merged']
    totals = StreamTotals(query, resources, inspect_rows)
    totals.load_dimensions(stream_source)
    with closing(totals.distinct), stream_source(spec, bounds) as (iterator, evidence):
        with closing(iterator), localcontext(Context(prec=4096)) as context:
            context.traps[Inexact] = True
            fingerprints = {}
            for meta in [evidence, *totals.sources.values()]:
                require(fingerprints.setdefault(meta['file'], meta['sha256']) == meta['sha256'], 'Workbook changed between streaming sources')
            evidence.update(execution='streaming', fill_merged=fill, field_integrity={}, stored_rows=0, formula_caches_used=0, gap_cells=0, gap_examples=[],
                            formula_cache_basis='stored; freshness unverified')
            for frame, names, gaps in _blocks(iterator, bounds, spec, evidence, query, observe):
                totals.consume(frame, names, gaps, evidence)
        with localcontext(Context(prec=4096)) as context:
            context.traps[Inexact] = True
            return totals.finish(evidence, bounds[2]-evidence['header_rows'][1], sink)
