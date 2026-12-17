"""Independent expectations for native workbook calculation and handoff."""
from datetime import date
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from tabular_compute import render_result
from tabular_compute_query import TypeConversionDiagnosticError, as_date, convert, prepare_condition, prepare_frame, read_source_spec


def condition(column, op, value):
    """Create a scalar condition for the test query."""
    return {'column': column, 'op': op, 'value': value}


def source(file, sheet, selection, types=None):
    """Declare a source in an independently generated workbook."""
    return {'file': file, 'sheet': sheet, 'range': selection, 'header_rows': 1, 'types': types or {}}


class ReconciliationTests(unittest.TestCase):
    """Fault injection before Top N can hide a dropped row or an incorrect total."""

    def test_corrupt_group_cannot_be_published(self):
        for count, value, message in ((1, 3, 'Grouping lost source rows'), (2, 4, 'Grouped totals do not reconcile')):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, message):
                records = [{'group': {}, 'values': {'amount': Decimal(value)}, 'row_count': count}]
                render_result({}, {}, [], [], set(), {}, [], {'amount': ('sum', 'A', None, None)},
                              records, 2, {'amount': Decimal(3)}, None)


class TestPhysicalTypeErrors(unittest.TestCase):
    def test_invalid_decimal_reports_physical_cell_and_column(self):
        schema = {'columns': [{'column': 'C', 'path': [{'value': '金额'}]},
                              {'column': 'AA', 'path': [{'value': '其他'}]}]}
        spec = {'sheet': '明细', 'types': {'金额': 'decimal', '其他': 'decimal'}}
        for cells, address in (([('bad', None), (1, None)], 'C5 (row 5, col C)'),
                               ([(1, None), ('bad', None)], 'AA5 (row 5, col AA)')):
            with self.subTest(address=address), self.assertRaises(TypeConversionDiagnosticError) as caught:
                prepare_frame(schema, [(5, cells)], spec, '1900')
            self.assertIn(f"Sheet '明细' at {address}: Invalid decimal value", str(caught.exception))
            self.assertFalse(caught.exception.diagnostics['sample_truncated'])

    def test_date_precision_and_invalid_periods(self):
        """Keep dates strict unless an explicit business date policy is supplied."""
        declared = {'type': 'date', 'period_start': True}
        for token in ['2025年2月29日', '2025年累计', '2025-Q5', '2024-01-02 24:01', '2024/03-04', '2024-01-02T12:00Z', 60]:
            with self.subTest(token=token), self.assertRaises(ValueError):
                convert(token, declared, '1900')
        self.assertEqual(convert('2024/2/29 12:30', declared, '1900'), date(2024, 2, 29))
        self.assertEqual(convert(0, declared, '1904'), date(1904, 1, 1))
        with self.assertRaises(ValueError):
            convert('2025年4月', {'type': 'date'}, '1900')

    def test_opt_in_financial_text(self):
        """Refuse double signs or invalid grouping and preserve decimal precision."""
        declared = {'type': 'decimal', 'allow_percent': True, 'allow_thousands': True, 'allow_parentheses': True}
        self.assertEqual(convert('(12.5%)', declared, None), Decimal('-0.125'))
        self.assertEqual(convert('12.12345678901234567890123456789%', declared, None), Decimal('0.1212345678901234567890123456789'))
        for token in ['(-1)', '(+1)', '12,34.00', '10%%', '1_2', '20万元']:
            with self.subTest(token=token), self.assertRaises(ValueError):
                convert(token, declared, None)

    def test_explicit_cleaning_options_and_zero_padding(self):
        schema = {'columns': [{'column': 'A', 'path': [{'value': 'Code'}]},
                              {'column': 'B', 'path': [{'value': 'Amount'}]}]}
        spec = source('source.xlsx', 'Sheet', 'A1:B6', {
            'Code': {'type': 'text', 'trim': True, 'zero_pad': 3},
            'Amount': {'type': 'decimal', 'allow_thousands': True},
        })
        read_source_spec(spec)
        rows = [(2, [(1, None), ('-1,234.50', None)]), (3, [('  ', None), ('7.0', None)]),
                (4, [(' G01 ', None), (Decimal('1.2'), None)])]
        frame = prepare_frame(schema, rows, spec, '1900')
        self.assertEqual(frame.to_dict('records'), [{'Code': '001', 'Amount': Decimal('-1234.50')},
                                                    {'Code': None, 'Amount': Decimal('7.0')},
                                                    {'Code': 'G01', 'Amount': Decimal('1.2')}])
        self.assertEqual(frame.cleaning_applied, {'trimmed_text_cells': 2, 'cleaned_decimal_cells': 1})
        for invalid in ({'type': 'text', 'trim': 1}, {'type': 'text', 'zero_pad': True},
                        {'type': 'decimal', 'allow_thousands': 'true'}, {'type': 'decimal', 'strip_prefix': ''},
                        {'type': 'decimal', 'strip_prefix': '123456789'}, {'type': 'decimal', 'trim': True}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                read_source_spec({**spec, 'types': {'Code': invalid}})


class TestTypedPredicates(unittest.TestCase):
    def test_invalid_predicates_name_field_and_hide_input_values(self):
        sensitive = '/private/host/客户原始数据'
        deep = {'column': 'value', 'op': 'eq', 'value': sensitive}
        for _ in range(9):
            deep = {'and': [deep]}
        for node, message in (
            ({'and': [sensitive]}, 'where.and[0] must be a JSON object'),
            (deep, 'exceeds the filter nesting limit of eight levels'),
            ({'column': 'value', 'op': sensitive}, 'where.op is unsupported'),
            ({'column': 'value', 'op': 'eq'}, 'where.value is required for eq'),
        ):
            with self.subTest(message=message):
                with self.assertRaises(ValueError) as caught:
                    prepare_condition(node, {'value'})
                rendered = str(caught.exception)
                self.assertIn(message, rendered)
                self.assertNotIn(sensitive, rendered)
                self.assertNotIn('Traceback', rendered)
                if message == 'where.op is unsupported':
                    self.assertIn('eq, ne, lt, le, gt, ge, in, not_in, contains, startswith, is_blank, not_blank', rendered)

    def test_mixed_values_and_exact_numeric_comparisons(self):
        columns = {'value'}
        equals_text = prepare_condition(condition('value', 'eq', '延期'), columns)
        self.assertFalse(equals_text({'value': Decimal('1.5')}))
        self.assertTrue(equals_text({'value': '延期'}))
        membership = prepare_condition(condition('value', 'in', ['延期', Decimal('1.5')]), columns)
        self.assertTrue(membership({'value': Decimal('1.5')}))
        self.assertFalse(membership({'value': True}))
        numeric_text = condition('value', 'lt', '1.5')
        self.assertFalse(prepare_condition(numeric_text, columns)({'value': 1}))
        numeric = prepare_condition(numeric_text, columns, column_types={'value': 'decimal'})
        self.assertTrue(numeric({'value': 1}))
        self.assertTrue(prepare_condition(condition('value', 'lt', Decimal('1.5')), columns)({'value': 1}))

    def test_epoch_specific_date_bounds(self):
        self.assertEqual(as_date(1, '1900'), date(1900, 1, 1))
        self.assertEqual(as_date(0, '1904'), date(1904, 1, 1))
        self.assertEqual(as_date(Decimal('2957003.5'), '1904'), date.max)
        self.assertEqual(as_date(2958465, '1900'), date.max)
        for serial, epoch in ((0, '1900'), (60, '1900'), (2958466, '1900'), (2957004, '1904')):
            with self.subTest(serial=serial, epoch=epoch):
                with self.assertRaisesRegex(ValueError, 'date serial|serial 60'):
                    as_date(serial, epoch)


class TestComputeCli(unittest.TestCase):
    """Exercise production adapters and decimal/statistical contracts together."""

    def setUp(self):
        task = tempfile.TemporaryDirectory()
        self.addCleanup(task.cleanup)
        self.task = Path(task.name)
        self.command = [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), 'compute']

    def invoke(self, query=None, *arguments, expected=0):
        result = subprocess.run([*self.command, *arguments], cwd=self.task, input=json.dumps(query),
                                capture_output=True, text=True, timeout=35, check=False)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_rounding_and_unallocated_amount_across_batches(self):
        """Keep original values for means and isolate the final incomplete group."""
        book = Workbook(write_only=True)
        sheet = book.create_sheet('Data')
        sheet.append(['Code', 'Amount'])
        for _ in range(4096):
            sheet.append(['001', '1.005'])
        sheet.append(['=1+1', '9.005'])
        sheet.append(['001', '3.005'])
        book.save(self.task / 'money.xlsx')
        book.close()
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'group_by': ['Code'],
                 'sources': {'f': source('money.xlsx', 'Data', 'A1:B4099', {'Amount': 'decimal'})},
                 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}, 'avg': {'op': 'mean', 'column': 'Amount'},
                                'large': {'op': 'sum', 'column': 'Amount', 'where': condition('Amount', 'gt', 4)}},
                 'amount_policy': {'column': 'Amount', 'decimal_places': 2, 'rounding': 'half_even', 'round_at': 'per_row'}}
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                result = self.invoke(dict(query, streaming=streaming), expected=3)
                sums = result['group_coverage']['sum_metrics']
                self.assertEqual(sums['total']['all_known_amount'], '4108.00')
                self.assertEqual(sums['large']['unallocated_amount'], '9.00')
                self.assertIsNone(sums['large']['allocated_amount'])
                self.assertEqual(result['rounding_totals']['total']['original_total'], '4119.485')
                self.assertEqual(result['rounding_totals']['total']['rounded_total'], '4099.00')
                mean = Decimal(result['groups'][0]['values']['avg']['raw'])
                self.assertEqual(mean.quantize(Decimal('0.000001')), Decimal('1.005488'))

    def test_invalid_decimal_and_date_cells_are_batched_and_redacted(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet['C4'], sheet['D4'] = 'Amount', 'Date'
        private_value = '/private/host/' + 'confidential' * 12
        for row_number in range(5, 11):
            sheet[f'C{row_number}'], sheet[f'D{row_number}'] = private_value, '2026-02-30'
        workbook.save(self.task / 'dirty.xlsx')
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'aggregates': {'rows': {'op': 'count'}},
                 'sources': {'f': {**source('dirty.xlsx', 'Sheet', 'C4:D10', {'Amount': 'decimal', 'Date': 'date'}), 'header_rows': 4}}}
        error = self.invoke(query, '--output-temp', 'result.json', expected=1)
        details = error['diagnostics']
        self.assertEqual(error['status'], 'error')
        self.assertIn('C5', error['error'])
        self.assertEqual(details['sheet'], "'Sheet'")
        self.assertEqual(details['invalid_cell_count'], 12)
        self.assertTrue(details['sample_truncated'])
        self.assertEqual([item['cell'] for item in details['sample_invalid_cells']],
                         [f'{col}{row}' for row in range(5, 10) for col in 'CD'])
        self.assertEqual(details['sample_invalid_cells'][0], {'cell': 'C5', 'row': 5, 'column': 'C',
                                                              'column_name': "'Amount'", 'declared_type': 'decimal',
                                                              'reason': 'Invalid decimal value'})
        self.assertEqual(details['sample_invalid_cells'][1]['declared_type'], 'date')
        self.assertNotIn('/private/host', json.dumps(error))
        self.assertEqual({path.name for path in self.task.iterdir()}, {'dirty.xlsx'})

    def test_cleaning_requires_opt_in_and_is_reported_per_source(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['Code', 'Amount'])
        sheet.append(['G01 ', 1])
        dimension = workbook.create_sheet('Dimension')
        dimension.append(['Code', 'Region'])
        dimension.append(['G01', 'East'])
        path = self.task / 'dirty.xlsx'
        workbook.save(path)
        types = {'Code': 'text', 'Amount': 'decimal'}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': source(path.name, 'Sheet', 'A1:B2', types), 'd': source(path.name, 'Dimension', 'A1:B2')},
                 'lookups': [{'source': 'd', 'on': [{'left': 'Code', 'right': 'Code'}],
                              'cardinality': 'many_to_one', 'select': {'region': 'Region'}}],
                 'group_by': ['region'], 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}}}
        strict = self.invoke(query, expected=1)
        self.assertEqual(strict['diagnostics']['sample_unmatched_keys'], [['G01 ']])
        sheet['B2'] = '￥50,000.00'
        workbook.save(path)
        strict = self.invoke(query, expected=1)
        self.assertEqual(strict['diagnostics']['sample_invalid_cells'][0]['cell'], 'B2')

        types.update(Code={'type': 'text', 'trim': True}, Amount={'type': 'decimal', 'allow_thousands': True, 'strip_prefix': '￥'})
        query['where'] = condition('Amount', 'ge', '50000.00')
        original = path.read_bytes()
        result = self.invoke(query)
        self.assertEqual(result['groups'][0]['key'], {'region': 'East'})
        self.assertEqual(result['groups'][0]['values']['total']['raw'], '50000.00')
        self.assertEqual(result['sources']['f']['cleaning_applied'], {'trimmed_text_cells': 1, 'cleaned_decimal_cells': 1})
        self.assertNotIn('cleaning_applied', result['sources']['d'])
        self.assertEqual(path.read_bytes(), original)
        for invalid in ('$50,000.00', '￥50,00.00', '￥'):
            with self.subTest(invalid=invalid):
                sheet['B2'] = invalid
                workbook.save(path)
                error = self.invoke(query, expected=1)
                self.assertEqual(error['diagnostics']['invalid_cell_count'], 1)
                self.assertEqual(error['diagnostics']['sample_invalid_cells'][0]['cell'], 'B2')

    def test_capabilities_list_actual_operations(self):
        result = self.invoke(None, '--capabilities')
        self.assertEqual(result['interface_version'], 1)
        self.assertFalse(result['supports_xml_recovery'])
        expected = {
            'aggregates_ops': {'sum', 'count', 'count_distinct', 'mean', 'median', 'quantile', 'min', 'max'},
            'derived_ops': {'add', 'subtract', 'multiply', 'divide', 'rank', 'share', 'period_change'},
            'where_ops': {'eq', 'ne', 'lt', 'le', 'gt', 'ge', 'in', 'not_in', 'contains', 'startswith', 'is_blank', 'not_blank'},
            'date_bucket_units': {'year', 'quarter', 'month'},
            'on_missing_policies': {'reject', 'blank'},
            'output_layouts': {'groups', 'keyed'},
        }
        for name, values in expected.items():
            self.assertCountEqual(result[name], values)

    def test_rejected_lookup_counts_all_rows_and_caps_distinct_samples(self):
        book = Workbook()
        facts = book.active
        facts.title = 'Fact'
        facts['A5'], facts['B5'] = 'Code', 'Amount'
        secret = '/private/host/sensitive'
        codes = ['0000', '0001', '0001', secret, *(f'{number:04}' for number in range(2, 14))]
        for row, code in enumerate(codes, 6):
            facts.cell(row, 1, code)
            facts.cell(row, 2, 1)
        dimension = book.create_sheet('Dimension')
        dimension.append(['Code', 'Group'])
        dimension.append(['0000', 'North'])
        book.save(self.task / 'data.xlsx')
        query = {
            'schema_version': 'tabular_compute_v1',
            'sources': {'fact': {**source('data.xlsx', 'Fact', 'A5:B21', {}), 'header_rows': 5},
                        'dim': source('data.xlsx', 'Dimension', 'A1:B2', {})},
            'from': 'fact', 'aggregates': {'rows': {'op': 'count'}},
            'lookups': [{'source': 'dim', 'on': [{'left': 'Code', 'right': 'Code'}],
                         'cardinality': 'many_to_one', 'select': {'Group': 'Group'}}],
        }
        error = self.invoke(query, '--output-temp', 'result.json', expected=1)
        evidence = error['diagnostics']
        self.assertEqual(error['status'], 'error')
        self.assertEqual(error['error'], 'No dimension row for a fact key. Check the dimension and key types, '
                         'or use on_missing="blank" to inspect the unmatched row count')
        self.assertEqual(set(evidence), {
            'lookup_source', 'lookup_index', 'unmatched_row_count', 'sample_unmatched_keys', 'sample_unmatched_row_numbers', 'sample_truncated',
        })
        self.assertEqual((evidence['lookup_source'], evidence['lookup_index'], evidence['unmatched_row_count']), ('dim', 0, 15))
        self.assertEqual(evidence['sample_unmatched_keys'], [['0001'], ['<redacted>'], *[[f'{n:04}'] for n in range(2, 10)]])
        self.assertEqual(evidence['sample_unmatched_row_numbers'], [7, 9, *range(10, 18)])
        self.assertTrue(evidence['sample_truncated'])
        self.assertNotIn(secret, json.dumps(error))
        self.assertNotIn(str(self.task), json.dumps(error))
        self.assertFalse((self.task / 'result.json').exists())
        query['lookups'][0]['on_missing'] = 'blank'
        result = self.invoke(query)
        self.assertEqual(result['lookups'][0]['unmatched_rows'], evidence['unmatched_row_count'])

    def lookup_query(self, fact_keys, dimension_keys, *, dimension_alias='dim', cardinality='many_to_one'):
        book = Workbook()
        fact = book.active
        fact.title = 'Fact'
        dimension = book.create_sheet('Dimension')
        for sheet, header, codes in ((fact, 5, fact_keys), (dimension, 8, dimension_keys)):
            sheet.cell(header, 1, 'Code')
            sheet.cell(header, 2, 'Value')
            for row, code in enumerate(codes, header + 1):
                if code is not None:
                    sheet.cell(row, 1, code)
                sheet.cell(row, 2, 1)
        book.save(self.task / 'keys.xlsx')
        return {
            'schema_version': 'tabular_compute_v1', 'from': 'fact', 'aggregates': {'rows': {'op': 'count'}},
            'sources': {'fact': {**source('keys.xlsx', 'Fact', f'A5:B{5 + len(fact_keys)}'), 'header_rows': 5},
                        dimension_alias: {**source('keys.xlsx', 'Dimension', f'A8:B{8 + len(dimension_keys)}'), 'header_rows': 8}},
            'lookups': [{'source': dimension_alias, 'on': [{'left': 'Code', 'right': 'Code'}],
                         'cardinality': cardinality, 'select': {'Group': 'Value'}, 'on_missing': 'blank'}],
        }

    def test_right_duplicate_diagnostics_bound_keys_rows_and_sensitive_values(self):
        secret_path = '/private/host/dimension-key'
        long_key = '会被遮蔽' * 80
        alias = '/private/host/dimension'
        keys = ['0000'] + [secret_path] * 7 + [long_key] * 2 + [
            f'{number:04}' for number in range(1, 11) for _ in range(2)
        ]
        query = self.lookup_query(['0000'], keys, dimension_alias=alias)
        error = self.invoke(query, '--output-temp', 'result.json', expected=1)
        self.assertIn('Duplicate right-side lookup key. Deduplicate the dimension', error['error'])
        self.assertEqual(error['diagnostics'], {
            'lookup_index': 0, 'lookup_source': '<redacted>', 'side': 'right',
            'duplicate_key_count': 12, 'duplicate_row_count': 29,
            'sample_duplicate_keys': [['<redacted>'], ['<redacted>'], *[[f'{n:04}'] for n in range(1, 9)]],
            'sample_duplicate_row_numbers': [[10, 11, 12, 13, 14], *[[row, row + 1] for row in range(17, 35, 2)]],
            'sample_truncated': True,
        })
        for sensitive in (secret_path, long_key, alias, str(self.task)):
            self.assertNotIn(sensitive, json.dumps(error, ensure_ascii=False))
        self.assertFalse((self.task / 'result.json').exists())

    def test_one_to_one_left_duplicate_samples_bound_each_key(self):
        query = self.lookup_query(['0001'] * 6 + ['0002'], ['0001', '0002'], cardinality='one_to_one')
        error = self.invoke(query, expected=1)
        self.assertIn('Duplicate left-side lookup key', error['error'])
        self.assertIn('cardinality="many_to_one"', error['error'])
        self.assertEqual(error['diagnostics'], {
            'lookup_index': 0, 'lookup_source': 'dim', 'side': 'left',
            'duplicate_key_count': 1, 'duplicate_row_count': 6, 'sample_duplicate_keys': [['0001']],
            'sample_duplicate_row_numbers': [[6, 7, 8, 9, 10]], 'sample_truncated': True,
        })
        query['lookups'][0]['cardinality'] = 'many_to_one'
        self.assertEqual(self.invoke(query)['matched_rows'], 7)

    def test_blank_lookup_keys_report_physical_rows_on_both_sides(self):
        blank_keys = ['0001'] + [None, ''] * 6
        for side, start in (('left', 7), ('right', 10)):
            with self.subTest(side=side):
                fact = blank_keys if side == 'left' else ['0001']
                dimension = blank_keys if side == 'right' else ['0001']
                query = self.lookup_query(fact, dimension)
                query['where'] = {'column': 'Code', 'op': 'not_blank'}
                error = self.invoke(query, expected=1)
                self.assertIn(f'Lookup keys may not be blank on the {side} side', error['error'])
                if side == 'left':
                    self.assertIn('where runs after lookups', error['error'])
                self.assertEqual(error['diagnostics'], {
                    'lookup_index': 0, 'lookup_source': 'dim', 'side': side, 'blank_row_count': 12,
                    'sample_blank_row_numbers': list(range(start, start + 10)), 'sample_truncated': True,
                })

    def test_large_conditioned_group_and_pivot(self):
        book = Workbook()
        book.epoch = CALENDAR_MAC_1904
        detail = book.active
        detail.title = '明细'
        detail.append(['编号', '日期', '金额', '状态', '类别', '业务号'])
        for idx in range(1250):
            for key, date, amount, status, kind, ticket in (
                ('001', 44196, .1, '完成', '专项1', idx),
                ('001', '2026-01-01', .2, '完成', '专项2', idx),
                ('002', '2026-01-01', .4, '完成', '正常', idx),
                ('002', '2026-01-01', 500, 9, '正常', idx),
            ):
                detail.append([key, date, amount, status, kind, ticket])
        book.save(self.task / 'fact.xlsx')
        dim_book = Workbook()
        dim = dim_book.active
        dim.title = '机构'
        dim.append(['编号', '区域'])
        dim.append(['001', '东部'])
        dim.append(['002', '东部'])
        dim_book.save(self.task / 'dim.xlsx')
        query = {
            'schema_version': 'tabular_compute_v1',
            'sources': {'fact': source('fact.xlsx', '明细', 'A1:F5001', {'编号': 'text', '金额': 'decimal', '日期': 'date'}),
                        'dim': source('dim.xlsx', '机构', 'A1:B3', {'编号': 'text'})},
            'from': 'fact', 'lookups': [{'source': 'dim', 'on': [{'left': '编号', 'right': '编号'}],
                                       'cardinality': 'many_to_one', 'select': {'区域': '区域'}}],
            'where': {'and': [{'column': '编号', 'op': 'not_blank'},
                              {'or': [condition('类别', 'startswith', '专项'), condition('类别', 'in', ['正常'])]}]},
            'date_buckets': [{'column': '日期', 'as': '月份', 'unit': 'month'}],
            'group_by': ['编号', '月份'],
            'aggregates': {'入账额': {'op': 'sum', 'column': '金额', 'where': condition('状态', 'eq', '完成')},
                           '唯一': {'op': 'count_distinct', 'column': '业务号'},
                           '中位': {'op': 'median', 'column': '金额'},
                           '分位': {'op': 'quantile', 'column': '金额', 'q': '0.25'}},
            'derived': {'同比': {'op': 'period_change', 'metric': '入账额', 'period': '月份',
                                  'offset': 12, 'partition_by': ['编号'], 'on_missing': 'blank'},
                        '份额': {'op': 'share', 'metric': '入账额', 'partition_by': ['月份']},
                        '排名': {'op': 'rank', 'metric': '入账额', 'partition_by': ['月份']}},
            'formats': {'入账额': {'decimals': 2}, '同比': {'decimals': 2, 'percent': True}},
            'output': {'layout': 'keyed', 'key_by': ['编号', '月份']},
            'pivot': {'rows': ['区域'], 'columns': ['月份'], 'metrics': ['入账额', '唯一']},
        }
        # 1904-01-01 plus 44196 days is 2025-01-01.
        start = time.monotonic()
        result = self.invoke(query)
        print(f'compute 5000 rows: {time.monotonic() - start:.3f}s')
        self.assertEqual(result['matched_rows'], 5000)
        self.assertEqual(result['sources']['fact']['date_system'], '1904')
        previous = result['by_key']['["001","2025-01"]']['values']
        current = result['by_key']['["001","2026-01"]']['values']
        self.assertEqual(previous['入账额']['display'], '125.00')
        self.assertEqual(current['入账额']['display'], '250.00')
        self.assertEqual(current['同比'], {'raw': '1', 'display': '100.00%'})
        self.assertEqual(current['唯一']['raw'], 1250)
        self.assertEqual(current['排名']['raw'], 2)
        other = result['by_key']['["002","2026-01"]']['values']
        self.assertEqual(other['中位']['raw'], '250.20')
        self.assertEqual(other['分位']['raw'], '0.400')
        self.assertEqual(result['pivot']['rows'][0]['cells'][1]['入账额']['display'], '750.00')
        query['top_n'] = {'metric': '入账额', 'n': 1, 'partition_by': ['月份']}
        limited = self.invoke(query)
        self.assertNotIn('["001","2026-01"]', limited['by_key'])
        self.assertEqual(limited['pivot'], result['pivot'])

    def test_exact_handoff_and_conflict_protection(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['编号', '金额'])
        sheet.append([1, 0.1])
        sheet.append([1, 0.2])
        sheet['A2'].number_format = sheet['A3'].number_format = '000'
        book.save(self.task / 'fact.xlsx')
        spec = source('fact.xlsx', 'Sheet', 'A1:B3', {'编号': 'text'})
        query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': spec}, 'from': 'f',
                 'group_by': ['编号'], 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}},
                 'output': {'layout': 'keyed', 'key_by': ['编号']}}
        receipt = self.invoke(query, '--output-temp', 'result.json')
        data = (self.task / 'result.json').read_bytes()
        self.assertEqual(json.loads(data)['by_key']['["001"]']['values']['合计']['raw'], '0.3')
        self.invoke(query, '--output-temp', 'result.json', expected=1)
        self.assertEqual((self.task / 'result.json').read_bytes(), data)
        closed = self.invoke(None, '--cleanup', receipt['cleanup_manifest'])
        self.assertTrue(closed['cleanup_complete'])
        self.assertEqual(sorted(path.name for path in self.task.iterdir()), ['fact.xlsx'])

        second = self.invoke(query, '--output-temp', 'changed.json')
        changed = self.task / 'changed.json'
        changed.write_text('replacement content', encoding='utf-8')
        refused = self.invoke(None, '--cleanup', second['cleanup_manifest'], expected=1)
        self.assertFalse(refused['cleanup_complete'])
        self.assertEqual(changed.read_text(encoding='utf-8'), 'replacement content')

    def test_date_1900_zero_policies_and_lookup_cardinality(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['编号', '日期', '金额'])
        sheet.append(['001', 61, 0])
        sheet.append(['001', '1900-03-02', 0])
        dim = book.create_sheet('维表')
        dim.append(['编号', '区域'])
        dim.append(['001', '甲'])
        book.save(self.task / 'fact.xlsx')
        query = {'schema_version': 'tabular_compute_v1',
                 'sources': {'f': source('fact.xlsx', 'Sheet', 'A1:C3', {'日期': 'date'}),
                             'd': source('fact.xlsx', '维表', 'A1:B2')},
                 'from': 'f', 'lookups': [{'source': 'd', 'on': [{'left': '编号', 'right': '编号'}],
                                          'cardinality': 'many_to_one', 'select': {'区域': '区域'}}],
                 'date_buckets': [{'column': '日期', 'as': '季度', 'unit': 'quarter'}], 'group_by': ['季度', '区域'],
                 'where': {'and': [condition('编号', 'contains', '00'), condition('区域', 'not_in', ['乙'])]},
                 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}},
                 'derived': {'占比': {'op': 'share', 'metric': '合计', 'zero_denominator': 'blank'}}}
        result = self.invoke(query)
        self.assertEqual(result['groups'][0]['key'], {'季度': '1900-Q1', '区域': '甲'})
        self.assertIsNone(result['groups'][0]['values']['占比']['raw'])
        query['derived']['占比']['zero_denominator'] = 'reject'
        self.assertIn('Zero denominator', self.invoke(query, expected=1)['error'])
        query['lookups'][0]['cardinality'] = 'one_to_one'
        self.assertIn('Duplicate left', self.invoke(query, expected=1)['error'])

    def test_missing_formula_cache_is_partial(self):
        book = Workbook()
        book.active.append(['金额'])
        book.active.append(['=1+2'])
        book.save(self.task / 'fact.xlsx')
        query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': source('fact.xlsx', 'Sheet', 'A1:A2')},
                 'from': 'f', 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}}}
        result = self.invoke(query, expected=3)
        self.assertEqual(result['sources']['f']['unavailable'], {'missing_cache': 1})
        self.assertIsNone(result['groups'][0]['values']['合计']['raw'])

    def test_formula_error_cache_stays_partial_with_cleaning_enabled(self):
        workbook = Workbook()
        workbook.active.append(['Amount'])
        workbook.active.append(['=1/0'])
        buffer = BytesIO()
        workbook.save(buffer)
        with ZipFile(buffer) as original, ZipFile(self.task / 'errors.xlsx', 'w') as target:
            for name in original.namelist():
                data = original.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    sheet = ElementTree.fromstring(data)
                    namespace = {'sheet': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                    cell = sheet.find(".//sheet:c[@r='A2']", namespace)
                    self.assertIsNotNone(cell)
                    self.assertEqual(cell.findtext('sheet:f', namespaces=namespace), '1/0')
                    cached = cell.find('sheet:v', namespace)
                    self.assertIsNotNone(cached)
                    cell.set('t', 'e')
                    cached.text = '#DIV/0!'
                    data = ElementTree.tostring(sheet, encoding='utf-8')
                target.writestr(name, data)
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': source('errors.xlsx', 'Sheet', 'A1:A2',
                                         {'Amount': {'type': 'decimal', 'strip_prefix': '#', 'allow_thousands': True}})},
                 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}}}
        result = self.invoke(query, expected=3)
        self.assertEqual(result['sources']['f']['unavailable'], {'cell_error': 1})
        self.assertNotIn('cleaning_applied', result['sources']['f'])
        self.assertIsNone(result['groups'][0]['values']['total']['raw'])


if __name__ == '__main__':
    unittest.main()
