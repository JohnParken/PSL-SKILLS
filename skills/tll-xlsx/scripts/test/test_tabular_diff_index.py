# SPDX-License-Identifier: MIT
"""Disk-backed difference indexing preserves exact row and amount identities."""
from datetime import date
from decimal import Decimal
import sqlite3
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))



class DifferenceIndexTests(unittest.TestCase):
    """Exercise conservation, typed equality, ambiguity, and large scans."""

    def setUp(self):
        """Create an independent SQLite main database for each case."""
        from tabular_diff_index import DifferenceIndex
        self.db = sqlite3.connect(':memory:')
        self.index = DifferenceIndex(self.db)

    def tearDown(self):
        """Close only the database owned by this test."""
        self.db.close()

    def collect(self):
        """Exhaust the generator before reading its summary."""
        rows = list(self.index.iter_differences())
        return rows, self.index.summary

    def test_duplicate_left_and_unique_right_are_reported_without_pairing(self):
        """Find cross-batch duplicates and report their unique counterpart once."""
        self.index.add('left', 8, ['A'], Decimal('2.00'))
        self.index.add('right', 30, ['A'], Decimal('7.00'))
        self.index.add('left', 4, ['A'], Decimal('3.00'))

        rows, summary = self.collect()

        self.assertEqual([row['kind'] for row in rows], [
            'duplicate_left', 'duplicate_left', 'ambiguous_right',
        ])
        self.assertEqual([row['left_row'] for row in rows], [4, 8, None])
        self.assertEqual([row['right_row'] for row in rows], [None, None, 30])
        self.assertEqual([row['left_amount'] for row in rows], ['3.00', '2.00', None])
        self.assertEqual(rows[-1]['right_amount'], '7.00')
        self.assertEqual(summary['duplicate_left'], 2)
        self.assertEqual(summary['ambiguous_right'], 1)
        self.assertEqual(summary['left_rows'], 2)
        self.assertEqual(summary['right_rows'], 1)
        self.assertEqual(summary['matched_rows'], 0)

    def test_duplicate_right_and_unique_left_are_reported_without_pairing(self):
        """Emit the unique left ambiguity before ordered right duplicate rows."""
        self.index.add('left', 12, ['B'], 10)
        self.index.add('right', 40, ['B'], 11)
        self.index.add('right', 35, ['B'], 12)

        rows, summary = self.collect()

        self.assertEqual([row['kind'] for row in rows], [
            'ambiguous_left', 'duplicate_right', 'duplicate_right',
        ])
        self.assertEqual([row['left_row'] for row in rows], [12, None, None])
        self.assertEqual([row['right_row'] for row in rows], [None, 35, 40])
        self.assertEqual(summary['ambiguous_left'], 1)
        self.assertEqual(summary['duplicate_right'], 2)
        self.assertEqual(summary['left_rows'], 1)
        self.assertEqual(summary['right_rows'], 2)

    def test_duplicates_on_both_sides_do_not_make_a_cartesian_product(self):
        """Report each repeated source row once and omit all pair combinations."""
        self.index.add('left', 2, ['C'], 1)
        self.index.add('left', 5, ['C'], 2)
        self.index.add('right', 9, ['C'], 3)
        self.index.add('right', 7, ['C'], 4)

        rows, summary = self.collect()

        self.assertEqual([row['kind'] for row in rows], [
            'duplicate_left', 'duplicate_left', 'duplicate_right', 'duplicate_right',
        ])
        self.assertEqual([row['left_row'] for row in rows], [2, 5, None, None])
        self.assertEqual([row['right_row'] for row in rows], [None, None, 7, 9])
        self.assertEqual(summary['duplicate_left'], 2)
        self.assertEqual(summary['duplicate_right'], 2)
        self.assertEqual(summary['ambiguous_left'], 0)
        self.assertEqual(summary['ambiguous_right'], 0)
        self.assertEqual(summary['matched_rows'], 0)

    def test_left_order_precedes_remaining_right_order(self):
        """Sort left records first, then all right-side-only result records."""
        self.index.add('left', 20, ['L'], 1)
        self.index.add('left', 11, ['D'], 2)
        self.index.add('left', 10, ['D'], 3)
        self.index.add('right', 5, ['D'], 4)
        self.index.add('right', 3, ['R'], 5)

        rows, _ = self.collect()

        self.assertEqual([row['kind'] for row in rows], [
            'duplicate_left', 'duplicate_left', 'left_only', 'right_only', 'ambiguous_right',
        ])
        self.assertEqual([row['left_row'] for row in rows], [10, 11, 20, None, None])
        self.assertEqual([row['right_row'] for row in rows], [None, None, None, 3, 5])

    def test_exact_mismatch_totals_allow_offsetting_differences(self):
        """Use exact Decimal arithmetic and retain every unique matched row."""
        self.index.add('left', 2, ['A'], Decimal('0.30'))
        self.index.add('left', 3, ['B'], Decimal('0.00'))
        self.index.add('left', 4, ['E'], Decimal('9.00'))
        self.index.add('right', 7, ['A'], Decimal('0.10'))
        self.index.add('right', 8, ['B'], Decimal('0.20'))
        self.index.add('right', 9, ['E'], Decimal('9.00'))

        rows, summary = self.collect()

        self.assertEqual([row['kind'] for row in rows], ['amount_mismatch', 'amount_mismatch'])
        self.assertEqual([row['keys'] for row in rows], [['A'], ['B']])
        self.assertEqual([row['difference'] for row in rows], ['0.20', '-0.20'])
        self.assertEqual([row['left_row'] for row in rows], [2, 3])
        self.assertEqual([row['right_row'] for row in rows], [7, 8])
        self.assertEqual(summary['amount_mismatch'], 2)
        self.assertEqual(summary['matched_rows'], 3)
        self.assertEqual(summary['matched_left_total'], '9.30')
        self.assertEqual(summary['matched_right_total'], '9.30')
        self.assertEqual(summary['amount_difference'], '0.00')
        self.assertEqual(summary['left_only'], 0)
        self.assertEqual(summary['right_only'], 0)

    def test_composite_keys_preserve_original_values_and_scalar_types(self):
        """Match canonical Decimal keys while separating bool, int, and text."""
        day = date(2026, 5, 6)
        self.index.add('left', 2, ['001', True, day, Decimal('1.00')], 8)
        self.index.add('left', 3, ['1', 1, day, Decimal('1')], 9)
        self.index.add('right', 8, ['001', True, day, Decimal('1.0')], 8)
        self.index.add('right', 9, [1, '1', day, Decimal('1')], 9)

        rows, summary = self.collect()

        self.assertEqual([row['kind'] for row in rows], ['left_only', 'right_only'])
        self.assertEqual(rows[0]['keys'], ['1', 1, day.isoformat(), '1'])
        self.assertEqual(rows[1]['keys'], [1, '1', day.isoformat(), '1'])
        self.assertEqual(summary['matched_rows'], 1)
        self.assertEqual(summary['left_rows'], 2)
        self.assertEqual(summary['right_rows'], 2)
        self.assertEqual(summary['matched_left_total'], '8')
        self.assertEqual(summary['matched_right_total'], '8')

    def test_invalid_physical_keys_and_amounts_are_rejected(self):
        """Reject blank keys, malformed amounts, and nonphysical row numbers."""
        for key in (None, ''):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.index.add('left', 2, [key], 1)
        for amount in (None, '', 'bad', 1.25, True, Decimal('NaN')):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.index.add('left', 2, ['K'], amount)
        for physical in (0, -1, True, '2'):
            with self.subTest(physical=physical), self.assertRaises(ValueError):
                self.index.add('left', physical, ['K'], 1)

    def test_unsupported_key_scalar_and_repeated_physical_row_are_rejected(self):
        """Reject values that cannot be stored and duplicate physical identities."""
        with self.assertRaises(ValueError):
            self.index.add('left', 2, [1.5], 1)
        self.index.add('left', 2, ['K'], 1)
        with self.assertRaises(ValueError):
            self.index.add('left', 2, ['Other'], 1)
        self.assertEqual([item['keys'] for item in self.index.iter_differences()], [['K']])
        self.assertEqual(self.index.summary['left_rows'], 1)

    def test_summary_is_available_only_after_complete_scan(self):
        """Require exhaustion before exposing a final summary."""
        self.index.add('left', 2, ['A'], 1)
        iterator = self.index.iter_differences()
        with self.assertRaisesRegex(ValueError, 'has not completed'):
            _ = self.index.summary
        self.assertEqual(list(iterator)[0]['kind'], 'left_only')
        self.assertEqual(self.index.summary['left_rows'], 1)

    def test_large_unique_inputs_are_scanned_from_main_database(self):
        """Process more than ten thousand unique rows without a result cache."""
        row_count = 10003
        for number in range(row_count):
            keys = [f'K{number:05d}', number % 2 == 0]
            self.index.add('left', number + 2, keys, number)
        for number in range(row_count):
            keys = [f'K{number:05d}', number % 2 == 0]
            self.index.add('right', number + 2, keys, number)

        self.assertEqual(sum(1 for _ in self.index.iter_differences()), 0)
        summary = self.index.summary
        self.assertEqual(summary['left_rows'], row_count)
        self.assertEqual(summary['right_rows'], row_count)
        self.assertEqual(summary['matched_rows'], row_count)
        self.assertEqual(summary['matched_left_total'], str(sum(range(row_count))))
        main_tables = {row[0] for row in self.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        temporary_tables = {row[0] for row in self.db.execute(
            "SELECT name FROM sqlite_temp_master WHERE type='table'")}
        self.assertIn('_tll_diff_rows', main_tables)
        self.assertIn('_tll_diff_groups', main_tables)
        self.assertEqual(temporary_tables, set())


if __name__ == '__main__':
    unittest.main()
