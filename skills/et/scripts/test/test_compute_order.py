"""Verify deterministic grouped ordering with independent in-memory rows."""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from tabular_compute import compute


class MemoryFrame:
    """Provide the small table interface consumed by the query engine."""

    def __init__(self, rows):
        self.rows = [dict(row) for row in rows]
        self.columns = list(self.rows[0]) if self.rows else []
        self.index = list(range(2, len(self.rows) + 2))
        self.size = len(self.rows) * len(self.columns)
        self.cleaning_applied = {}

    def to_dict(self, orient):
        if orient != 'records':
            raise AssertionError('Expected records orientation')
        return [dict(row) for row in self.rows]


def calculate(rows, group_by, aggregates, **options):
    """Run a query against a synthetic frame without external files."""
    frame = MemoryFrame(rows)
    query = {
        'schema_version': 'tabular_compute_v1',
        'sources': {'facts': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:B2', 'header_rows': 1}},
        'from': 'facts',
        'group_by': group_by,
        'aggregates': aggregates,
        **options,
    }
    return compute(query, lambda spec: (frame, {'status': 'ok'}))


class TestComputeOrder(unittest.TestCase):
    """Check ordering, TopN ties and query validation."""

    def test_multikey_order_is_stable_and_nulls_stay_last_descending(self):
        """Order group and metric keys stably with nulls after values."""
        rows = [
            {'region': 'B', 'item': 'z', 'channel': 'first', 'amount': Decimal('10')},
            {'region': 'A', 'item': 'y', 'channel': 'first', 'amount': Decimal('10')},
            {'region': 'A', 'item': 'x', 'channel': 'first', 'amount': Decimal('10')},
            {'region': 'A', 'item': 'y', 'channel': 'second', 'amount': Decimal('10')},
            {'region': 'C', 'item': 'c', 'channel': 'first', 'amount': Decimal('8')},
            {'region': 'N', 'item': 'n', 'channel': 'first', 'amount': None},
        ]
        result = calculate(
            rows,
            ['region', 'item', 'channel'],
            {'total': {'op': 'sum', 'column': 'amount'}},
            order_by=[{'field': 'total', 'descending': True}, {'field': 'region'},
                      {'field': 'item', 'descending': True}],
        )
        keys = [group['key'] for group in result['groups']]
        self.assertEqual(keys, [
            {'region': 'A', 'item': 'y', 'channel': 'first'},
            {'region': 'A', 'item': 'y', 'channel': 'second'},
            {'region': 'A', 'item': 'x', 'channel': 'first'},
            {'region': 'B', 'item': 'z', 'channel': 'first'},
            {'region': 'C', 'item': 'c', 'channel': 'first'},
            {'region': 'N', 'item': 'n', 'channel': 'first'},
        ])

    def test_nulls_stay_last_ascending(self):
        """Keep null metrics after numeric values in ascending order."""
        rows = [
            {'item': 'high', 'amount': Decimal('3')},
            {'item': 'blank', 'amount': None},
            {'item': 'low', 'amount': Decimal('1')},
        ]
        result = calculate(rows, ['item'], {'total': {'op': 'sum', 'column': 'amount'}},
                           order_by=[{'field': 'total'}])
        self.assertEqual([group['key']['item'] for group in result['groups']], ['low', 'high', 'blank'])

    def test_order_by_accepts_derived_metrics_and_preserves_decimal_precision(self):
        """Sort derived decimals without losing significant digits."""
        rows = [
            {'item': 'larger', 'amount': Decimal('1.00000000000000000000000000000000000000002')},
            {'item': 'smaller', 'amount': Decimal('1.00000000000000000000000000000000000000001')},
        ]
        result = calculate(
            rows,
            ['item'],
            {'total': {'op': 'sum', 'column': 'amount'}},
            derived={'twice': {'op': 'multiply', 'left': {'metric': 'total'}, 'right': 2}},
            order_by=[{'field': 'twice'}],
        )
        self.assertEqual([group['key']['item'] for group in result['groups']], ['smaller', 'larger'])
        self.assertEqual(result['groups'][0]['values']['total']['raw'],
                         '1.00000000000000000000000000000000000000001')

    def test_top_n_sorts_each_partition_and_ties_only_on_primary_metric(self):
        """Apply secondary keys within partitions while including primary ties."""
        rows = [
            {'region': 'North', 'item': 'B', 'amount': Decimal('10')},
            {'region': 'North', 'item': 'A', 'amount': Decimal('10')},
            {'region': 'North', 'item': 'C', 'amount': Decimal('8')},
            {'region': 'South', 'item': 'E', 'amount': Decimal('9')},
            {'region': 'South', 'item': 'D', 'amount': Decimal('9')},
            {'region': 'South', 'item': 'F', 'amount': Decimal('6')},
        ]
        query = {
            'order_by': [{'field': 'sales', 'descending': True}, {'field': 'item'}],
            'top_n': {'metric': 'sales', 'n': 1, 'partition_by': ['region'],
                      'descending': True, 'ties': 'truncate'},
        }
        aggregates = {'sales': {'op': 'sum', 'column': 'amount'}}
        truncated = calculate(rows, ['region', 'item'], aggregates, **query)
        self.assertEqual([group['key']['item'] for group in truncated['groups']], ['A', 'D'])

        query['top_n']['ties'] = 'include'
        included = calculate(rows, ['region', 'item'], aggregates, **query)
        self.assertEqual([group['key']['item'] for group in included['groups']], ['A', 'B', 'D', 'E'])

    def test_top_n_must_match_first_order_field_and_direction(self):
        """Reject TopN metrics or directions that differ from the first key."""
        rows = [{'item': 'A', 'amount': Decimal('1')}]
        aggregates = {'sales': {'op': 'sum', 'column': 'amount'},
                      'rows': {'op': 'count'}}
        base = {
            'order_by': [{'field': 'sales', 'descending': True}],
            'top_n': {'metric': 'sales', 'n': 1, 'descending': True},
        }
        query = {**base, 'top_n': {**base['top_n'], 'metric': 'rows'}}
        with self.assertRaisesRegex(ValueError, 'must match the first order_by field'):
            calculate(rows, ['item'], aggregates, **query)
        query = {**base, 'top_n': {**base['top_n'], 'descending': False}}
        with self.assertRaisesRegex(ValueError, 'must match the first order_by field'):
            calculate(rows, ['item'], aggregates, **query)

    def test_order_by_rejects_keyed_output(self):
        """Reject ordering when the result uses keyed output."""
        rows = [{'item': 'A', 'amount': Decimal('1')}]
        with self.assertRaisesRegex(ValueError, 'not supported with keyed output'):
            calculate(rows, ['item'], {'total': {'op': 'sum', 'column': 'amount'}},
                      order_by=[{'field': 'total'}],
                      output={'layout': 'keyed', 'key_by': ['item']})

    def test_order_by_rejects_invalid_or_ambiguous_fields(self):
        """Reject malformed, duplicate, unknown and shadowed order fields."""
        rows = [{'item': 'A', 'amount': Decimal('1')}]
        aggregates = {'total': {'op': 'sum', 'column': 'amount'}}
        for order_by, message in (
            ([], '1..16 fields'),
            ([{'field': f'field_{index}'} for index in range(17)], '1..16 fields'),
            ([{'field': 3}], 'nonblank string'),
            ([{'field': 'total'}, {'field': 'total'}], 'must be unique'),
            ([{'field': 'total', 'descending': 1}], 'descending must be a boolean'),
            ([{'field': 'missing'}], 'must name a group field or metric'),
        ):
            with self.subTest(order_by=order_by), self.assertRaisesRegex(ValueError, message):
                calculate(rows, ['item'], aggregates, order_by=order_by)
        with self.assertRaisesRegex(ValueError, 'Ambiguous order_by field'):
            calculate([{'item': 'A', 'amount': Decimal('1')}], ['amount'],
                      {'amount': {'op': 'sum', 'column': 'amount'}},
                      order_by=[{'field': 'amount'}])

    def test_order_by_rejects_mixed_comparable_types(self):
        """Reject group keys with incompatible scalar types."""
        rows = [{'label': 1, 'amount': Decimal('1')}, {'label': '1', 'amount': Decimal('2')}]
        with self.assertRaisesRegex(ValueError, 'may not contain mixed types'):
            calculate(rows, ['label'], {'total': {'op': 'sum', 'column': 'amount'}},
                      order_by=[{'field': 'label'}])


if __name__ == '__main__':
    unittest.main()
