# SPDX-License-Identifier: MIT
"""Finalise disk aggregates, reconcile the entire population and stream formatted rows."""
from collections import Counter
from decimal import Decimal

from tabular_compute import (calculate_derived, divide, exact_sum, format_values, order_category, order_value,
                             prepare_order_by, previous_bucket, rounded, scalar, top_rows, validate_formats,
                             zero_policy)
from tabular_compute_query import require
from tabular_store import decode_values, encode_values


def _partition(row, names):
    return encode_values((row['group'][name] for name in names), canonical=True)


class BulkRecords:
    """Use ordered B-trees, preserving first occurrence and exact decimals across passes."""

    def __init__(self, db, query, metrics, keys, buckets):
        self.db = db
        self.query = query
        self.keys = keys
        self.buckets = buckets
        self.names = list(metrics)
        self.grouped = 0
        self.size = 0
        self.checked = {}
        self.adjustments = {}
        db.execute('CREATE TABLE final (seq INTEGER PRIMARY KEY, labels BLOB, vals BLOB, members INTEGER)')

    def prepare(self, records, controls, policy, audit):
        """Check unrounded totals before derived measures, sorting or filtering."""
        sums = {}
        after = policy and policy['round_at'] == 'after_sum'
        adjusted = Counter()
        for seq, row in enumerate(records):
            self.grouped += row['row_count']
            self.size += 1
            for name in controls:
                value = row['values'][name]
                if value is not None:
                    sums[name] = sums.get(name, 0) + value
                    if after and isinstance(value, Decimal):
                        value = rounded(value, policy)
                        adjusted[name] += value
                        row['values'][name] = value
            self.db.execute('INSERT INTO final VALUES (?,?,?,?)',
                            (seq, encode_values(row['group'].values()), encode_values(row['values'].values()), row['row_count']))
        for name, expected in controls.items():
            require(sums.get(name) == expected, 'External group totals do not reconcile')
            self.checked[name] = scalar(expected)
            if name in adjusted:
                final = rounded(expected, policy)
                self.adjustments[name] = {'original_total': scalar(expected), 'rounded_total': scalar(final),
                                          'difference': scalar(final-expected), 'sum_of_rounded_groups': scalar(adjusted[name]),
                                          'group_difference': scalar(adjusted[name]-final)}
        for name, original in audit.original_sums.items():
            if not after:
                self.adjustments[name] = {'original_total': scalar(original), 'rounded_total': scalar(controls[name]),
                                          'difference': scalar(controls[name]-original)}
        derived = self.query.get('derived', {})
        require(isinstance(derived, dict) and len(derived) <= 64, 'Invalid derived measures')
        for name, spec in derived.items():
            require(isinstance(spec, dict) and name and name not in self.names, 'Invalid derived field')
            self._derive(name, spec)
            self.names.append(name)

    def rows(self):
        """Iterate in source order using the immutable primary key."""
        for seq, keys, values, size in self.db.execute('SELECT * FROM final ORDER BY seq'):
            yield seq, {'group': dict(zip(self.keys, decode_values(keys))), 'values': dict(zip(self.names, decode_values(values))), 'row_count': size}

    def _derive(self, name, spec):
        op = spec.get('op')
        fields_to_add = {name: spec}
        calculate_derived([], fields_to_add, self.keys, self.buckets, set(self.names))
        if op in ('share', 'rank'):
            self._partitions(spec)
        if op == 'period_change':
            self._period_change(name, spec)
            return
        for seq, row in self.rows():
            if op in ('share', 'rank'):
                value = row['values'][spec['metric']]
                if value is not None:
                    if op == 'share':
                        part = _partition(row, spec.get('partition_by', []))
                        total = self.db.execute('SELECT total FROM shares WHERE part=?', (part,)).fetchone()[0]
                        value = divide(value, Decimal(total), zero_policy(spec))
                    else:
                        value = self.db.execute('SELECT rank FROM rankings WHERE seq=?', (seq,)).fetchone()[0]
                row['values'][name] = value
            else:
                calculate_derived([row], fields_to_add, self.keys, self.buckets, set(self.names))
            self.db.execute('UPDATE final SET vals=? WHERE seq=?', (encode_values(row['values'].values()), seq))
        if op == 'share':
            self.db.execute('DROP TABLE shares')
        elif op == 'rank':
            self.db.execute('DROP TABLE rankings')

    def _period_change(self, name, spec):
        """Index comparison values in SQLite, then derive results in source order."""
        policy = zero_policy(spec)
        try:
            self._index_period_values(spec)
            for seq, row in self.rows():
                prior = previous_bucket(row['group'][spec['period']], self.buckets[spec['period']],
                                        spec.get('offset'))
                found = self._period_value(row, spec, prior)
                require((prior is not None and found is not None)
                        or spec.get('on_missing', 'reject') == 'blank', 'Missing comparison period')
                base = decode_values(found[0])[0] if found is not None else None
                current = row['values'][spec['metric']]
                change = (exact_sum([Decimal(current), Decimal(base).copy_negate()])
                          if current is not None and base is not None else None)
                row['values'][name] = divide(change, base, policy)
                self.db.execute('UPDATE final SET vals=? WHERE seq=?',
                                (encode_values(row['values'].values()), seq))
        finally:
            self.db.execute('DROP TABLE IF EXISTS period_values')

    def _index_period_values(self, spec):
        """Create a typed, indexed lookup for all available prior buckets."""
        self.db.execute('CREATE TABLE period_values (part BLOB, period BLOB, value BLOB, '
                        'PRIMARY KEY(part,period)) WITHOUT ROWID')
        for _, row in self.rows():
            label = row['group'][spec['period']]
            if label is not None:
                self.db.execute('INSERT INTO period_values VALUES (?,?,?)',
                                (_partition(row, spec.get('partition_by', [])),
                                 encode_values([label], canonical=True),
                                 encode_values([row['values'][spec['metric']]])))

    def _period_value(self, row, spec, prior):
        """Look up one prior value while distinguishing absent rows from null metrics."""
        if prior is None:
            return None
        return self.db.execute('SELECT value FROM period_values WHERE part=? AND period=?',
                               (_partition(row, spec.get('partition_by', [])),
                                encode_values([prior], canonical=True))).fetchone()

    def _partitions(self, spec):
        names = spec.get('partition_by', [])
        if spec['op'] == 'share':
            self.db.create_function('plus', 2, lambda a, b: str(Decimal(a)+Decimal(b)))
            self.db.execute('CREATE TABLE shares(part BLOB PRIMARY KEY,total TEXT) WITHOUT ROWID')
            for _, row in self.rows():
                value = row['values'][spec['metric']]
                if value is not None:
                    self.db.execute('INSERT INTO shares VALUES (?,?) ON CONFLICT(part) DO UPDATE SET total=plus(total,excluded.total)',
                                    (_partition(row, names), str(value)))
            return
        self.db.execute('CREATE TABLE rankings(seq INTEGER PRIMARY KEY, rank INTEGER)')
        for seq, _, rank in self._ordered([{'field': spec['metric'], 'group': False, 'descending': spec.get('descending', True)}], names, spec['metric']):
            self.db.execute('INSERT INTO rankings VALUES (?,?)', (seq, rank))

    def _ordered(self, order, partitions, metric):
        """Stable indexed sort with explicit null placement and competition ranks."""
        categories = [None] * len(order)
        self.db.execute('CREATE TABLE partitions (id INTEGER PRIMARY KEY, identity BLOB UNIQUE)')
        self.db.execute('CREATE TABLE ordering (seq INTEGER PRIMARY KEY, part BLOB, sortkey TEXT)')
        def compare(a, b):
            for item, xval, yval in zip(order, decode_values(a), decode_values(b)):
                if xval is None or yval is None:
                    if xval is not yval:
                        return 1 if xval is None else -1
                elif xval != yval:
                    return (1 if xval > yval else -1) * (-1 if item['descending'] else 1)
            return 0
        self.db.create_collation('business_order', compare)
        self.db.execute('CREATE INDEX ordered_keys ON ordering(part,sortkey COLLATE business_order,seq)')
        for seq, row in self.rows():
            values = [order_value(row, item) for item in order]
            for i, value in enumerate(values):
                if value is not None:
                    category = order_category(value)
                    require(category and categories[i] in (None, category), 'Mixed or invalid order categories')
                    categories[i] = category
            if metric is None or row['values'][metric] is not None:
                part = _partition(row, partitions)
                self.db.execute('INSERT OR IGNORE INTO partitions(identity) VALUES (?)', (part,))
                self.db.execute('INSERT INTO ordering SELECT ?,id,? FROM partitions WHERE identity=?', (seq, encode_values(values).decode(), part))
        previous = last = None
        position = rank = 0
        cursor = self.db.execute('SELECT seq,part,sortkey FROM ordering ORDER BY part,sortkey COLLATE business_order,seq')
        for seq, part, raw in cursor:
            if previous != part:
                previous, position, last = part, 0, None
            position += 1
            value = decode_values(raw)[0]
            if position == 1 or last != value:
                last, rank = value, position
            yield seq, position, rank
        self.db.execute('DROP TABLE ordering')
        self.db.execute('DROP TABLE partitions')

    def selected(self):
        """Top N is applied after all full-population checks and derived computations."""
        order = self.query.get('order_by')
        top = self.query.get('top_n')
        if 'order_by' in self.query:
            order = prepare_order_by(order, [], self.keys, set(self.names))
        if 'top_n' in self.query:
            top_rows([], top, self.keys, set(self.names), order)
            order = order or [{'field': top['metric'], 'group': False, 'descending': top.get('descending', True)}]
        if not order:
            yield from (row for _, row in self.rows())
            return
        partitions = top.get('partition_by', []) if top else []
        if partitions and self.query.get('order_by'):
            self.db.execute('CREATE TABLE chosen(seq INTEGER PRIMARY KEY)')
            for seq, position, rank in self._ordered(order, partitions, top['metric']):
                if (rank if top.get('ties', 'include') == 'include' else position) <= top['n']:
                    self.db.execute('INSERT INTO chosen VALUES (?)', (seq,))
            self.db.execute('DELETE FROM final WHERE seq NOT IN (SELECT seq FROM chosen)')
            partitions, top = [], None
        for seq, position, rank in self._ordered(order, partitions, top['metric'] if top else None):
            if top and (rank if top.get('ties', 'include') == 'include' else position) > top['n']:
                continue
            raw, values, size = self.db.execute('SELECT labels,vals,members FROM final WHERE seq=?', (seq,)).fetchone()
            yield {'group': dict(zip(self.keys, decode_values(raw))), 'values': dict(zip(self.names, decode_values(values))), 'row_count': size}

    def write(self, sink):
        """Keep output bounded even when the tie boundary covers all groups."""
        formats = self.query.get('formats', {})
        validate_formats(formats, set(self.names))
        for row in self.selected():
            sink.add({'key': {k: scalar(v) for k, v in row['group'].items()},
                      'values': format_values(row['values'], formats), 'row_count': row['row_count']})
