# SPDX-License-Identifier: MIT
"""Exercise configurable ET report operations and published formula caches."""
from contextlib import redirect_stdout
from decimal import Decimal
from io import BytesIO, StringIO, TextIOWrapper
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / 'test')]
from task_directory import TaskDirectory
from stdlib_xlsx import Workbook
import run_xlsx_task
from xlsx_et_plan import project


def _cell(value, kind='text'):
    if kind == 'number':
        value = Decimal(value)
    return {'type': kind, 'value': value}


class ETReportOpsTests(unittest.TestCase):
    """Keep report requests bounded and verify final cached formula values."""

    def setUp(self):
        task = TaskDirectory()
        self.addCleanup(task.cleanup)
        self.cells = {
            'A1': _cell('部门'), 'B1': _cell('编号'),
            'C1': _cell('金额'), 'D1': _cell('成本'),
            'A2': _cell('甲'), 'B2': _cell('001'),
            'C2': _cell('10', 'number'), 'D2': _cell('2', 'number'),
            'A3': _cell('乙'), 'B3': _cell('002'),
            'C3': _cell('6', 'number'), 'D3': _cell('3', 'number'),
            'A4': _cell('甲'), 'B4': _cell('003'),
            'C4': _cell('10', 'number'), 'D4': _cell('4', 'number'),
            'A5': _cell('丙'), 'B5': _cell('004'),
            'C5': _cell('3', 'number'), 'D5': _cell('1', 'number'),
            'B6': _cell('005'), 'C6': _cell('4', 'number'),
            'D6': _cell('2', 'number'),
            'A7': _cell('甲'), 'B7': _cell('006'),
            'C7': _cell('5', 'number'), 'D7': _cell('1', 'number'),
        }
        self.source_payload = {
            'schema_version': 'biff8_readonly_v1', 'status': 'ok',
            'partial': False, 'date_system': '1900', 'biff_parsed': True,
            'cell_count': len(self.cells),
            'cell_value_coverage': 'complete_within_declared_sheets',
            'omissions_affect_cell_values': False,
            'sheets': [{'name': '明细', 'cells': self.cells}],
        }

    def _source(self):
        return SimpleNamespace(cells={'明细': self.cells}, date1904=False)

    def _invoke(self, plan):
        raw = json.dumps(self.source_payload, default=str).encode('utf-8')
        Path('source.et').write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        output = StringIO()
        data = json.dumps(plan, ensure_ascii=False).encode('utf-8')
        argv = ['run_xlsx_task.py', '--ai-notice', '--et-plan', 'source.et',
                '--expected-sha256', digest]
        with (TextIOWrapper(BytesIO(data)) as stream,
              patch.object(sys, 'stdin', stream),
              patch.object(sys, 'argv', argv), patch.dict(os.environ)):
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({
                'commonParam': [{'name': 'questionId', 'value': 'report-ops'}]})
            with patch('xlsx_et_batch._extract', return_value=raw), redirect_stdout(output):
                code = run_xlsx_task.main()
        return code, json.loads(output.getvalue())

    def test_sum_format_matches_details(self):
        """Check the archived workbook with an independent reader."""
        from openpyxl import load_workbook
        for row in range(2, 8):
            self.cells[f'C{row}']['numeric_interpretation'] = {'format_code': '0.00'}
        spec = {'output': 'sum.xlsx', 'sheet': '明细', 'columns': ['编号', '金额'],
                'totals': {'label': '合计', 'columns': {'金额': {'op': 'sum'}}}}
        code, receipt = self._invoke({'outputs': [spec]})
        self.assertEqual(code, 0, receipt)
        book = load_workbook('output/report-ops/sum.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.active['B8'].value, '=SUM(B2:B7)')
        self.assertEqual([book.active[f'B{row}'].number_format for row in range(2, 9)], ['0.00'] * 7)

    def test_rank_methods_honor_partition_ties(self):
        """Verify competition, dense, ordinal and average ranking in one partition."""
        expected = {
            'competition': [Decimal(1), Decimal(1), Decimal(3)],
            'dense': [Decimal(1), Decimal(1), Decimal(2)],
            'ordinal': [Decimal(1), Decimal(2), Decimal(3)],
            'average': [Decimal('1.5'), Decimal('1.5'), Decimal(3)],
        }
        for method, ranks in expected.items():
            with self.subTest(method=method):
                target, _ = project(self._source(), {
                    'sheet': '明细', 'target': '排名',
                    'columns': ['部门', '编号', '金额'],
                    'rank': {'field': '金额', 'partition_by': ['部门'],
                             'descending': True, 'method': method, 'label': '名次'},
                })
                output = target.cells['排名']
                self.assertEqual([output[f'D{row}']['value'] for row in (2, 4, 7)], ranks)

    def test_compute_only_options_point_to_result_handoff(self):
        for key in ('aggregates', 'row_products'):
            with self.assertRaisesRegex(ValueError, 'compute --output-temp.*--from-compute'):
                project(self._source(), dict(sheet='明细', **{key: {}}))

    def test_units_run_before_report_operations(self):
        """Confirm unit declarations update projected labels and values."""
        target, _ = project(self._source(), {
            'sheet': '明细', 'target': '单位', 'columns': ['金额', '成本'],
            'units': {'金额': {'from_unit': '元', 'to_unit': '万元'}},
        })
        output = target.cells['单位']
        self.assertEqual(output['A1']['value'], '金额（万元）')
        self.assertEqual(output['A2']['value'], Decimal('0.001'))

    def test_custom_numeric_order_accepts_integer_plan_values(self):
        """Normalize JSON integer order values to the ET Decimal representation."""
        target, _ = project(self._source(), {
            'sheet': '明细', 'target': '数值排序', 'columns': ['编号', '金额'],
            'order_by': {'field': '金额', 'custom_order': [6, 10], 'unknown': 'last'},
        })
        output = target.cells['数值排序']
        self.assertEqual([output[f'B{row}']['value'] for row in range(2, 8)],
                         [Decimal(6), Decimal(10), Decimal(10),
                          Decimal(3), Decimal(4), Decimal(5)])

    def test_custom_order_formulas_totals_and_real_publish(self):
        """Sort custom categories, calculate ratios, then inspect the delivered XLSX."""
        report = {
            'sheet': '明细', 'target': '报告',
            'columns': ['部门', '编号', '金额', '成本'],
            'order_by': {'field': '部门', 'custom_order': ['乙', '甲'],
                         'unknown': 'last', 'nulls': 'first'},
            'formula_columns': [
                {'label': '净额', 'op': 'subtract', 'left': '金额', 'right': '成本'},
                {'label': '增幅', 'op': 'growth_rate', 'left': '成本', 'right': '金额'},
                {'label': '总量', 'op': 'add', 'left': '金额', 'right': '成本'},
                {'label': '乘积', 'op': 'multiply', 'left': '金额', 'right': '成本'},
                {'label': '单价', 'op': 'divide', 'left': '金额', 'right': '成本'},
            ],
            'rank': {'field': '金额', 'partition_by': ['部门'],
                     'descending': True, 'method': 'competition', 'label': '名次'},
            'totals': {'label': '合计', 'columns': {
                '编号': {'op': 'count'}, '金额': {'op': 'sum'},
                '成本': {'op': 'average'}, '净额': {'op': 'sum'},
                '总量': {'op': 'min'}, '乘积': {'op': 'max'},
                '金额成本比': {'op': 'ratio_of_sums',
                               'numerator': '金额', 'denominator': '成本'},
            }},
        }
        companion = {
            'sheet': '明细', 'target': '交叉汇总',
            'columns': ['编号', '成本'],
            'formula_columns': [{'label': '报告金额合计', 'op': 'sheet_sum',
                                 'sheet': '报告', 'field': '金额'}],
        }
        plan = {'outputs': [{'output': '报告.xlsx', 'sheets': [report, companion]}]}
        code, receipt = self._invoke(plan)
        self.assertEqual(code, 0, receipt)
        self.assertTrue(receipt['files'][0]['business_content_verified'])
        book = Workbook.load('output/report-ops/报告.xlsx')
        summary = book.cells['报告']
        self.assertEqual([summary.get(f'A{row}', {}).get('value') for row in range(2, 8)],
                         [None, '乙', '甲', '甲', '甲', '丙'])
        self.assertEqual(summary['E3']['formula'], 'C3-D3')
        self.assertEqual(summary['F3']['formula'], '(C3-D3)/D3')
        self.assertEqual(summary['G3']['formula'], 'C3+D3')
        self.assertEqual(summary['H3']['formula'], 'C3*D3')
        self.assertEqual(summary['I3']['formula'], 'C3/D3')
        self.assertEqual(summary['G8']['formula'], 'MIN(G2:G7)')
        self.assertEqual(summary['H8']['formula'], 'MAX(H2:H7)')
        self.assertEqual(summary['K8']['formula'], 'SUM(C2:C7)/SUM(D2:D7)')
        self.assertEqual(summary['K8']['value'], Decimal(38) / Decimal(13))
        self.assertEqual(summary['C8']['value'], Decimal(38))
        self.assertEqual(summary['D8']['value'], Decimal(13) / Decimal(6))
        self.assertEqual(summary['G8']['value'], Decimal(4))
        self.assertEqual(summary['H8']['value'], Decimal(40))
        self.assertEqual(summary['B8']['value'], Decimal(6))
        cross = book.cells['交叉汇总']
        self.assertEqual(cross['C2']['formula'], "SUM('报告'!C2:C7)")
        self.assertEqual(cross['C2']['value'], Decimal(38))
        self.assertEqual(cross['C7']['value'], Decimal(38))

    def test_report_requests_reject_unsupported_or_unsafe_cases(self):
        """Reject unknown custom values, zero denominators and formula injection."""
        source = self._source()
        base = {'sheet': '明细', 'target': '拒绝', 'columns': ['部门', '金额', '成本']}
        cases = [
            ({**base, 'order_by': {'field': '部门', 'custom_order': ['乙'],
                                   'unknown': 'reject'}}, 'outside custom_order'),
            ({**base, 'formula_columns': [{'label': '坏', 'op': 'SUM(A1:A2)',
                                           'left': '金额', 'right': '成本'}]},
             'Unsupported formula_columns'),
            ({**base, 'formula_columns': [{'label': '坏', 'op': 'divide',
                                           'left': '金额', 'right': '成本'}]}, None),
            ({**base, 'rank': {'field': '金额', 'partition_by': ['部门'],
                               'descending': True, 'method': 'random', 'label': '名次'}},
             'Invalid rank'),
        ]
        for request, message in cases:
            with self.subTest(request=request):
                if message:
                    with self.assertRaisesRegex(ValueError, message):
                        project(source, request)
                else:
                    zero = dict(self.cells)
                    zero['D3'] = _cell('0', 'number')
                    with self.assertRaisesRegex(ValueError, 'denominator cannot be zero'):
                        project(SimpleNamespace(cells={'明细': zero}, date1904=False), request)
        zero_base = dict(self.cells)
        zero_base['D3'] = _cell('0', 'number')
        growth = {**base, 'formula_columns': [{'label': '增幅', 'op': 'growth_rate',
                                               'left': '成本', 'right': '金额'}]}
        with self.assertRaisesRegex(ValueError, 'growth_rate base cannot be zero'):
            project(SimpleNamespace(cells={'明细': zero_base}, date1904=False), growth)
        zero_totals = {**base, 'totals': {'label': '合计', 'columns': {
            '比值': {'op': 'ratio_of_sums', 'numerator': '金额', 'denominator': '成本'}}}}
        zero = dict(self.cells)
        for ref in ('D2', 'D3', 'D4', 'D5', 'D6', 'D7'):
            zero[ref] = _cell('0', 'number')
        with self.assertRaisesRegex(ValueError, 'ratio_of_sums denominator'):
            project(SimpleNamespace(cells={'明细': zero}, date1904=False), zero_totals)


if __name__ == '__main__':
    unittest.main()
