"""Independent public CLI checks for the two spreadsheet readers."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_compute_phase4 as base
from test_compute_phase10 import workbook


class BusinessSemantics(unittest.TestCase):
    """Use only saved workbook content and independently specified expectations."""

    def test_quarters_and_amounts(self):
        helper = base.TestComputePhase4()
        options = {'types': {'统计期': {'type': 'date', 'period_start': True}, '机构': 'text',
                             'amount': {'type': 'decimal', 'allow_thousands': True, 'allow_parentheses': True},
                             '比例': {'type': 'decimal', 'allow_percent': True}},
                   'top_level': {'date_buckets': [{'column': '统计期', 'as': '季', 'unit': 'quarter'}],
                                 'group_by': ['季'], 'aggregates': {'total': {'op': 'sum', 'column': 'amount'},
                                                                   'rate': {'op': 'sum', 'column': '比例'}}}}
        rows = [('0012', '2024年第一季度', '1,250.50', '12.5%'), ('0001', '2024-Q2', '(250.25)', '25％'),
                ('123456789012345678', '2024年6月', '100.00', 0.5), ('0012', '2024年2月29日 23:59:59', 2, 0)]
        for variant in helper.variants():
            with self.subTest(variant=variant):
                result = helper.run_compute(variant, ['机构', '统计期', 'amount', '比例'], rows, options)
                totals = result['reconciliation']['control_totals']
                self.assertEqual(totals, {'total': '1102.25', 'rate': '0.875'})
                self.assertEqual({row['key']['季']: row['values']['total']['raw'] for row in result['groups']},
                                 {'2024-Q1': '1252.50', '2024-Q2': '-150.25'})

    def test_identifier_guard(self):
        helper = base.TestComputePhase4()
        for variant in helper.variants():
            with self.subTest(variant=variant):
                for value in ('00018', '123456789012345678'):
                    result = helper.run_compute(variant, ['amount'], [(value,)], {'expected': 1})
                    self.assertIn('identifier', json.dumps(result))
                result = helper.run_compute(variant, ['amount'], [('00018',)], {'types': {'amount': 'decimal'}})
                self.assertEqual(result['reconciliation']['control_totals']['total'], '18')

    def test_formula_evidence(self):
        for skill, _, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as directory:
                name = '报账.' + suffix
                rows = [('数量', '单价', '账面'), (4, 15, 60), (3, 17, 99), (2, 12, base.formula_no_cache('A4*B4')),
                        (1, 3, base.formula_no_cache('A5/B5')), (2, 0, base.formula_no_cache('A6/B6')),
                        (1, 1, base.formula_no_cache('SUM(A2:A4)')), ('007', 1, base.formula_no_cache('A8+B8'))]
                workbook(Path(directory)/name, {'报账': (rows, {'C2': 'A2*B2', 'C3': 'A3*B3'}, [])})
                folder = base.ROOT/'skills'/skill/'scripts'
                cmd = [str(folder/'et_cli.py'), 'run'] if skill == 'et' else [str(folder/'xlsx_cli.py'), 'run', 'read']
                proc = subprocess.run([sys.executable, '-I', '-B', *cmd, name], cwd=directory, capture_output=True, timeout=30, check=False)
                self.assertIn(proc.returncode, (0, 3), proc.stderr)
                cells = {r['row']: r['cells']['C'] for r in json.loads(proc.stdout)['items'] if r['kind'] == 'row'}
                for row, status, number in [(2, 'matched', '60'), (3, 'mismatch', '51'), (4, 'candidate', '24'), (7, 'candidate', '9')]:
                    self.assertEqual(cells[row]['formula_meta']['check'], dict(status=status, calculated=number, method='direct_decimal'))
                self.assertEqual(cells[3]['v'], '99')
                self.assertIsNone(cells[4]['v'])
                self.assertEqual(cells[4]['cache'], 'missing')
                for row in (5, 6, 8):
                    self.assertNotIn('check', cells[row].get('formula_meta', {}))
