# SPDX-License-Identifier: MIT
"""Bounded, exact decimal checks of local formulas. Never execute workbook code."""
from collections import Counter
from decimal import Context, Decimal, DecimalException, Inexact, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, localcontext
import operator
import re

from tabular_sumrefs import _parse_cell

STRICT = ('verified', 'recover_safe')
NUMBER = r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?'
REFERENCE = r'\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}'
TOKEN = re.compile(r' *(' + REFERENCE + '|' + NUMBER + r'|[A-Za-z]+|[()+*/,:-])', re.ASCII)
ROUNDING = {'ROUND': ROUND_HALF_UP, 'ROUNDUP': ROUND_UP, 'ROUNDDOWN': ROUND_DOWN}
OPERATORS = {'+': operator.add, '-': operator.sub, '*': operator.mul, '/': operator.truediv}
PRIORITY = {'+': 1, '-': 1, '*': 2, '/': 2}


def _guard(condition, reason='unsupported_expression'):
    if not condition:
        raise ValueError(reason)


def _number(value):
    token = str(value)
    _guard(len(token) <= 48 and re.fullmatch('[+-]?' + NUMBER, token), 'non_numeric')
    number = Decimal(token)
    _guard(abs(number.as_tuple().exponent) <= 24 and len(number.as_tuple().digits) <= 24, 'numeric_limit')
    return number


def _letter(column):
    text = ''
    while column:
        column, digit = divmod(column-1, 26)
        text = chr(65+digit) + text
    return text


def _function(name, args):
    if name in ROUNDING:
        _guard(len(args) == 2 and -24 <= args[1] <= 24 and args[1] == args[1].to_integral_value())
        with localcontext() as context:
            context.traps[Inexact] = False
            return args[0].quantize(Decimal(1).scaleb(-int(args[1])), rounding=ROUNDING[name])
    if name == 'ABS':
        _guard(len(args) == 1)
        return abs(args[0])
    if name in ('SUM', 'AVERAGE'):
        total = sum(args, Decimal(0))
        return total if name == 'SUM' else total / len(args)
    if name in ('COUNT', 'COUNTA'):
        return Decimal(len(args))
    _guard(name in ('MIN', 'MAX'))
    return min(args) if name == 'MIN' else max(args)


class Expression:
    """Parse a bounded grammar with explicit precedence, argument and range boundaries."""

    def __init__(self, text, resolve):
        _guard(isinstance(text, str) and 0 < len(text) <= 1024)
        text = text.strip(' ').removeprefix('=').strip(' ')
        self.tokens = []
        offset = 0
        while offset < len(text):
            match = TOKEN.match(text, offset)
            _guard(match and len(self.tokens) < 256)
            self.tokens.append(match[1].upper())
            offset = match.end()
        self.tokens.extend(['', ''])
        self.index = 0
        self.resolve = resolve

    def take(self, expected=None):
        token = self.tokens[self.index]
        _guard(token and (not expected or token == expected))
        self.index += 1
        return token

    def parse(self, depth=0, minimum=0):
        _guard(depth <= 24, 'expression_depth')
        token = self.take()
        if token in ('+', '-'):
            result = self.parse(depth+1, 3)
            if token == '-':
                result = -result
        elif token == '(':
            result = self.parse(depth+1)
            self.take(')')
        elif _parse_cell(token):
            result = self.resolve(token.replace('$', ''))
        elif token.isalpha():
            result = self.function(token, depth)
        else:
            result = _number(token)
        while PRIORITY.get(self.tokens[self.index], -1) >= minimum:
            op = self.take()
            result = OPERATORS[op](result, self.parse(depth+1, PRIORITY[op]+1))
        if not depth:
            _guard(not self.tokens[self.index])
        return result

    def function(self, name, depth):
        self.take('(')
        args = []
        while True:
            if self.tokens[self.index+1] == ':':
                _guard(name in ('SUM', 'AVERAGE', 'MIN', 'MAX', 'COUNT', 'COUNTA'))
                start = _parse_cell(self.take())
                self.take(':')
                end = _parse_cell(self.take())
                _guard(start and end and start[1] <= end[1] and start[2] <= end[2])
                _guard((end[1]-start[1]+1)*(end[2]-start[2]+1) <= 256, 'range_limit')
                for row in range(start[2], end[2]+1):
                    for col in range(start[1], end[1]+1):
                        args.append(self.resolve(_letter(col)+str(row), name))
            elif name in ('COUNT', 'COUNTA') and _parse_cell(self.tokens[self.index]) and self.tokens[self.index+1] in (',', ')'):
                args.append(self.resolve(self.take().replace('$', ''), name))
            else:
                args.append(self.parse(depth+1))
            _guard(len(args) <= 1024, 'argument_limit')
            if self.tokens[self.index] == ')':
                self.take()
                break
            self.take(',')
        if name == 'COUNT':
            args = [value for value in args if isinstance(value, Decimal)]
        return _function(name, args)


class Checks:
    """Never substitute a saved cache for a failed dependency."""

    def __init__(self, cells, sum_bounds=None):
        self.sum_bounds = sum_bounds
        self.cells = cells
        self.active = set()
        self.checked = {}
        self.remaining = 50000

    def check(self, ref):
        if ref in self.checked:
            return self.checked[ref]
        _guard(ref not in self.active, 'circular_reference')
        _guard(len(self.active) < 32, 'dependency_depth')
        self.active.add(ref)
        cell = self.cells[ref]
        formula = cell['formula']
        refs = []
        depth = 1
        missing_upstream = False
        problem = None

        def resolve(key, function=None):
            nonlocal depth, missing_upstream, problem
            self.remaining -= 1
            _guard(self.remaining >= 0, 'reference_limit')
            refs.append(key)
            item = self.cells.get(key)
            problem = key
            # Sparse OOXML omits empty positions. Only a fully scanned window proves absence.
            if function == 'SUM' and self.sum_bounds and item is None:
                top, left, bottom, right = self.sum_bounds
                _, col, row = _parse_cell(key)
                if top <= row <= bottom and left <= col <= right:
                    problem = None
                    return Decimal(0)
            _guard(item and not _uncertain(item), 'unknown_operand')
            if 'formula' in item:
                outcome = self.check(key)
                problem = outcome.get('upstream', key)
                _guard(outcome['level'] not in ('L4', 'L5'), outcome.get('reason', 'upstream_conflict'))
                depth = max(depth, outcome['depth']+1)
                _guard(depth <= 32, 'dependency_depth')
                missing_upstream |= outcome['level'] != 'L1'
                value = Decimal(outcome['calculated_value'])
            elif function == 'SUM' and self.sum_bounds and item.get('type') == 'blank' and item['value'] is None:
                value = Decimal(0)
            elif item.get('type') in ('number', 'n'):
                value = _number(item.get('value'))
            else:
                _guard(function in ('COUNT', 'COUNTA') and item.get('type') in ('text', 's', 'str', 'inlineStr', 'b', 'boolean')
                       and item.get('value') not in ('', None), 'non_numeric')
                value = item['value']
            problem = None
            return value

        try:
            _guard(not _uncertain(cell) and cell.get('cache_status') in ('unverified', 'missing'), 'uncertain_formula')
            group = formula.get('group', {})
            _guard(not group or group.get('status') in ('source', 'member'))
            text = formula.get('text') or formula.get('formula_text') or group.get('derived_text')
            with localcontext(Context(prec=96, Emin=-120, Emax=120)) as context:
                context.traps[Inexact] = True
                value = Expression(text, resolve).parse()
                _guard(value.is_finite() and abs(value.as_tuple().exponent) <= 96, 'numeric_limit')
                if cell['cache_status'] == 'missing':
                    level = 'L3' if depth > 1 else 'L2'
                else:
                    _guard(cell.get('type') in ('number', 'n'), 'non_numeric_cache')
                    level = 'L1' if _number(cell.get('value')) == value else 'L4'
                    if level == 'L1' and missing_upstream:
                        level = 'L3'
            report = dict(level=level, calculated_value=str(value), depth=depth)
        except (ValueError, DecimalException, RecursionError) as exc:
            report = dict(level='L5', reason=str(exc) if isinstance(exc, ValueError) else 'unsafe_arithmetic')
            if problem:
                report['upstream'] = problem
        finally:
            self.active.remove(ref)
        if refs:
            report['references'] = list(dict.fromkeys(refs))[:8]
            report['reference_count'] = len(refs)
        report['value_source'] = 'formula_cache' if cell.get('cache_status') != 'missing' else 'missing_cache'
        report['confidence'] = {'L1': 'matched', 'L2': 'candidate', 'L3': 'derived', 'L4': 'conflict', 'L5': 'unverified'}[report['level']]
        report['usable_for_aggregation'] = report['level'] == 'L1'
        report['review_required'] = report['level'] != 'L1'
        self.checked[ref] = report
        return report


def _uncertain(cell):
    formula = cell.get('formula') if isinstance(cell.get('formula'), dict) else {}
    return (cell.get('hidden') or cell.get('coordinates_verified') is False or cell.get('text_truncated')
            or cell.get('gap') or formula.get('truncated') or formula.get('flags_raw', 0) & 8)


def annotate(cells, sum_bounds=None):
    """Preserve compact check compatibility and attach detailed evidence only to formulas."""
    checks = Checks(cells, sum_bounds)
    for ref, cell in cells.items():
        formula = cell.get('formula')
        if not isinstance(formula, dict):
            continue
        report = checks.check(ref)
        if report['level'] != 'L1' and not (report['level'] == 'L5' and formula.get('group')):
            formula['trust'] = {key: report[key] for key in ('level', 'depth', 'reason', 'upstream') if key in report}
        if report['level'] != 'L5':
            status = 'candidate' if cell['cache_status'] == 'missing' else 'mismatch' if report['level'] == 'L4' else 'matched'
            method = 'direct_decimal' if report['depth'] == 1 else 'dependency_decimal'
            formula['check'] = dict(status=status, calculated=report['calculated_value'], method=method)
    return checks.checked


def _window_checks(cells, bounds, evidence):
    complete = (evidence.get('source_status') != 'partial' and not evidence.get('xml_isolation')
                and evidence.get('input_mode') != 'bounded_biff_index')
    return annotate(cells, bounds if complete else None)


def _grid(rows, bounds):
    top, left, bottom, right = bounds
    _guard((bottom-top+1)*(right-left+1) <= 200000, 'Formula verification exceeds 200000 positions')
    cells = {}
    for row, items in rows:
        for column, (value, reason, expression) in items.items():
            ref = _letter(column)+str(row)
            kind = 'n' if type(value) in (Decimal, int) else 'text' if isinstance(value, str) else 'boolean' if isinstance(value, bool) else 'blank'
            cell = dict(type=kind, value=value, gap=reason)
            if expression:
                cell['formula'] = {'text': expression}
                if reason in ('missing_formula_cache', 'missing_cache'):
                    cell.update(cache_status='missing', gap=None)
                else:
                    cell['cache_status'] = 'unverified'
            cells[ref] = cell
    return cells


def check_rows(iterator, bounds, spec, evidence):
    """Buffer only an explicitly bounded dependency window; leave original values intact."""
    top, left, bottom, right = bounds
    _guard((bottom-top+1)*(right-left+1) <= 200000, 'Formula verification exceeds 200000 positions')
    rows = list(iterator)
    cells = _grid(rows, bounds)
    reports = _window_checks(cells, bounds, evidence)
    counts = Counter(item['level'] for item in reports.values())
    counts['L0'] = sum(not cell.get('formula') and not cell.get('gap') and cell.get('value') is not None for cell in cells.values())
    evidence['_formula_upstream'] = {key: report['upstream'] for key, report in reports.items() if 'upstream' in report}
    recovered = 0
    examples = []
    for row, items in rows:
        for column, (value, reason, expression) in items.items():
            if not expression:
                continue
            ref = _letter(column)+str(row)
            report = reports[ref]
            level = report['level']
            if level == 'L1':
                items[column] = (value, None, True)
            elif level in ('L2', 'L3') and spec['formulas'] == 'recover_safe':
                items[column] = (Decimal(report['calculated_value']), None, 'recovered')
                recovered += 1
            else:
                reason = reason if reason and reason not in ('missing_cache', 'missing_formula_cache') else {
                    'L2': 'missing_formula_cache', 'L3': 'requires_recovery', 'L4': 'formula_cache_conflict',
                    'L5': report.get('reason', 'unverified_formula')}[level]
                items[column] = (None, reason, True)
            if len(examples) < 4 and level != 'L1':
                examples.append(dict(cell=ref, selected_source='formula_recovery' if items[column][2] == 'recovered' else 'excluded', **report))
    evidence.update(formula_policy=spec['formulas'], formula_cache_basis='independent_decimal_check',
                    formula_audit=dict(levels=dict(counts), recovered_in_range=recovered, examples=examples,
                                       examples_truncated=len(reports)-counts['L1'] > len(examples)))
    return iter(rows)


def checked_frame(spec, query, audit, stream_source, fingerprints):
    """Use the same physical formula projection with the ordinary aggregate engine."""
    from contextlib import closing
    from tabular_compute_query import ObjectFrame
    from tabular_quality import required_names
    from tabular_stream import _blocks, stream_bounds
    alias = next(key for key, source in query['sources'].items() if source is spec)
    fact = alias == query['from']
    options = getattr(audit, 'options', {}).get(alias, {})
    _guard(not options.keys()-{'fill_merged'}, 'Unsupported business options with verified formula policies')
    limits = stream_bounds({'sources': {alias: spec}, 'from': alias, 'streaming': True})
    local = dict(query, quality=audit.quality) if fact else {'from': alias, 'aggregates': {}, 'lookups': query.get('lookups', [])}
    source = dict(spec, fill_merged=options.get('fill_merged', []))
    records, positions, cleaning = [], [], Counter()
    names, selected = {}, []
    with stream_source(source, limits) as (iterator, meta):
        with closing(iterator):
            _guard(fingerprints.setdefault(spec['file'], meta['sha256']) == meta['sha256'], 'Workbook changed between source regions')
            meta.update(execution='bounded_formula_check' if spec.get('formulas') in STRICT else 'bounded_business', gap_examples=[], stored_rows=0, gap_cells=0, formula_caches_used=0)
            for frame, names, gaps in _blocks(iterator, limits, source, meta, local):
                needed = required_names(query, alias, audit.quality)
                selected = [col for col, label in names.items() if label in needed]
                if fact:
                    audit.names = names
                    audit.dependencies = {label: {col} for col, label in names.items()}
                    audit.gaps.update(gaps)
                    audit.states.update({(row, col): reason for row, missing in gaps.items() for col, reason in missing.items()})
                else:
                    _guard(not any(set(selected).intersection(missing) for missing in gaps.values()), 'Incomplete formula lookup source')
                records.extend(frame.to_dict('records'))
                positions.extend(frame.index)
                cleaning.update(frame.cleaning_applied)
    excluded = meta.get('detail_rows', {}).get('excluded_rows', 0)
    _guard(names and len(positions)+excluded == limits[2]-meta['header_rows'][1], 'Incomplete formula range')
    meta.update(status='ok', partial=False, unavailable={}, field_integrity=dict(required_columns=selected, status='complete'),
                range_integrity={'status': 'unverified' if meta['gap_cells'] else 'complete'})
    return ObjectFrame(names.values(), positions, records, cleaning_applied=dict(cleaning)), meta


def trust_page(args, stream_source):
    """Return only exceptional cells and formula evidence, bound to the original source."""
    from contextlib import closing
    from tabular_sheet_rows import _range_reference
    _guard(args.sheet and args.selection, '--trust requires --sheet and --range')
    bounds = _range_reference(args.selection, allow_single=True)
    top, left, bottom, right = bounds
    _guard(right-left < 256 and (bottom-top+1)*(right-left+1) <= 200000, 'Trust range exceeds 256 columns or 200000 positions')
    start = args.start if args.start is not None else 0
    limit = args.limit if args.limit is not None else 24
    _guard(0 <= start <= 200000 and 1 <= limit <= 24 and (not start or args.expected_sha256), 'Invalid trust page or missing source digest')
    spec = dict(file=args.trust, sheet=args.sheet, range=args.selection, header_rows=top, fill_merged=True, _trust=True)
    if args.expected_sha256 is not None:
        spec['sha256'] = args.expected_sha256
    with stream_source(spec, bounds) as (iterator, meta):
        with closing(iterator):
            cells = _grid(iterator, bounds)
    checks = _window_checks(cells, bounds, meta)
    counts = Counter()
    items = []
    total = 0
    intervals = []
    recent = {}
    interval_count = 0
    for ref, cell in cells.items():
        report = checks.get(ref)
        gap = cell['gap']
        if not report and not gap:
            counts['L0' if cell['value'] is not None else 'stored_blank'] += 1
            continue
        if not report:
            report = dict(confidence='incomplete', value_source='unavailable', reason=gap, review_required=True, usable_for_aggregation=False)
        level = report.get('level', 'incomplete')
        if gap == 'inferred_coordinate':
            report.update(confidence='inferred', value_source='bracketed_coordinate', usable_for_aggregation=False)
        counts[level] += 1
        if level != 'L1':
            column, _, row = _parse_cell(ref)
            reason = report.get('reason', level)
            prior = recent.get(column)
            if prior and prior[1] == level and prior[2] == reason and prior[4]+1 == row:
                prior[4] = row
            else:
                recent[column] = [column, level, reason, row, row]
                interval_count += 1
                if len(intervals) < 16:
                    intervals.append(recent[column])
        if start <= total < start+limit:
            entry = dict(cell=ref, **report)
            if cell['value'] is not None:
                entry['value'] = str(cell['value'])[:96]
                if len(str(cell['value'])) > 96:
                    entry['value_truncated'] = True
            if gap:
                entry['gap'] = gap
            items.append(entry)
        total += 1
    _guard(start <= total, 'Trust offset exceeds report size')
    next_start = start+len(items)
    continuation = None
    if next_start < total:
        continuation = ['--trust', args.trust, '--sheet='+args.sheet, '--range', args.selection, '--start', str(next_start),
                        '--limit', str(limit), '--expected-sha256', meta['sha256']]
    merges = meta.get('_merges', [])
    examples = [dict(anchor=_letter(low)+str(first), end=_letter(high)+str(last)) for first, low, last, high in merges[:8]]
    partial = meta.get('source_status') == 'partial' or any(counts[key] for key in ('L2', 'L3', 'L4', 'L5', 'incomplete'))
    return dict(schema_version='tabular_trust_v1', file=args.trust, sheet=args.sheet, range=args.selection,
                sha256=meta['sha256'], status='partial' if partial else 'ok', partial=partial, coverage='selected_range_only',
                intervals=intervals, interval_count=interval_count, intervals_truncated=interval_count > len(intervals),
                merge_count=len(merges), merge_examples=examples,
                levels=dict(counts), report_count=total, start=start, items=items, next_arguments=continuation,
                review_required=True, safe_for_automatic_handoff=False, xml_isolation=meta.get('xml_isolation'))


def sheet_levels(sheet, issues):
    """Summarize formula anomalies separately from saved-cell coverage."""
    counts = Counter()
    for cell in sheet['cells'].values():
        formula = cell.get('formula')
        if isinstance(formula, dict):
            default = 'L1' if formula.get('check', {}).get('status') == 'matched' else 'L5' if formula.get('group') else 'unchecked'
            counts[formula.get('trust', {}).get('level', default)] += 1
    if counts:
        sheet['formula_levels'] = dict(counts)
    if counts['L4']:
        issues.append(dict(code='formula_cache_conflict', count=counts['L4'], sheet=sheet['name']))
    return bool(counts['L4'])
