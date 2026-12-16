# SPDX-License-Identifier: MIT
"""Audit physical source operands independently of the workbook format."""
from collections import Counter, defaultdict

from tabular_compute_query import blank, labels, require


def _condition_names(node, depth=0):
    """Include both branches even when a predicate might short-circuit."""
    if not isinstance(node, dict) or depth > 8:
        return set()
    if 'column' in node:
        return {node['column']}
    return {name for child in node.get('and', node.get('or', []))
            for name in _condition_names(child, depth + 1)}


def _source_names(query, alias):
    """Derived measures, ordering and pivots only consume groups and aggregates."""
    names = set()
    fact = query['from'] == alias
    if fact:
        names.update(query.get('group_by', []))
        for axis in ('rows', 'columns'):
            names.update(query.get('pivot', {}).get(axis, []))
        names.update(_condition_names(query.get('where')))
        for metric in query['aggregates'].values():
            if 'column' in metric:
                names.add(metric['column'])
            names.update(_condition_names(metric.get('where')))
        for bucket in query.get('date_buckets', []):
            names.add(bucket['column'])
        for operands in query.get('row_products', {}).values():
            names.update(operands)
    for lookup in query.get('lookups', []):
        if fact:
            names.update(item['left'] for item in lookup['on'])
        if alias == lookup['source']:
            names.update(item['right'] for item in lookup['on'])
            names.update(lookup['select'].values())
    return names


def _evidence(reasons, examples):
    return {'status': 'unverified' if reasons else 'complete', 'reasons': sorted(reasons),
            'affected_cell_examples': list(dict.fromkeys(examples))[:4]}


def _known_predicate(predicate, unknown):
    """Never match a damaged operand as an ordinary blank."""
    return lambda row: id(row) not in unknown and predicate(row)


class MetricQuality:
    """Preserve physical identities across joins, filtering, grouping and pivoting."""

    def __init__(self):
        self.report = {}
        self.gaps = defaultdict(dict)
        self.states = {}
        self.base = set()
        self.examples = []
        self.quality = {}
        self.positions = {}
        self.unknown = set()
        self.names = {}
        self.dependencies = {}

    def configure(self, query):
        require(isinstance(query, dict), 'Expected a calculation query object')
        self.quality = query.pop('quality', {})
        require(isinstance(self.quality, dict) and not self.quality.keys() - {'business_key', 'required_fields'}, 'Invalid calculation quality options')

    def _columns(self, names):
        return {col for name in names for col in self.dependencies.get(name, ())}

    def select(self, query, rows, physical, predicate, diagnostics):
        """A joined dimension with uncertain values cannot establish safe exclusions."""
        for bucket in query.get('date_buckets', []):
            self.dependencies[bucket['as']] = self._columns([bucket['column']])
        self.positions = {id(row): number for number, row in zip(physical, rows)}
        if any(item['partial'] for alias, item in diagnostics.items() if alias != query['from']):
            self.base.add('incomplete_related_source')
        keys = labels(self.quality.get('business_key', []), self.names.values())
        required = labels(self.quality.get('required_fields', []), self.names.values())
        fields = self._columns(_condition_names(query.get('where')))
        selected = []
        counts = Counter()
        for number, row in zip(physical, rows):
            gaps = self.gaps.get(number, {})
            if any(col not in gaps and not blank(row[name]) for col, name in self.names.items()):
                counts['nonempty_rows'] += 1
            elif gaps:
                counts['unknown_rows'] += 1
            else:
                counts['blank_rows'] += 1
            if fields.intersection(gaps):
                self.unknown.add(number)
                continue
            if predicate and not predicate(row):
                continue
            selected.append(row)
            for kind, names in (('key', keys), ('required', required)):
                if not names:
                    continue
                if self._columns(names).intersection(gaps):
                    counts[kind + '_unknown_rows'] += 1
                elif any(blank(row[k]) for k in names):
                    counts[kind + '_blank_rows'] += 1
                else:
                    counts[kind + '_valid_rows'] += 1
        summary = {k: counts[k] for k in ('nonempty_rows', 'blank_rows', 'unknown_rows')}
        for kind, names in (('key', keys), ('required', required)):
            if names:
                summary[kind + '_fields'] = names
                for state in ('unknown', 'blank', 'valid'):
                    key = kind + '_' + state + '_rows'
                    summary[key] = counts[key]
        summary.update(physical_rows=len(rows), selected_rows=len(selected), filter_unknown_rows=len(self.unknown),
                       excluded_rows=len(rows) - len(selected) - len(self.unknown))
        self.report['business_quality'] = summary
        return selected

    def product_operands(self, label, names):
        self.dependencies[label] = self._columns(names)
        return self.dependencies[label]

    def missing_product(self, row, operands):
        return bool(operands.intersection(self.gaps.get(self.positions[id(row)], {})))

    def assess(self, query, rows, metrics, diagnostics, columns):
        """Use the engine's compiled predicates and physical source coordinates."""
        fact = diagnostics[query['from']]
        selected = {self.positions[id(row)] for row in rows}
        shared = self._columns(query.get('group_by', []))
        join_keys = self._columns(pair['left'] for join in query.get('lookups', []) for pair in join['on'])
        filters = self._columns(_condition_names(query.get('where')))
        relevant = set()
        common = set(self.base)
        examples = list(self.examples)

        def include(number, cols, reasons, samples):
            for col in sorted(cols.intersection(self.gaps.get(number, {}))):
                relevant.add((number, col))
                reasons.add(self.gaps[number][col])
                if len(samples) < 4:
                    samples.append(col + str(number))

        for number in sorted(self.gaps):
            include(number, filters | join_keys, common, examples)
            if number in selected:
                include(number, shared, common, examples)
        all_reasons, all_examples = set(common), list(examples)
        reports = {}
        for name, (op, field, condition, q) in metrics.items():
            reasons, samples = set(common), list(examples)
            conditions = self._columns(_condition_names(query['aggregates'][name].get('where')))
            operands = self._columns([field])
            unknown = set()
            counts = Counter()
            for row in rows:
                number = self.positions[id(row)]
                gaps = self.gaps.get(number, {})
                if conditions.intersection(gaps):
                    unknown.add(id(row))
                    include(number, conditions, reasons, samples)
                    continue
                if condition and not condition(row):
                    continue
                if operands.intersection(gaps):
                    include(number, operands, reasons, samples)
                    counts['unavailable'] += 1
                elif field is not None and blank(row[field]):
                    counts['blank'] += 1
                else:
                    counts['valid'] += 1
            if unknown:
                metrics[name] = op, field, _known_predicate(condition, unknown), q
            reports[name] = dict(_evidence(reasons, samples), valid_rows=counts['valid'], blank_rows=counts['blank'],
                                 unavailable_rows=counts['unavailable'], filter_unknown_rows=len(unknown) + len(self.unknown))
            all_reasons.update(reasons)
            all_examples.extend(samples)
        self.report['metric_integrity'] = reports
        self.report['group_integrity'] = _evidence(common, examples)
        if 'pivot' in query:
            pivot = query['pivot']
            require(isinstance(pivot, dict), 'Expected a pivot object')
            axes = self._columns(labels(pivot.get('rows'), columns) + labels(pivot.get('columns'), columns))
            reasons, samples = set(common), list(examples)
            for number in sorted(selected.intersection(self.gaps)):
                include(number, axes, reasons, samples)
            for key in labels(pivot.get('metrics'), reports):
                reasons.update(reports[key]['reasons'])
                samples.extend(reports[key]['affected_cell_examples'])
            self.report['pivot_integrity'] = _evidence(reasons, samples)
            all_reasons.update(reasons)
            all_examples.extend(samples)
        fields = fact['field_integrity']
        fields.update(_evidence(all_reasons, all_examples))
        if query.get('where') or any('where' in item for item in query['aggregates'].values()):
            fields['row_scope'] = 'query_filters'
        if not fields['required_columns']:
            fields['row_basis'] = 'physical_range'
        incomplete = bool(all_reasons)
        fact.update(status='partial' if incomplete else 'ok', partial=incomplete,
                    unavailable=dict(Counter(self.states[key] for key in relevant if key in self.states)))
        summary = self.report['business_quality']
        summary['scope_verified'] = not common
        if self.base:
            summary['counts_provisional'] = True
        summary['review_required'] = bool(incomplete or counts_need_review(summary))
        summary['message'] = ('部分结果未核实，请按指标和透视维度查看缺口。' if incomplete else
                              '已核验本次统计所用字段与记录。空白值不按零填补，记录数按所选口径计算。')
        if counts_need_review(summary):
            summary['message'] += '业务键或必填字段有空白或未核实值，请核对填报情况。'
        if 'recovery_summary' in fact:
            fact['recovery_summary']['calculation_message'] = summary['message']


    def finish(self, query, result):
        reports = self.report['metric_integrity']
        for name, spec in query.get('derived', {}).items():
            dependencies = ([spec['metric']] if 'metric' in spec else
                            [arg['metric'] for arg in (spec['left'], spec['right']) if isinstance(arg, dict)])
            base = self.report['group_integrity']
            reasons = set(base['reasons'])
            examples = list(base['affected_cell_examples'])
            for dependency in dependencies:
                reasons.update(reports[dependency]['reasons'])
                examples.extend(reports[dependency]['affected_cell_examples'])
            reports[name] = _evidence(reasons, examples)
        if result['partial'] and ('order_by' in query or 'top_n' in query):
            self.report['business_quality']['message'] += '排序或截取前几名的结果需要复核。'
            for entry in reports.values():
                if entry['status'] == 'complete':
                    entry.update(_evidence({'partial_ordering'}, []))
        result.update(self.report)


def counts_need_review(summary):
    return any(summary.get(kind + suffix) for kind in ('key', 'required') for suffix in ('_unknown_rows', '_blank_rows'))
