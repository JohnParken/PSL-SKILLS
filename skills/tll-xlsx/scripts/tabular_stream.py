# SPDX-License-Identifier: MIT
"""Bounded single-worksheet aggregation using the standard query and audit contracts."""
from collections import Counter
from contextlib import closing
from decimal import Context, Decimal, Inexact, ROUND_HALF_EVEN, localcontext
import re

from tabular_compute import (MAX_GROUPS, add_buckets, aggregates, group_rows, prepare_metrics, render_result)
from tabular_compute_query import (QUERY_SCHEMA, blank, column_names, decimal_value, fields, labels, prepare_condition,
                                   prepare_frame, read_source_spec, require)
from tabular_quality import MetricQuality, _source_names, counts_need_review

STREAM_OPS = {'sum', 'count', 'min', 'max', 'mean'}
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


def stream_bounds(query):
    """Route oversized ranges before materializing a workbook or a rectangular frame."""
    require(isinstance(query, dict), 'Expected a calculation query object')
    require(type(query.get('streaming', True)) is bool, 'streaming must be boolean')
    mode = query.pop('streaming', None)
    sources = query.get('sources')
    single = isinstance(sources, dict) and len(sources) == 1 and query.get('from') in sources
    spec = sources[query['from']] if single else {}
    selection = spec.get('range') if isinstance(spec, dict) else None
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6}):([A-Z]{1,3})([1-9][0-9]{0,6})', selection or '')
    if not match or mode is False:
        require(not mode, 'Streaming needs one source and an explicit A1 range')
        return None
    left, top, right, bottom = match.groups()
    top, left, bottom, right = int(top), _column(left), int(bottom), _column(right)
    size = (bottom - top + 1) * (right - left + 1)
    if not mode and size <= 200000:
        return None
    require(top < bottom <= 1048576 and left <= right <= 16384 and right-left < 256
            and size <= MAX_STREAM_POSITIONS, 'Invalid streaming range or more than 256 columns / 16000000 positions')
    return top, left, bottom, right


def _blocks(iterator, bounds, spec, evidence):
    """Account for each declared row once, including physically absent blank rows."""
    top, left, bottom, right = bounds
    letters = [_letter(i) for i in range(left, right+1)]
    header_number, header = next(iterator, (None, {}))
    require(header_number == top and header, 'Missing streaming header row')
    schema = {'columns': []}
    for index, letter in enumerate(letters, left):
        value, reason, formula = header.get(index, (None, None, False))
        require(not reason and not formula, 'Uncertain streaming header at ' + letter + str(top))
        schema['columns'].append({'column': letter, 'path': [{'value': value}]})
    names = column_names(schema)
    number, cells = next(iterator, (None, {}))
    batch, gaps = [], {}
    for row in range(top + 1, bottom + 1):
        require(number is None or number >= row, 'Unordered worksheet row')
        current = cells if number == row else {}
        if number == row:
            evidence['stored_rows'] += 1
        values = []
        for index, letter in enumerate(letters, left):
            value, reason, formula = current.get(index, (None, None, False))
            if reason:
                gaps.setdefault(row, {})[letter] = reason
                value = None
                evidence['gap_cells'] += 1
                if len(evidence['gap_examples']) < 8:
                    evidence['gap_examples'].append({'cell': letter + str(row), 'reason': reason, 'column_name': names[letter][:80]})
            if formula:
                require(spec.get('formulas') != 'reject', 'Formula rejected at '+letter+str(row))
                evidence['formula_caches_used'] += int(not reason)
            values.append((value, None))
        batch.append((row, values))
        if number == row:
            number, cells = next(iterator, (None, {}))
        if len(batch) * len(letters) >= BLOCK_CELLS or row == bottom:
            yield prepare_frame(schema, batch, spec, evidence['date_system']), names, gaps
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


class StreamTotals:
    """Retain only per-group sufficient statistics and independent per-block controls."""

    def __init__(self, query):
        self.query = query
        self.groups = {}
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

    def consume(self, frame, names, gaps, evidence):
        """Apply the shared typed predicates and field-level gap audit to a bounded block."""
        query = self.query
        alias = query['from']
        spec = query['sources'][alias]
        audit = MetricQuality()
        audit.configure({'quality': query.get('quality', {})})
        audit.names = names
        audit.dependencies = {name: {letter} for letter, name in names.items()}
        audit.gaps = gaps
        audit.states = {(row, col): reason for row, missing in gaps.items() for col, reason in missing.items()}
        required = _source_names(query, alias)
        for kind in ('business_key', 'required_fields'):
            required.update(audit.quality.get(kind, []))
        part = {'field_integrity': {'required_columns': [col for col, name in names.items() if name in required]}}
        diagnostics = {alias: part}
        rows = frame.to_dict('records')
        self.cleaning.update(frame.cleaning_applied or {})
        self.columns = set(frame.columns)
        self.buckets = add_buckets(rows, self.columns, query.get('date_buckets', []))
        types = spec.get('types', {})
        predicate = prepare_condition(query['where'], self.columns, column_types=types) if 'where' in query else None
        rows = audit.select(query, rows, frame.index, predicate, diagnostics)
        self.keys = labels(query.get('group_by', []), self.columns)
        group_cols = set().union(*(audit.dependencies.get(key, set()) for key in self.keys))
        if gaps and group_cols:
            known = []
            for row in rows:
                number = audit.positions[id(row)]
                disputed = group_cols.intersection(gaps.get(number, {}))
                if disputed:
                    audit.base.add('unknown_group_key')
                    if len(audit.examples) < 4:
                        audit.examples.append(min(disputed) + str(number))
                else:
                    known.append(row)
            audit.report['business_quality'].update(group_unknown_rows=len(rows)-len(known), selected_rows=len(known))
            rows = known
        metrics = prepare_metrics(query['aggregates'], self.columns, column_types=types)
        require(all(m[0] in STREAM_OPS for m in metrics.values()), 'Streaming supports count, sum, mean, min and max only')
        audit.assess(query, rows, metrics, diagnostics, self.columns)
        self.metrics = metrics
        self.matched += len(rows)
        self.unavailable.update(part['unavailable'])
        _merge_report(evidence['field_integrity'], part['field_integrity'])
        for key in ('business_quality', 'group_integrity'):
            _merge_report(self.audit.report[key], audit.report[key])
        for name, report in audit.report['metric_integrity'].items():
            _merge_report(self.audit.report['metric_integrity'].setdefault(name, {}), report)
        controls = aggregates(rows, {name: metric for name, metric in metrics.items() if metric[0] in ('sum', 'count')})
        for name, value in controls.items():
            self.controls.setdefault(name, None)
            if value is not None:
                self.controls[name] = (self.controls[name] or 0) + value
        for key, members in group_rows(rows, self.keys).items():
            if key not in self.groups:
                require(len(self.groups) < MAX_GROUPS, 'Group count exceeds 10000')
                self.groups[key] = [0, {name: [0, None] for name in metrics}]
            state = self.groups[key]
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
                    if op == 'count':
                        continue
                    require(type(value) in (int, Decimal), 'Numeric aggregates require numeric cells or a declared decimal column')
                    value = decimal_value(value)
                    if pair[1] is None:
                        pair[1] = value
                    elif op in ('sum', 'mean'):
                        pair[1] += value
                    elif op == 'min':
                        pair[1] = min(pair[1], value)
                    else:
                        pair[1] = max(pair[1], value)

    def finish(self, evidence, expected):
        """Finalize weighted means only once and verify the full selected interval."""
        summary = self.audit.report['business_quality']
        require(summary['physical_rows'] == expected, 'Streaming range incomplete')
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
        records = []
        counts = Counter()
        with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
            for key, (size, states) in self.groups.items():
                values = {}
                for name, (count, value) in states.items():
                    op = self.metrics[name][0]
                    counts[name] += count
                    if op == 'mean' and count:
                        value /= count
                    values[name] = count if op == 'count' else value
                records.append({'group': dict(zip(self.keys, (value for _, value in key))), 'values': values, 'row_count': size})
        for name, report in self.audit.report['metric_integrity'].items():
            require(counts[name] == report['valid_rows'], 'Aggregate operand count mismatch')
        return render_result(self.query, {self.query['from']: evidence}, [], [], self.columns, self.buckets, self.keys,
                             self.metrics, records, self.matched, self.controls, self.audit)


def stream_compute(query, bounds, stream_source):
    """Validate streaming semantics before opening a single selected worksheet."""
    fields(query, ('schema_version', 'from', 'sources', 'aggregates'),
           ('where', 'date_buckets', 'group_by', 'derived', 'formats', 'order_by', 'top_n', 'output', 'quality'))
    require(query['schema_version'] == QUERY_SCHEMA, 'Unsupported calculation query schema')
    spec = query['sources'][query['from']]
    read_source_spec(spec)
    require(str(spec['header_rows']) == str(bounds[0]), 'Streaming requires one header row at the top of the range')
    require(isinstance(query.get('date_buckets', []), list) and len(query.get('date_buckets', [])) <= 16, 'Too many date buckets')
    totals = StreamTotals(query)
    with stream_source(spec, bounds) as (iterator, evidence):
        with closing(iterator), localcontext(Context(prec=4096)) as context:
            context.traps[Inexact] = True
            evidence.update(execution='streaming', field_integrity={}, stored_rows=0, formula_caches_used=0, gap_cells=0, gap_examples=[],
                            formula_cache_basis='stored; freshness unverified')
            for frame, names, gaps in _blocks(iterator, bounds, spec, evidence):
                totals.consume(frame, names, gaps, evidence)
    return totals.finish(evidence, bounds[2]-bounds[0])
