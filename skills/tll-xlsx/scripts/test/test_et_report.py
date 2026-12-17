"""ET multi-sheet reports, internal formulas and stable report operations."""
from contextlib import closing, redirect_stdout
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
from openpyxl import load_workbook

# unittest discovery needs the script paths before importing these modules.
# pylint: disable=wrong-import-position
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


class ETReportTests(unittest.TestCase):
    """Use the plan API and hosted runner with an isolated task directory."""

    def setUp(self):
        task = TaskDirectory()
        self.addCleanup(task.cleanup)
        cells = {
            'A1': _cell('编号'), 'B1': _cell('部门'),
            'C1': _cell('金额'), 'D1': _cell('成本'),
            'A2': _cell('001'), 'B2': _cell('甲'),
            'C2': _cell('12', 'number'), 'D2': _cell('3', 'number'),
            'A3': _cell('002'), 'B3': _cell('乙'),
            'C3': _cell('5', 'number'), 'D3': _cell('2', 'number'),
            'A4': _cell('003'), 'B4': _cell('丙'),
            'C4': _cell('12', 'number'), 'D4': _cell('4', 'number'),
            'A5': _cell('004'), 'B5': _cell('丁'),
            'C5': _cell('2', 'number'), 'D5': _cell('1', 'number'),
        }
        self.cells = cells
        self.source = {
            'schema_version': 'biff8_readonly_v1', 'status': 'ok', 'partial': False,
            'date_system': '1900', 'biff_parsed': True, 'cell_count': len(cells),
            'cell_value_coverage': 'complete_within_declared_sheets',
            'omissions_affect_cell_values': False,
            'sheets': [{'name': '明细', 'cells': cells}],
        }

    def _source(self):
        return SimpleNamespace(cells={'明细': self.cells}, date1904=False)

    def _invoke(self, plan, *args):
        raw = json.dumps(self.source, default=str).encode('utf-8')
        Path('source.et').write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        output = StringIO()
        data = json.dumps(plan, ensure_ascii=False).encode('utf-8')
        argv = ['run_xlsx_task.py', '--ai-notice', '--et-plan', 'source.et',
                '--expected-sha256', digest, *args]
        with (TextIOWrapper(BytesIO(data)) as stream,
              patch.object(sys, 'stdin', stream),
              patch.object(sys, 'argv', argv), patch.dict(os.environ)):
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({
                'commonParam': [{'name': 'questionId', 'value': 'route'}]})
            with patch('xlsx_et_batch._extract', return_value=raw), redirect_stdout(output):
                code = run_xlsx_task.main()
        return code, json.loads(output.getvalue())

    def test_multi_sheet_reports_publish_rank_totals_ratios_and_sums(self):
        """Check two report sheets and formula caches in the published workbook."""
        self.cells['C2'].update(formula={}, cache_status='unverified')
        plan = {'outputs': [{
            'output': '报告.xlsx', 'sheets': [
                {'sheet': '明细', 'target': '排名汇总',
                 'columns': ['部门', '金额', '成本'],
                 'order_by': [{'field': '金额', 'descending': True}],
                 'rank_by': '金额', 'total': ['金额', '成本'],
                 'ratio': {'numerator': '金额', 'denominator': '成本',
                           'label': '金额成本比'}},
                {'sheet': '明细', 'target': '分组', 'sum': '金额',
                 'group_by': ['部门'], 'label': '金额小计',
                 'order_by': [{'field': '金额小计', 'descending': True}]},
            ]
        }]}
        code, receipt = self._invoke(plan, '--use-cached-values')
        self.assertEqual(code, 0, receipt)
        file_receipt = receipt['files'][0]
        self.assertTrue(file_receipt['business_content_verified'])
        self.assertEqual(file_receipt['et_transfer']['generated_report_formulas'], 6)
        self.assertEqual(len(file_receipt['et_transfer']['sheet_reports']), 2)

        book = Workbook.load('output/route/报告.xlsx')
        self.assertEqual(list(book.cells)[:2], ['排名汇总', '分组'])
        summary = book.cells['排名汇总']
        self.assertEqual([summary[f'A{row}']['value'] for row in range(2, 6)],
                         ['甲', '丙', '乙', '丁'])
        self.assertEqual([summary[f'D{row}']['value'] for row in range(2, 6)],
                         [Decimal(1), Decimal(1), Decimal(3), Decimal(4)])
        self.assertIsNone(summary['C2']['formula'])
        self.assertEqual(summary['B6']['formula'], 'SUM(B2:B5)')
        self.assertEqual(summary['B6']['value'], Decimal(31))
        self.assertEqual(summary['C6']['formula'], 'SUM(C2:C5)')
        self.assertEqual(summary['C6']['value'], Decimal(10))
        self.assertEqual(summary['E2']['formula'], 'B2/C2')
        self.assertEqual(summary['E2']['value'], Decimal(4))
        self.assertEqual(summary['E4']['formula'], 'B4/C4')
        self.assertEqual(summary['E4']['value'], Decimal('2.5'))
        grouped = book.cells['分组']
        self.assertEqual([grouped[f'A{row}']['value'] for row in range(2, 6)],
                         ['甲', '丙', '乙', '丁'])
        self.assertEqual(grouped['B2']['value'], Decimal(12))

        data = Path('output/route/报告.xlsx').read_bytes()
        with (
            BytesIO(data) as formula_stream,
            BytesIO(data) as cache_stream,
            closing(load_workbook(formula_stream, data_only=False, read_only=True)) as formulas,
            closing(load_workbook(cache_stream, data_only=True, read_only=True)) as cached,
        ):
            self.assertEqual(formulas['排名汇总']['B6'].value, '=SUM(B2:B5)')
            self.assertEqual(formulas['排名汇总']['E2'].value, '=B2/C2')
            self.assertEqual(formulas['排名汇总']['C2'].data_type, 'n')
            self.assertEqual(cached['排名汇总']['B6'].value, 31)
            self.assertEqual(cached['排名汇总']['E2'].value, 4)

    def test_order_by_is_stable_and_keeps_null_values_last(self):
        """Sort populated values first while preserving ties and blank order."""
        cells = {
            'A1': _cell('名称'), 'B1': _cell('数量'),
            'A2': _cell('先'), 'B2': _cell('3', 'number'),
            'A3': _cell('空甲'), 'A4': _cell('后'),
            'B4': _cell('7', 'number'), 'A5': _cell('空乙'),
        }
        source = SimpleNamespace(cells={'明细': cells}, date1904=False)
        target, metrics = project(source, {
            'sheet': '明细', 'target': '排序', 'columns': ['名称', '数量'],
            'order_by': [{'field': '数量', 'descending': True}],
        })
        output = target.cells['排序']
        self.assertEqual(metrics['output_data_rows'], 4)
        self.assertEqual([output[f'A{row}']['value'] for row in range(2, 6)],
                         ['后', '先', '空甲', '空乙'])

    def test_report_validation_rejects_missing_zero_duplicate_and_empty_inputs(self):
        """Reject report requests whose named fields cannot be safely calculated."""
        source = self._source()
        cases = [
            ({'sheet': '明细', 'columns': ['金额', '部门'], 'rank_by': '部门'}, 'numeric'),
            ({'sheet': '明细', 'columns': ['金额', '成本'], 'total': ['金额']}, 'nonfirst'),
            ({'sheet': '明细', 'columns': ['金额', '成本'],
              'ratio': {'numerator': '金额', 'denominator': '成本', 'label': '比值'}}, None),
        ]
        zero = dict(self.cells)
        zero['D2'] = _cell('0', 'number')
        source_with_zero = SimpleNamespace(cells={'明细': zero}, date1904=False)
        cases[-1] = (cases[-1][0], 'zero')
        for request, message in cases[:2]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                project(source, request)
        with self.assertRaisesRegex(ValueError, 'zero'):
            project(source_with_zero, cases[-1][0])

        missing = dict(self.cells)
        missing.pop('D3')
        source_with_missing = SimpleNamespace(cells={'明细': missing}, date1904=False)
        with self.assertRaisesRegex(ValueError, 'Every row'):
            project(source_with_missing, cases[-1][0])

    def test_multi_sheet_contract_rejects_duplicates_nested_and_empty_sheets(self):
        """Reject ambiguous targets and child requests outside the fixed contract."""
        source = self._source()
        one = {'sheet': '明细', 'target': '同名', 'columns': ['编号']}
        duplicate = {'output': 'bad.xlsx', 'sheets': [one, dict(one)]}
        with self.assertRaisesRegex(ValueError, 'unique'):
            project(source, duplicate)
        for child in ({**one, 'output': 'other.xlsx'}, {**one, 'sheets': [one]}):
            with self.subTest(child=child), self.assertRaisesRegex(ValueError, 'cannot nest'):
                project(source, {'output': 'bad.xlsx', 'sheets': [child]})
        empty = {'sheet': '明细', 'target': '空', 'columns': ['编号'],
                 'filters': [{'column': '金额', 'op': '>', 'value': 99}]}
        with self.assertRaisesRegex(ValueError, 'no data rows'):
            project(source, {'output': 'bad.xlsx', 'sheets': [empty]})
        too_many = {'output': 'bad.xlsx', 'sheets': [one] * 13}
        with self.assertRaisesRegex(ValueError, '1 to 12'):
            project(source, too_many)

    def test_output_only_request_keeps_existing_copy_behavior(self):
        """Keep the preexisting output-only projection identity contract."""
        source = self._source()
        target, metrics = project(source, {'output': 'copy.xlsx'})
        self.assertIs(target, source)
        self.assertIsNone(metrics)


if __name__ == '__main__':
    unittest.main()
