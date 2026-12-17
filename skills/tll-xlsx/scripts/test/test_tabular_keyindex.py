# SPDX-License-Identifier: MIT
"""Typed key reconciliation remains exact, bounded, and disk-backed."""
from decimal import Context, Decimal, Inexact, localcontext
from pathlib import Path
import json
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tabular_keyindex import KeyIndex  # pylint: disable=wrong-import-position


class TrackedCursor:
    """Expose cursor closure for the resource-cleanup test."""

    def __init__(self, cursor):
        self.cursor = cursor
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.cursor)

    def close(self):
        self.closed = True
        self.cursor.close()

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class TrackedConnection:
    """Track SQLite cursors without changing their query behavior."""

    def __init__(self, connection):
        self.connection = connection
        self.cursors = []

    def execute(self, statement, parameters=()):
        tracked = TrackedCursor(self.connection.execute(statement, parameters))
        self.cursors.append(tracked)
        return tracked


class KeyIndexTests(unittest.TestCase):
    """Exercise typed equality, ambiguity, exact amounts, and bounded scans."""

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.index = KeyIndex(self.db)

    def tearDown(self):
        self.db.close()

    def add(self, source, row, key, amount):
        """Insert a one-component key for concise test setup."""
        self.index.add(source, row, [key], amount)

    def test_decimal_integer_identity_and_text_identity_remain_distinct(self):
        """Normalize numeric scale and int values without coercing text keys."""
        total = ('合计', 'A1:B3', '编号')
        parts = [('分项', 'A1:B3', '编号')]
        self.add(total, 2, Decimal('1.00'), Decimal('5.00'))
        self.add(total, 3, '001', Decimal('7'))
        self.add(total, 4, '2', Decimal('9'))
        self.add(parts[0], 20, 1, Decimal('5'))
        self.add(parts[0], 21, '001', Decimal('7.00'))
        self.add(parts[0], 22, Decimal('2'), Decimal('9'))

        result = self.index.compare(total, parts)

        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(result['matched'], 2)
        self.assertEqual(result['paired'], 2)
        self.assertEqual(result['missing_in_total'], 1)
        self.assertEqual(result['missing_in_parts'], 1)
        self.assertEqual(result['amount_mismatch'], 0)

    def test_case_and_surrounding_spaces_are_preserved(self):
        """Compare strings exactly without case folding or trimming."""
        total = ('合计', 'A1:A2', '编号')
        part = ('分项', 'A1:A2', '编号')
        self.add(total, 2, 'Case', Decimal('1'))
        self.add(total, 3, ' key ', Decimal('2'))
        self.add(part, 20, 'case', Decimal('1'))
        self.add(part, 21, 'key', Decimal('2'))

        result = self.index.compare(total, [part])

        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['missing_in_total'], 2)
        self.assertEqual(result['missing_in_parts'], 2)

    def test_duplicate_keys_across_parts_are_ambiguous(self):
        """Reject duplicates on both sides even when all row amounts agree."""
        total = ('合计', 'A1:B3', '编号')
        part_a = ('分项一', 'A1:B2', '编号')
        part_b = ('分项二', 'A1:B2', '编号')
        self.add(total, 2, '重复', Decimal('4'))
        self.add(total, 3, '重复', Decimal('4'))
        self.add(part_a, 2, '重复', Decimal('4'))
        self.add(part_b, 2, '重复', Decimal('4'))

        result = self.index.compare(total, [part_a, part_b])

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['duplicate_keys'], 1)
        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['paired'], 0)
        duplicate = next(example for example in result['examples']
                         if example['kind'] == 'duplicate_key')
        self.assertEqual(len(duplicate['total']), 2)
        self.assertEqual(len(duplicate['parts']), 2)

    def test_cancelling_amount_differences_are_not_hidden(self):
        """Count opposite per-key amount errors even when their net is zero."""
        total = ('合计', 'A1:C3', '编号')
        part = ('分项', 'A1:C3', '编号')
        self.add(total, 2, '甲', Decimal('1'))
        self.add(total, 3, '乙', Decimal('2'))
        self.add(part, 20, '甲', Decimal('2'))
        self.add(part, 21, '乙', Decimal('1'))

        result = self.index.compare(total, [part])

        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['paired'], 2)
        self.assertEqual(result['amount_mismatch'], 2)
        differences = {example['difference'] for example in result['examples']}
        self.assertEqual(differences, {'-1', '1'})

    def test_large_exact_difference_uses_the_high_precision_context(self):
        """Subtract opposite-scale amounts exactly without default-context rounding."""
        total = ('合计', 'A1:B2', '编号')
        part = ('分项', 'A1:B2', '编号')
        high = Decimal('1' + '0' * 1023)
        low = Decimal('1E-1024')
        self.add(total, 2, 'A', high)
        self.add(part, 20, 'A', low)

        result = self.index.compare(total, [part])

        with localcontext(Context(prec=4096)) as context:
            context.traps[Inexact] = True
            expected = high - low
        self.assertEqual(result['amount_mismatch'], 1)
        self.assertEqual(result['examples'][0]['difference'], str(expected))

    def test_missing_keys_and_missing_amounts_have_distinct_statuses(self):
        """Report unpaired keys as mismatches and absent amounts as unverified."""
        total = ('合计', 'A1:A3', '编号')
        part = ('分项', 'A1:A3', '编号')
        self.add(total, 2, '只有总表', Decimal('3'))
        self.add(total, 3, '缺金额', None)
        self.add(part, 20, '缺金额', Decimal('3'))
        self.add(part, 21, '只有分项', Decimal('4'))

        result = self.index.compare(total, [part])

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['paired'], 1)
        self.assertEqual(result['missing_amounts'], 1)
        self.assertEqual(result['missing_in_total'], 1)
        self.assertEqual(result['missing_in_parts'], 1)
        self.assertFalse(any(example['kind'] == 'amount_mismatch'
                             for example in result['examples']))

    def test_blank_whitespace_and_unsupported_keys_are_invalid(self):
        """Keep three invalid key classes out of matching and bound their previews."""
        total = ('合计', 'A1:A5', '编号')
        self.index.add(total, 2, [None], Decimal('1'))
        self.index.add(total, 3, [' \t '], Decimal('1'))
        self.index.add(total, 4, [1.5], Decimal('1'))
        self.index.add(total, 5, [True], Decimal('1'))
        self.index.add(total, 6, [''], Decimal('1'))
        self.index.add(total, 7, ['x' * 1000], Decimal('1'))

        result = self.index.compare(total, [])

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['invalid_keys'], 5)
        self.assertEqual(len(result['examples']), 3)
        self.assertEqual(
            {example['reason'] for example in result['examples']},
            {'blank', 'whitespace', 'unsupported'},
        )
        self.assertTrue(all(len(example['key']) <= 160 for example in result['examples']))

    def test_examples_stay_bounded_with_many_duplicate_keys(self):
        """Stream high-cardinality duplicate runs while keeping only three examples."""
        total = ('合计', 'A1:A6001', '编号')
        part = ('分项', 'A1:A6001', '编号')
        for row in range(2, 6002):
            key = f'{row:05d}'
            self.add(total, row, key, Decimal('1'))
            self.add(total, row + 10000, key, Decimal('1'))
            self.add(part, row, key, Decimal('1'))

        result = self.index.compare(total, [part])

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['duplicate_keys'], 6000)
        self.assertEqual(result['matched'], 0)
        self.assertEqual(len(result['examples']), 3)

    def test_high_cardinality_unique_rows_are_streamed(self):
        """Match many exact rows without building a Python identity dictionary."""
        total = ('合计', 'A1:A10001', '编号')
        part_a = ('分项一', 'A1:A10001', '编号')
        part_b = ('分项二', 'A1:A10001', '编号')
        for row in range(2, 10002):
            key = f'{row:05d}'
            amount = Decimal(row)
            self.add(total, row, key, amount)
            self.add(part_a, row, key, amount)

        result = self.index.compare(total, [part_a, part_b])

        self.assertEqual(result['status'], 'balanced')
        self.assertEqual(result['matched'], 10000)
        self.assertEqual(result['paired'], 10000)
        self.assertEqual(result['examples'], [])

    def test_query_cursors_close_after_comparison(self):
        """Close every owned cursor while leaving the caller's connection open."""
        connection = TrackedConnection(sqlite3.connect(':memory:'))
        index = KeyIndex(connection)
        total = ('合计', 'A1:A2', '编号')
        part = ('分项', 'A1:A2', '编号')
        index.add(total, 2, ['A'], Decimal('1'))
        index.add(part, 2, ['A'], Decimal('1'))

        result = index.compare(total, [part])

        self.assertEqual(result['status'], 'balanced')
        self.assertTrue(all(cursor.closed for cursor in connection.cursors))
        self.assertEqual(connection.connection.execute('SELECT 1').fetchone(), (1,))
        connection.connection.close()

    def test_duplicate_physical_row_is_rejected_without_replacing_data(self):
        """Protect one source row from accidental double insertion."""
        total = ('合计', 'A1:A2', '编号')
        self.add(total, 2, 'A', Decimal('1'))

        with self.assertRaisesRegex(ValueError, 'already indexed'):
            self.add(total, 2, 'B', Decimal('2'))

        result = self.index.compare(total, [])
        self.assertEqual(result['missing_in_parts'], 1)
        self.assertEqual(result['examples'][0]['key'], '["A"]')

    def test_one_to_many_sums_exact_child_amounts(self):
        """Accept repeated part parents with unique typed child keys."""
        total = ('总表.xlsx', '汇总', 'A1:B2', '编号')
        part_a = ('分项一.xlsx', '明细', 'A1:C2', '编号')
        part_b = ('分项二.xlsx', '明细', 'A1:C2', '编号')
        self.add(total, 2, 'A', Decimal('0.30'))
        self.index.add(part_a, 2, ['A'], Decimal('0.10'), line=['甲', 1])
        self.index.add(part_b, 2, ['A'], Decimal('0.20'), line=['乙', Decimal('2.0')])

        result = self.index.compare(total, [part_a, part_b], cardinality='one_to_many')

        self.assertEqual(result['status'], 'balanced')
        self.assertEqual(result['matched'], 1)
        self.assertEqual(result['paired'], 1)
        self.assertEqual(result['duplicate_keys'], 0)
        self.assertEqual(result['examples'], [])

    def test_many_to_one_sums_exact_total_amounts(self):
        """Accept repeated total parents with unique typed child keys."""
        total = ('总表', '明细', 'A1:C3', '编号')
        part = ('汇总', 'A1:B2', '编号')
        self.index.add(total, 2, ['A'], Decimal('0.10'), line=['行', 1])
        self.index.add(total, 3, ['A'], Decimal('0.20'), line=['行', 2])
        self.add(part, 2, 'A', Decimal('0.30'))

        result = self.index.compare(total, [part], cardinality='many_to_one')

        self.assertEqual(result['status'], 'balanced')
        self.assertEqual(result['matched'], 1)
        self.assertEqual(result['paired'], 1)
        self.assertEqual(result['duplicate_keys'], 0)

    def test_split_mismatch_example_reports_group_amounts_and_counts(self):
        """Explain grouped differences while retaining each physical row amount."""
        total = ('总表', '汇总', 'A1:B2', '编号')
        part = ('分项', '明细', 'A1:C3', '编号')
        self.add(total, 2, 'A', Decimal('20'))
        self.index.add(part, 2, ['A'], Decimal('8'), line=['item', 1])
        self.index.add(part, 3, ['A'], Decimal('9'), line=['item', 2])

        result = self.index.compare(total, [part], cardinality='one_to_many')

        self.assertEqual(result['amount_mismatch'], 1)
        example = next(item for item in result['examples']
                       if item['kind'] == 'amount_mismatch')
        self.assertEqual(example['difference'], '3')
        self.assertEqual(example['total_amount_sum'], '20')
        self.assertEqual(example['parts_amount_sum'], '17')
        self.assertEqual(example['total_row_count'], 1)
        self.assertEqual(example['parts_row_count'], 2)
        self.assertEqual(example['total'][0]['amount'], '20')
        self.assertEqual(example['parts'][0]['amount'], '8')

    def test_many_cardinality_rejects_duplicate_children_across_sources(self):
        """Count child duplicates across part sources and keep all original rows."""
        total = ('总表', '汇总', 'A1:B2', '编号')
        part_a = ('甲.xlsx', '明细', 'A1:C2', '编号')
        part_b = ('乙.xlsx', '明细', 'A1:C2', '编号')
        self.add(total, 2, 'A', Decimal('2'))
        self.index.add(part_a, 2, ['A'], Decimal('1'), line=['项目', 1])
        self.index.add(part_b, 2, ['A'], Decimal('1'), line=['项目', 1])
        emitted = []

        result = self.index.compare(
            total, [part_a, part_b], cardinality='one_to_many', emit=emitted.append)

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['duplicate_keys'], 1)
        self.assertEqual(result['matched'], 0)
        self.assertEqual(result['paired'], 0)
        self.assertEqual(result['difference_rows'], 3)
        self.assertEqual(len(emitted), 3)
        self.assertEqual({record['side'] for record in emitted}, {'total', 'parts'})
        self.assertEqual(
            {record['source'].get('file') for record in emitted if record['side'] == 'parts'},
            {'甲.xlsx', '乙.xlsx'},
        )
        self.assertTrue(all(record['kind'] == 'duplicate_key' for record in emitted))
        self.assertTrue(all('duplicate_key' in record['reasons'] for record in emitted))

    def test_many_cardinality_emits_all_discrepancy_rows_and_reasons(self):
        """Emit every invalid, missing, duplicate, and amount-mismatch row once."""
        total = ('汇总.xlsx', '总表', 'A1:B6', '编号')
        part_a = ('甲.xlsx', '明细', 'A1:C8', '编号')
        part_b = ('乙.xlsx', '明细', 'A1:C4', '编号')
        self.index.add(total, 2, ['amount'], Decimal('10'))
        self.index.add(total, 3, ['duplicate'], Decimal('5'))
        self.index.add(total, 4, ['invalid-line'], Decimal('2'))
        self.index.add(total, 5, ['only-total'], Decimal('1'))
        self.index.add(part_a, 2, ['amount'], Decimal('4'), line=['line', 1])
        self.index.add(part_a, 3, ['amount'], Decimal('5'), line=['line', 2])
        self.index.add(part_a, 4, ['duplicate'], Decimal('2'), line=['line', 3])
        self.index.add(part_b, 2, ['duplicate'], Decimal('3'), line=['line', Decimal('3.0')])
        self.index.add(part_a, 5, ['invalid-line'], Decimal('1'), line=[None])
        self.index.add(part_b, 3, ['invalid-line'], Decimal('1'), line=['good'])
        self.index.add(part_b, 4, ['only-parts'], Decimal('1'), line=['line'])
        self.index.add(part_a, 6, ['x' * 300], Decimal('1'), line=['long'])
        self.index.add(part_b, 5, [None], Decimal('1'), line=['bad-parent'])
        emitted = []

        result = self.index.compare(
            total, [part_a, part_b], cardinality='one_to_many', emit=emitted.append)

        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['amount_mismatch'], 1)
        self.assertEqual(result['missing_in_parts'], 1)
        self.assertEqual(result['missing_in_total'], 2)
        self.assertEqual(result['duplicate_keys'], 1)
        self.assertEqual(result['invalid_keys'], 2)
        self.assertEqual(result['difference_rows'], len(emitted))
        self.assertEqual(len(emitted), 13)
        self.assertTrue(all({'kind', 'side', 'source', 'key', 'line', 'amount', 'difference'}
                            <= record.keys() for record in emitted))
        self.assertEqual(
            next(record for record in emitted if record['key'] == ['amount'])['difference'],
            '1',
        )
        long_record = next(record for record in emitted if record['key'][0] == 'x' * 300)
        self.assertEqual(len(long_record['key'][0]), 300)
        duplicate_lines = [record['line'] for record in emitted
                           if record['side'] == 'parts' and record['key'] == ['duplicate']]
        self.assertEqual(duplicate_lines, [['line', 3], ['line', ['d', '3.0']]])
        self.assertEqual(
            {reason for record in emitted for reason in record['reasons']},
            {'amount_mismatch', 'duplicate_key', 'invalid_key',
             'missing_in_parts', 'missing_in_total'},
        )
        json.dumps(emitted)

    def test_many_cardinality_streams_a_large_single_parent_group(self):
        """Keep one large one-to-many parent group disk-backed and exact."""
        total = ('汇总', 'A1:B2', '编号')
        parts = ('明细', 'A1:C4001', '编号')
        self.add(total, 2, 'A', Decimal('4000'))
        for row in range(2, 4002):
            self.index.add(parts, row, ['A'], Decimal('1'), line=[row - 1])

        result = self.index.compare(total, [parts], cardinality='one_to_many')

        self.assertEqual(result['status'], 'balanced')
        self.assertEqual(result['matched'], 1)
        self.assertEqual(result['paired'], 1)
        self.assertEqual(result['examples'], [])


if __name__ == '__main__':
    unittest.main()
