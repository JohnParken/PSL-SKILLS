"""Disk-backed join tests use an isolated SQLite connection per case."""
from datetime import date
from decimal import Decimal
import sqlite3
import sys
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

# The isolation flag intentionally removes the script directory from sys.path.
# pylint: disable=wrong-import-position
from tabular_compute import LookupDiagnosticError, LookupMissingError
from tabular_joins import DiskJoins
# pylint: enable=wrong-import-position


def lookup(*, cardinality='many_to_one', on_missing='blank', compare=None):
    """Return a small explicit lookup specification."""
    spec = {
        'source': 'dimension',
        'on': [{'left': '编号', 'right': '编号'}],
        'cardinality': cardinality,
        'select': {'区域': '区域'},
        'on_missing': on_missing,
    }
    if compare is not None:
        spec['compare'] = compare
    return spec


class DiskJoinTests(unittest.TestCase):
    """Exercise lookup validation and conservation on private in-memory databases."""

    def setUp(self):
        """Create an independent main database for each test."""
        self.connection = sqlite3.connect(':memory:')

    def tearDown(self):
        """Close only this test's database connection."""
        self.connection.close()

    def create(self, spec=None):
        """Create a join over this test's current database."""
        return DiskJoins(self.connection, [spec or lookup()])

    def test_combined_typed_keys_and_both_side_conservation(self):
        """Preserve combined keys and count both input sides exactly."""
        spec = lookup()
        spec['on'] = [
            {'left': '编号', 'right': '编号'},
            {'left': '日期', 'right': '日期'},
        ]
        join = DiskJoins(self.connection, [spec])
        dimension = [
            {'编号': '001', '日期': date(2026, 1, 2), '区域': '甲区'},
            {'编号': '1', '日期': date(2026, 1, 2), '区域': '乙区'},
        ]
        join.add('dimension', dimension, [40, 41], {'编号', '日期', '区域'})

        columns = {'编号', '日期', '金额'}
        first = [
            {'编号': '001', '日期': date(2026, 1, 2), '金额': Decimal('3.50')},
            {'编号': '001', '日期': date(2026, 1, 2), '金额': Decimal('4.50')},
        ]
        second = [
            {'编号': '1', '日期': date(2026, 1, 2), '金额': Decimal('2.00')},
            {'编号': '001', '日期': date(2026, 1, 3), '金额': Decimal('9.00')},
        ]
        join.apply(first, [3, 4], columns)
        join.apply(second, [5, 6], columns)
        result = join.finish()

        self.assertEqual([row['区域'] for row in first + second], ['甲区', '甲区', '乙区', None])
        self.assertEqual(columns, {'编号', '日期', '金额', '区域'})
        self.assertEqual(len(first) + len(second), 4)
        self.assertEqual(result[0]['fact_rows'], 4)
        self.assertEqual(result[0]['matched_rows'], 3)
        self.assertEqual(result[0]['unmatched_rows'], 1)
        self.assertEqual(result[0]['sample_unmatched_row_numbers'], [6])
        self.assertEqual(result[0]['dimension_rows'], 2)
        self.assertEqual(result[0]['matched_dimension_rows'], 2)
        self.assertEqual(result[0]['unmatched_dimension_rows'], 0)
        self.assertEqual(result[0]['sample_unmatched_dimension_row_numbers'], [])

    def test_boolean_numeric_and_leading_zero_keys_do_not_collide(self):
        """Keep booleans, numbers, and zero-padded strings distinct."""
        spec = lookup()
        spec['on'] = [{'left': '编码', 'right': '编码'}]
        join = DiskJoins(self.connection, [spec])
        join.add('dimension', [
            {'编码': True, '区域': '布尔'},
            {'编码': 1, '区域': '数字'},
            {'编码': '001', '区域': '文本'},
        ], [20, 21, 22], {'编码', '区域'})
        rows = [{'编码': True}, {'编码': 1}, {'编码': '001'}, {'编码': '1'}]
        columns = {'编码'}
        join.apply(rows, [2, 3, 4, 5], columns)

        self.assertEqual([row['区域'] for row in rows], ['布尔', '数字', '文本', None])
        self.assertEqual(join.finish()[0]['matched_rows'], 3)

    def test_dimension_duplicate_is_reported_across_add_calls(self):
        """Find a repeated right key even when it arrives in another batch."""
        join = self.create()
        join.add('dimension', [{'编号': 'A', '区域': '甲'}], [10], {'编号', '区域'})
        join.add('dimension', [{'编号': 'A', '区域': '乙'}], [11], {'编号', '区域'})
        rows = [{'编号': 'A'}]
        join.apply(rows, [2], {'编号'})

        with self.assertRaises(LookupDiagnosticError) as caught:
            join.finish()
        self.assertEqual(caught.exception.diagnostics['side'], 'right')
        self.assertEqual(caught.exception.diagnostics['duplicate_key_count'], 1)
        self.assertEqual(caught.exception.diagnostics['duplicate_row_count'], 2)
        self.assertEqual(caught.exception.diagnostics['sample_duplicate_row_numbers'], [[10, 11]])

    def test_one_to_one_left_duplicate_is_reported_across_apply_calls(self):
        """Find a repeated one-to-one fact key across batches."""
        join = self.create(lookup(cardinality='one_to_one'))
        join.add('dimension', [{'编号': 'A', '区域': '甲'}], [20], {'编号', '区域'})
        columns = {'编号'}
        first = [{'编号': 'A'}]
        second = [{'编号': 'A'}]
        join.apply(first, [2], columns)
        join.apply(second, [3], columns)

        with self.assertRaises(LookupDiagnosticError) as caught:
            join.finish()
        self.assertEqual(caught.exception.diagnostics['side'], 'left')
        self.assertEqual(caught.exception.diagnostics['duplicate_key_count'], 1)
        self.assertEqual(caught.exception.diagnostics['duplicate_row_count'], 2)
        self.assertEqual(caught.exception.diagnostics['sample_duplicate_row_numbers'], [[2, 3]])

    def test_blank_keys_are_rejected_on_each_side(self):
        """Reject blank keys on both the dimension and fact sides."""
        right_join = self.create()
        right_join.add('dimension', [{'编号': None, '区域': '甲'}], [8], {'编号', '区域'})
        right_join.apply([{'编号': 'A'}], [2], {'编号'})
        with self.assertRaises(LookupDiagnosticError) as right_error:
            right_join.finish()
        self.assertEqual(right_error.exception.diagnostics['side'], 'right')
        self.assertEqual(right_error.exception.diagnostics['blank_row_count'], 1)

        self.connection.close()
        self.connection = sqlite3.connect(':memory:')
        left_join = self.create()
        left_join.add('dimension', [{'编号': 'A', '区域': '甲'}], [8], {'编号', '区域'})
        left_join.apply([{'编号': ''}], [3], {'编号'})
        with self.assertRaises(LookupDiagnosticError) as left_error:
            left_join.finish()
        self.assertEqual(left_error.exception.diagnostics['side'], 'left')
        self.assertEqual(left_error.exception.diagnostics['blank_row_count'], 1)
        self.assertEqual(left_error.exception.diagnostics['sample_blank_row_numbers'], [3])

    def test_reject_policy_reports_all_unmatched_fact_rows(self):
        """Return the aggregate unmatched count and one sample per distinct key."""
        join = self.create(lookup(on_missing='reject'))
        join.add('dimension', [{'编号': 'A', '区域': '甲'}], [8], {'编号', '区域'})
        rows = [{'编号': 'X'}, {'编号': 'X'}, {'编号': 'Y'}]
        join.apply(rows, [2, 3, 4], {'编号'})

        with self.assertRaises(LookupMissingError) as caught:
            join.finish()
        self.assertEqual(caught.exception.diagnostics['unmatched_row_count'], 3)
        self.assertEqual(caught.exception.diagnostics['sample_unmatched_row_numbers'], [2, 4])
        self.assertEqual(caught.exception.diagnostics['sample_unmatched_keys'], [['X'], ['Y']])

    def test_one_to_one_compare_uses_exact_totals_and_physical_samples(self):
        """Compare exact decimal totals and retain both physical row numbers."""
        spec = lookup(cardinality='one_to_one', compare={'left': '左金额', 'right': '右金额'})
        join = DiskJoins(self.connection, [spec])
        dimension = [
            {'编号': 'A', '区域': '甲', '右金额': Decimal('1000000000000000000000000000000.01')},
            {'编号': 'B', '区域': '乙', '右金额': Decimal('0.02')},
        ]
        join.add('dimension', dimension, [30, 31], {'编号', '区域', '右金额'})
        rows = [
            {'编号': 'A', '左金额': Decimal('1000000000000000000000000000000.04')},
            {'编号': 'B', '左金额': Decimal('0.02')},
        ]
        columns = {'编号', '左金额'}
        join.apply(rows, [4, 5], columns)
        result = join.finish()[0]

        self.assertEqual(result['different_amount_rows'], 1)
        self.assertEqual(result['matched_left_total'], Decimal('1000000000000000000000000000000.06'))
        self.assertEqual(result['matched_right_total'], Decimal('1000000000000000000000000000000.03'))
        self.assertEqual(result['amount_difference'], Decimal('0.03'))
        self.assertEqual(result['sample_difference_rows'], [{'left_row_number': 4, 'right_row_number': 30}])

    def test_compare_requires_one_to_one_and_nonblank_numeric_values(self):
        """Limit amount comparison to one-to-one matches with numeric operands."""
        invalid = lookup(compare={'left': '左金额', 'right': '右金额'})
        with self.assertRaisesRegex(ValueError, 'compare requires one_to_one'):
            self.create(invalid)

        spec = lookup(cardinality='one_to_one', compare={'left': '左金额', 'right': '右金额'})
        join = DiskJoins(self.connection, [spec])
        join.add('dimension', [{'编号': 'A', '区域': '甲', '右金额': None}], [30],
                 {'编号', '区域', '右金额'})
        join.apply([{'编号': 'A', '左金额': Decimal('1')}], [4], {'编号', '左金额'})
        with self.assertRaises(LookupDiagnosticError) as caught:
            join.finish()
        self.assertEqual(caught.exception.diagnostics['side'], 'right')
        self.assertEqual(caught.exception.diagnostics['row_number'], 30)

    def test_samples_are_bounded(self):
        """Cap fact and dimension sample lists while retaining full counts."""
        join = self.create()
        join.add('dimension', [{'编号': 'present', '区域': '甲'}], [99], {'编号', '区域'})
        rows = [{'编号': f'missing-{index}'} for index in range(13)]
        join.apply(rows, list(range(2, 15)), {'编号'})
        result = join.finish()[0]

        self.assertEqual(result['unmatched_rows'], 13)
        self.assertEqual(len(result['sample_unmatched_row_numbers']), 10)
        self.assertTrue(result['sample_truncated'])
        self.assertEqual(result['unmatched_dimension_rows'], 1)
        self.assertEqual(result['sample_unmatched_dimension_row_numbers'], [99])

    def test_dimension_and_fact_unique_keys_can_exceed_ten_thousand(self):
        """Keep unique join cardinality out of the in-memory group limit."""
        join = self.create(lookup(cardinality='one_to_one'))
        count = 10001
        dimension = [
            {'编号': f'K{index:05d}', '区域': f'区域{index}'}
            for index in range(count)
        ]
        physical = list(range(2, count + 2))
        join.add('dimension', dimension, physical, {'编号', '区域'})
        facts = [{'编号': row['编号']} for row in dimension]
        columns = {'编号'}
        join.apply(facts, physical, columns)

        report = join.finish()[0]
        self.assertEqual(report['fact_rows'], count)
        self.assertEqual(report['matched_rows'], count)
        self.assertEqual(report['dimension_rows'], count)
        self.assertEqual(report['matched_dimension_rows'], count)
        self.assertEqual(facts[-1]['区域'], '区域10000')

    def test_join_tables_live_in_the_main_database(self):
        """Use the supplied main database rather than SQLite's temp store."""
        self.create()
        names = {row[0] for row in self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        temporary = {row[0] for row in self.connection.execute(
            "SELECT name FROM sqlite_temp_master WHERE type='table'")}

        self.assertIn('_tll_join_dimension', names)
        self.assertIn('_tll_join_left_keys', names)
        self.assertIn('_tll_join_duplicates', names)
        self.assertEqual(temporary, set())


if __name__ == '__main__':
    unittest.main()
