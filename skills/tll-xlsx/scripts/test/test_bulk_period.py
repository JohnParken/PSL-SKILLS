"""Compare disk-backed period changes with the ordinary calculation path."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from tabular_bulk import BulkRecords
from tabular_compute import calculate_derived


def _record(branch, period, total):
    """Build one already-grouped record."""
    return {'group': {'branch': branch, 'bucket': period},
            'values': {'total': total}, 'row_count': 1}


class BulkPeriodTests(unittest.TestCase):
    """Verify indexed period lookup preserves the regular derived semantics."""

    @staticmethod
    def _ordinary(records, keys, buckets, derived):
        expected = deepcopy(records)
        available = set(expected[0]['values'])
        calculate_derived(expected, derived, keys, buckets, available)
        return expected

    @staticmethod
    def _bulk(records, keys, buckets, derived):
        database = sqlite3.connect(':memory:')
        try:
            metrics = dict.fromkeys(records[0]['values'])
            bulk = BulkRecords(database, {'derived': derived}, metrics, keys, buckets)
            bulk.prepare(deepcopy(records), {}, None, SimpleNamespace(original_sums={}))
            return [row for _, row in bulk.rows()]
        finally:
            database.close()

    def assert_matches_ordinary(self, records, keys, buckets, derived):
        """Require the indexed path to match regular rows and derived values."""
        expected = self._ordinary(records, keys, buckets, derived)
        self.assertEqual(self._bulk(records, keys, buckets, derived), expected)
        return expected

    def test_month_quarter_and_year_changes_cross_year_boundaries(self):
        """Handle calendar rollovers, interleaved groups, and derived chains."""
        cases = (
            ('month', [('B', '2024-01', 12), ('A', '2023-12', 5),
                       ('B', '2023-12', 10), ('A', '2024-01', 10)]),
            ('quarter', [('B', '2024-Q1', 12), ('A', '2023-Q4', 5),
                         ('B', '2023-Q4', 10), ('A', '2024-Q1', 10)]),
            ('year', [('B', '2024', 12), ('A', '2023', 5),
                      ('B', '2023', 10), ('A', '2024', 10)]),
        )
        for unit, values in cases:
            with self.subTest(unit=unit):
                records = [_record(branch, period, Decimal(total))
                           for branch, period, total in values]
                derived = {
                    'growth': {'op': 'period_change', 'metric': 'total', 'period': 'bucket',
                               'offset': 1, 'partition_by': ['branch'], 'on_missing': 'blank'},
                    'twice_growth': {'op': 'multiply', 'left': {'metric': 'growth'}, 'right': 2},
                }
                result = self.assert_matches_ordinary(
                    records, ['branch', 'bucket'], {'bucket': unit}, derived)
                self.assertEqual(result[0]['values']['growth'], Decimal('0.2'))
                self.assertEqual(result[0]['values']['twice_growth'], Decimal('0.4'))
                self.assertIsNone(result[1]['values']['growth'])
                self.assertIsNone(result[2]['values']['growth'])
                self.assertEqual(result[3]['values']['growth'], Decimal('1'))
                self.assertEqual(result[3]['values']['twice_growth'], Decimal('2'))

    def test_missing_period_rejects_or_blanks_and_null_base_is_present(self):
        """Apply missing policies and preserve rows with null metric values."""
        missing = [_record('A', '2024-01', Decimal('5'))]
        reject = {'growth': {'op': 'period_change', 'metric': 'total', 'period': 'bucket',
                             'offset': 1, 'partition_by': ['branch']}}
        with self.assertRaisesRegex(ValueError, 'Missing comparison period'):
            self._bulk(missing, ['branch', 'bucket'], {'bucket': 'month'}, reject)
        with self.assertRaisesRegex(ValueError, 'Missing comparison period'):
            self._ordinary(missing, ['branch', 'bucket'], {'bucket': 'month'}, reject)

        blank = deepcopy(reject)
        blank['growth']['on_missing'] = 'blank'
        result = self.assert_matches_ordinary(
            missing, ['branch', 'bucket'], {'bucket': 'month'}, blank)
        self.assertIsNone(result[0]['values']['growth'])

        null_base = [_record('A', '2023-11', Decimal('2')),
                     _record('A', '2023-12', None), _record('A', '2024-01', Decimal('5'))]
        null_base_spec = deepcopy(reject)
        null_base_spec['growth']['on_missing'] = 'blank'
        result = self.assert_matches_ordinary(
            null_base, ['branch', 'bucket'], {'bucket': 'month'}, null_base_spec)
        self.assertIsNone(result[2]['values']['growth'])

    def test_zero_base_uses_reject_and_blank_policies(self):
        """Keep zero-denominator behavior aligned with regular calculations."""
        records = [_record('A', '2023-12', Decimal('0')),
                   _record('A', '2024-01', Decimal('3'))]
        reject = {'growth': {'op': 'period_change', 'metric': 'total', 'period': 'bucket',
                             'offset': 1, 'partition_by': ['branch'], 'on_missing': 'blank'}}
        with self.assertRaisesRegex(ValueError, 'Zero denominator'):
            self._bulk(records, ['branch', 'bucket'], {'bucket': 'month'}, reject)
        with self.assertRaisesRegex(ValueError, 'Zero denominator'):
            self._ordinary(records, ['branch', 'bucket'], {'bucket': 'month'}, reject)

        blank = deepcopy(reject)
        blank['growth']['zero_denominator'] = 'blank'
        result = self.assert_matches_ordinary(
            records, ['branch', 'bucket'], {'bucket': 'month'}, blank)
        self.assertIsNone(result[1]['values']['growth'])

    def test_interleaved_typed_partitions_remain_distinct(self):
        """Keep integer and boolean partition identities distinct in SQLite."""
        records = [_record(True, '2023-12', Decimal('10')),
                   _record(1, '2023-12', Decimal('20')),
                   _record(True, '2024-01', Decimal('12')),
                   _record(1, '2024-01', Decimal('30'))]
        derived = {'growth': {'op': 'period_change', 'metric': 'total', 'period': 'bucket',
                              'offset': 1, 'partition_by': ['branch'], 'on_missing': 'blank'}}
        result = self.assert_matches_ordinary(
            records, ['branch', 'bucket'], {'bucket': 'month'}, derived)
        self.assertEqual(result[2]['values']['growth'], Decimal('0.2'))
        self.assertEqual(result[3]['values']['growth'], Decimal('0.5'))


if __name__ == '__main__':
    unittest.main()
