"""Independent business oracles for physical cell loss and local formula recovery."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import test_compute_phase4 as base
from test_compute_phase10 import workbook


def replace_body(path, old, new):
    """Corrupt exactly one record without involving the production decoder."""
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    key = 'xl/worksheets/sheet1.xml'
    assert parts[key].count(old) == 1
    parts[key] = parts[key].replace(old, new)
    with ZipFile(path, 'w') as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


class TrustTests(unittest.TestCase):
    """Read original bytes through each CLI, including negative and budget cases."""

    def sources(self, rows, formulas=None):
        for skill, entry, ext in base.PROVIDERS:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('业务.'+ext)
                workbook(path, {'明细': (rows, formulas or {}, [])})
                scripts = base.ROOT/'skills'/skill/'scripts'
                reader = [str(scripts/'et_cli.py'), 'run'] if skill == 'et' else [str(scripts/'xlsx_cli.py'), 'run', 'read']
                yield path, [str(scripts/entry), 'compute'], reader

    def invoke(self, path, cmd, code, query=None):
        digest = hashlib.sha256(path.read_bytes()).digest()
        proc = subprocess.run([sys.executable, '-I', '-B', *cmd], cwd=path.parent, input=json.dumps(query).encode() if query else None,
                              capture_output=True, timeout=45, check=False)
        self.assertEqual(proc.returncode, code, proc.stdout[:1200]+proc.stderr)
        self.assertLessEqual(len(proc.stdout), 32768)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
        return json.loads(proc.stdout)

    @staticmethod
    def query(path, area, labels, mode, **extra):
        return {'schema_version': 'tabular_compute_v1', 'from': 'f', 'streaming': mode,
                'sources': {'f': dict(file=path.name, sheet='明细', range=area, header_rows=1)},
                'aggregates': {label: dict(op='sum', column=label) for label in labels}, **extra}

    def test_policy_and_chain(self):
        no = base.formula_no_cache
        rows = [('数量', '单价', '原价', '税额', '含税', '入账', '错账', '下游', '核对'),
                (100, 20, no('A2*B2'), no('C2*0.13'), no('C2+D2'), no('ROUND(E2,2)'), 99, no('G2+1'), 120)]
        for path, cmd, read in self.sources(rows, {'G2': 'A2+B2', 'I2': 'A2+B2'}):
            ordinary = self.invoke(path, read+[path.name], 3)
            cells = next(item['cells'] for item in ordinary['items'] if item.get('row') == 2)
            self.assertIsNone(cells['F']['v'])
            self.assertEqual(cells['F']['formula_meta']['trust']['depth'], 4)
            self.assertEqual(cells['G']['v'], '99')
            args = ['--trust', path.name, '--sheet', '明细', '--range', 'A1:I2', '--limit', '2']
            items = []
            while args:
                result = self.invoke(path, cmd+args, 3)
                items.extend(result['items'])
                args = result['next_arguments']
                self.assertLessEqual(len(items), 7)
            self.assertEqual([entry['level'] for entry in items], ['L2', 'L3', 'L3', 'L3', 'L4', 'L5', 'L1'])
            self.assertEqual(items[5]['upstream'], 'G2')
            self.assertEqual(items[4]['value'], '99')
            self.assertEqual(items[4]['calculated_value'], '120')
            for mode in base.STREAMING_MODES:
                query = self.query(path, 'A1:I2', ['入账'], mode, formulas='recover_safe')
                result = self.invoke(path, cmd, 0, query)
                self.assertEqual(result['reconciliation']['control_totals']['入账'], '2260.00')
                self.assertEqual(result['sources']['f']['formula_audit']['recovered_in_range'], 4)
                self.assertEqual(result['sources']['f']['recovered_formula_operands'], 1)
                self.assertFalse(result['safe_for_automatic_handoff'])
                query['aggregates']['下游'] = {'column': '下游', 'op': 'sum'}
                result = self.invoke(path, cmd, 3, query)
                self.assertEqual(result['metric_integrity']['入账']['status'], 'complete')
                self.assertIn('H2', result['metric_integrity']['下游']['affected_cell_examples'])
                self.assertEqual(result['metric_integrity']['下游']['upstream_cell_examples'], {'H2': 'G2'})
                self.assertNotIn('_formula_upstream', result['sources']['f'])
                self.assertEqual(result['sources']['f']['selected_range_status'], 'unverified')
                query = self.query(path, 'A1:I2', ['错账', '入账', '核对'], mode)
                query['sources']['f']['formulas'] = 'verified'
                result = self.invoke(path, cmd, 3, query)
                self.assertEqual(result['metric_integrity']['核对']['status'], 'complete')
                self.assertEqual(result['metric_integrity']['入账']['unavailable_rows'], 1)
                self.assertEqual(result['metric_integrity']['错账']['valid_rows'], 0)
                self.assertFalse(result['safe_for_automatic_handoff'])
                cached = self.invoke(path, cmd, 0, self.query(path, 'A1:I2', ['错账'], mode))
                self.assertEqual(cached['reconciliation']['control_totals']['错账'], '99')
                self.assertFalse(cached['safe_for_automatic_handoff'])

    def test_local_xml_damage(self):
        rows = [('机构', '收入', '备注', '支出'), ('甲', 100, '正常', 50), ('乙', 200, 777, 80), ('丙', 300, '正常', 90)]
        for path, cmd, read in self.sources(rows):
            normal = path.read_bytes()
            for damage in (b'<v>77</v>', b'<v>77</c>', b'<v>7\x017</v></c>', b'<v>77</v></c><c r="C3"><v>88</v></c>'):
                with self.subTest(damage=damage):
                    path.write_bytes(normal)
                    replace_body(path, b'<v>777</v></c>', damage)
                    page = self.invoke(path, read+[path.name], 3)
                    saved = {item['row']: item['cells'] for item in page['items'] if item['kind'] == 'row'}
                    self.assertEqual(saved[3]['D']['v'], '80')
                    self.assertEqual(saved[4]['B']['v'], '300')
                    preview = self.invoke(path, cmd+['--preview', path.name, '--sheet', '明细', '--range', 'C3:D3'], 3)
                    self.assertIsNotNone(preview['cells'][0]['reason'])
                    self.assertEqual(preview['cells'][1]['value'], '80')
                    for mode in base.STREAMING_MODES:
                        query = self.query(path, 'A1:D4', ['收入', '支出'], mode)
                        result = self.invoke(path, cmd, 0, query)
                        self.assertEqual(result['reconciliation']['control_totals'], {'收入': '600', '支出': '220'})
                        self.assertEqual(result['statistics_status'], 'complete')
                        query['aggregates']['备注数'] = dict(column='备注', op='count')
                        result = self.invoke(path, cmd, 3, query)
                        self.assertEqual(result['metric_integrity']['备注数']['affected_cell_examples'], ['C3'])
                        self.assertEqual(result['metric_integrity']['收入']['status'], 'complete')
                        query['where'] = dict(column='备注', op='is_blank')
                        result = self.invoke(path, cmd, 3, query)
                        self.assertEqual(result['business_quality']['filter_unknown_rows'], 1)
                        self.assertFalse(result['safe_for_automatic_handoff'])

    def test_bracketed_position_and_compressed_gaps(self):
        rows = [('收入', '支出', '差额'), (100, 20, base.formula_no_cache('A2-B2')), (50, 10, base.formula_no_cache('A3-B3'))]
        for path, cmd, _ in self.sources(rows):
            original = path.read_bytes()
            replace_body(path, b' r="B2"', b'')
            result = self.invoke(path, cmd+['--trust', path.name, '--sheet', '明细', '--range', 'A1:C3'], 3)
            by_ref = {item['cell']: item for item in result['items']}
            self.assertEqual(by_ref['B2']['confidence'], 'inferred')
            self.assertEqual(by_ref['B2']['value'], '20')
            self.assertEqual(by_ref['C2']['upstream'], 'B2')
            self.assertEqual(by_ref['C3']['calculated_value'], '40')
            path.write_bytes(original)
            result = self.invoke(path, cmd+['--trust', path.name, '--sheet', '明细', '--range', 'A1:C3'], 3)
            self.assertEqual(result['intervals'], [['C', 'L2', 'L2', 2, 3]])
            replace_body(path, b' r="C2"', b'')
            self.invoke(path, cmd+['--trust', path.name, '--sheet', '明细', '--range', 'A1:C3'], 1)

    def test_ten_thousand_rows_with_local_loss(self):
        rows = [('机构', '收入', '备注', '支出')]+[('分行', 100, 777 if row == 500 else 7, 50) for row in range(2, 10002)]
        for path, cmd, _ in self.sources(rows):
            replace_body(path, b'<v>777</v></c>', b'<v>777</v>')
            for mode in base.STREAMING_MODES:
                result = self.invoke(path, cmd, 0, self.query(path, 'A1:D10001', ['收入', '支出'], mode))
                self.assertEqual(result['matched_rows'], 10000)
                self.assertEqual(result['reconciliation']['control_totals'], {'收入': '1000000', '支出': '500000'})
                self.assertEqual(result['statistics_status'], 'complete')
                self.assertEqual(result['sources']['f']['selected_range_status'], 'unverified')
            result = self.invoke(path, cmd+['--preview', path.name, '--sheet', '明细', '--range', 'B500:D500'], 3)
            self.assertEqual([cell['value'] for cell in result['cells']], ['100', None, '50'])

    def test_limits_and_errors(self):
        no = base.formula_no_cache
        rows = [('数量', '单价', '金额'), (1, 1, no('C3+1')), (1, 1, no('C2+1')), (2, 1, no('1/3')),
                (2, 1, no('SUM(A2:XFD1048576)')), (2, 1, no('[外部.xlsx]表1!A2')), (2, 1, no('A2+Z9')),
                (1, 1, no('1/0')), (1, 1, no('1+2*3junk')), (1, 1, no('IF(A2,1,2)'))]
        for path, cmd, _ in self.sources(rows):
            args = ['--trust', path.name, '--sheet', '明细', '--range', 'A1:C10']
            result = self.invoke(path, cmd+args, 3)
            self.assertEqual(result['levels']['L5'], 9)
            self.assertEqual(result['items'][0]['reason'], 'circular_reference')
            self.assertEqual(result['items'][5]['upstream'], 'Z9')
            self.assertTrue(all('calculated_value' not in entry for entry in result['items']))
            cursor = self.invoke(path, cmd+args+['--limit', '1'], 3)['next_arguments']
            replace_body(path, b'1/0', b'1/2')
            self.invoke(path, cmd+cursor, 1)
            replace_body(path, b'<worksheet ', b'<!DOCTYPE worksheet [<!ENTITY x "bad">]><worksheet ')
            self.invoke(path, cmd+args, 1)

    def test_functions(self):
        expressions = ['ROUND(-1.235,2)', 'ROUNDUP(-1.231,2)', 'ROUNDDOWN(-1.239,2)', 'ROUND(154,-1)', 'ABS(-3)',
                       'SUM(A2:B2,A3:A4,2)', 'COUNT(A2:B4)', 'COUNTA(A2:B4)', 'MIN(A2:A3)', 'MAX(A2:A3)',
                       'AVERAGE(A2:A3)', '2+3*4-(5+1)/2', '($A$2+2)*3']
        expected = ['-1.24', '-1.24', '-1.23', '150', '3', '16', '4', '6', '2', '4', '3', '11', '12']
        rows = [('数', '码', '结果')]+[(index*2, ['文本', '001'][index-2] if index in (2, 3) else 2, base.formula_no_cache(formula))
                                    for index, formula in enumerate(expressions, 1)]
        for path, cmd, _ in self.sources(rows):
            result = self.invoke(path, cmd+['--trust', path.name, '--sheet', '明细', '--range', 'A1:C14'], 3)
            self.assertEqual([Decimal(item['calculated_value']) for item in result['items']], list(map(Decimal, expected)))
