"""Independent business expectations across both installed-style public compute commands."""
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
from test_compute_trust import replace_body


def add_styles(path):
    """Set one accounting unit and one conflicting percent format in the same column."""
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    parts['xl/styles.xml'] = (f'<styleSheet xmlns="{base.MAIN}"><numFmts count="1"><numFmt numFmtId="164" formatCode="0.00&quot;万元&quot;"/>'
                              '</numFmts><cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="9"/></cellXfs></styleSheet>').encode()
    rel = 'xl/_rels/workbook.xml.rels'
    parts[rel] = parts[rel].replace(b'</Relationships>', f'<Relationship Id="style" Type="{base.REL}/styles" Target="styles.xml"/></Relationships>'.encode())
    key = 'xl/worksheets/sheet1.xml'
    parts[key] = parts[key].replace(b'r="A2"', b'r="A2" s="1"').replace(b'r="A3"', b'r="A3" s="2"')
    with ZipFile(path, 'w') as archive:
        for name, content in parts.items():
            archive.writestr(name, content)


class BusinessTests(unittest.TestCase):
    """Exercise both calculation engines with independently generated workbooks."""

    path = None
    cmd = None

    def examples(self, rows):
        for name, entry, suffix in base.PROVIDERS:
            with tempfile.TemporaryDirectory() as task:
                self.path = Path(task)/('报表.'+suffix)
                workbook(self.path, {'明细': (rows, {}, [])})
                self.cmd = [sys.executable, '-I', '-B', str(base.ROOT/'skills'/name/'scripts'/entry), 'compute']
                yield name

    def run_cli(self, expected, args=(), payload=None):
        digest = hashlib.sha256(self.path.read_bytes()).digest()
        result = subprocess.run([*self.cmd, *args], cwd=self.path.parent, input=json.dumps(payload).encode() if payload else None,
                                capture_output=True, timeout=45, check=False)
        self.assertEqual(result.returncode, expected, result.stdout.decode()[:1200]+result.stderr.decode()[:600])
        self.assertLess(len(result.stdout), 32768)
        self.assertEqual(digest, hashlib.sha256(self.path.read_bytes()).digest())
        return json.loads(result.stdout)

    def inspect(self, area, headers='1', code=0, extra=()):
        return self.run_cli(code, ['--business', self.path.name, '--sheet', '明细', '--range', area, '--header-rows', headers, *extra])

    def query(self, area, kinds, metrics, code=0, headers=1, **options):
        source = dict(file=self.path.name, sheet='明细', range=area, header_rows=headers, types=kinds)
        for mode in base.STREAMING_MODES:
            payload = {'schema_version': 'tabular_compute_v1', 'sources': {'f': source}, 'from': 'f', 'streaming': mode, 'aggregates': metrics, **options}
            result = self.run_cli(code, payload=payload)
            self.assertFalse(result.get('safe_for_automatic_handoff'))
            yield result

    def test_merged_headers_conversion_pagination(self):
        rows = [('单位：万元', None), ('资产', None), ('本期', '上期'), ('金额（万元）', '金额（万元）'), ('125.50', 100)]
        for _ in self.examples(rows):
            replace_body(self.path, b'</worksheet>', b'<mergeCells><mergeCell ref="A2:B2"/></mergeCells></worksheet>')
            page = self.inspect('A1:B5', '2:4', extra=['--limit', '1'])
            args = page['next_arguments']
            second = self.run_cli(0, args)
            item = second['items'][0]
            self.assertEqual(item['business_path'], ['资产', '上期', '金额'])
            self.assertEqual(item['source_headers'], ['A2', 'B3', 'B4'])
            self.assertEqual(item['unit'], '万元')
            self.assertEqual(item['period'], '上期')
            self.assertIsNone(second['next_arguments'])
            name = '资产 / 本期 / 金额（万元）'
            for result in self.query('A1:B5', {name: dict(type='amount', target_unit='元')}, {'合计': dict(op='sum', column=name)}, headers='2:4'):
                self.assertEqual(Decimal(result['reconciliation']['control_totals']['合计']), 1255000)
            replace_body(self.path, b'125.50', b'125.51')
            self.assertIn('SHA-256', self.run_cli(1, args)['error'])

    def test_mixed_amount_gaps_and_independent_metric(self):
        values = (1000, '1,200.00', '￥500.00', '(300.00)', '—', '暂无', '未核定', None, 0, '12万元', '1,2')
        rows = [('金额', '数量')]+[(value, 1) for value in values]
        for _ in self.examples(rows):
            kinds = {'金额': dict(type='amount', target_unit='元', default_unit='元')}
            for result in self.query('A1:B12', kinds, {name: dict(op='sum', column=name) for name in ('金额', '数量')}, 3):
                totals = result['reconciliation']['control_totals']
                self.assertEqual(Decimal(totals['金额']), 122400)
                self.assertEqual(Decimal(totals['数量']), 11)
                self.assertEqual(result['metric_integrity']['数量']['status'], 'complete')
                report = result['sources']['f']['business']['columns'][0]
                self.assertEqual([report['counts'][kind] for kind in ('missing_marker', 'pending', 'blank', 'zero', 'invalid_amount')], [2, 1, 1, 1, 1])

    def test_format_and_row_unit_conflicts(self):
        for _ in self.examples([('金额', '单位'), ('ignored', '万元'), (2, '万元'), ('3亿元', '万元')]):
            replace_body(self.path, b'<c r="A2" t="inlineStr"><is><t>ignored</t></is></c>', b'<c r="A2"><v>125.5</v></c>')
            add_styles(self.path)
            for result in self.query('A1:B4', {'金额': dict(type='amount', target_unit='元')}, {'收入': dict(op='sum', column='金额')}, 3):
                self.assertEqual(Decimal(result['reconciliation']['control_totals']['收入']), 1255000)
                self.assertEqual(result['metric_integrity']['收入']['affected_cell_examples'], ['A3', 'A4'])
                units = result['sources']['f']['business']['columns'][0]['unit_sources']
                self.assertIn(dict(cell='A2', unit='万元', source='format'), units)

    def test_identifier_protection_and_collisions(self):
        for _ in self.examples([('客户编号', '收入'), ('００１', 5), ('001 ', 6), (1234567890123456, 7), ('1E+20', 8)]):
            item = self.inspect('A1:B5', code=3)['items'][0]
            for field in ('identifier_precision_risk', 'invisible_edges', 'fullwidth', 'scientific_identifier'):
                self.assertEqual(item['counts'][field], 1)
            self.assertNotIn('1234567890123456', json.dumps(item))
            kinds = {'客户编号': dict(type='identifier', trim=True, halfwidth=True)}
            for result in self.query('A1:B5', kinds, {'笔数': dict(op='count')}, 1, group_by=['客户编号']):
                self.assertIn('A2 and A3', result['error'])
            kinds = {'客户编号': dict(type='identifier')}
            for result in self.query('A1:B3', kinds, {'笔数': dict(op='count')}, group_by=['客户编号']):
                self.assertEqual(result['group_count'], 2)

    def test_period_dates_and_cumulative_guard(self):
        rows = [('报告期', '收入（元）'), ('2025年上半年', 100), ('2025年下半年', 250), ('本年累计', 350)]
        for _ in self.examples(rows):
            item = self.inspect('A1:B4', extra=['--base-date', '2025-12-31'])['items'][0]
            self.assertEqual([value['end'] for value in item['examples']], ['2025-06-30', '2025-12-31', '2025-12-31'])
            kinds = {'报告期': dict(type='period', boundary='end'), '收入（元）': dict(type='amount', target_unit='元')}
            metrics = {'收入': dict(op='sum', column='收入（元）')}
            for result in self.query('A1:B4', kinds, metrics, 1):
                self.assertIn('Non-additive', result['error'])
            condition = {'op': 'le', 'column': '报告期', 'value': '2025-06-30'}
            for result in self.query('A1:B3', kinds, metrics, where=condition):
                self.assertEqual(Decimal(result['reconciliation']['control_totals']['收入']), 100)

    def test_exclude_totals_without_losing_coverage(self):
        for _ in self.examples([('项目', '支出'), ('一', 10), ('小计', 10), ('二', 20), ('总计', 30)]):
            kinds = {'支出': dict(type='amount', default_unit='元', target_unit='元')}
            for result in self.query('A1:B5', kinds, {'净额': dict(op='sum', column='支出')}, detail_policy=dict(column='项目', mode='exclude')):
                self.assertEqual(result['matched_rows'], 2)
                self.assertEqual(Decimal(result['reconciliation']['control_totals']['净额']), 30)

    def test_foreign_currency_notes_and_header_conflicts(self):
        for _ in self.examples([('单位：亿美元',), ('营业收入（万元）',), (100,)]):
            item = self.inspect('A1:A3', '2', 3)['items'][0]
            self.assertEqual(item['counts']['unit_conflict'], 1)
            self.assertEqual({unit['cell'] for unit in item['unit_sources']}, {'A1', 'A2'})
            key = '营业收入（万元）'
            for result in self.query('A1:A3', {key: dict(type='amount', default_unit='元', target_unit='元')}, {'收入': dict(op='sum', column=key)}, 3, headers=2):
                self.assertEqual(result['metric_integrity']['收入']['affected_cell_examples'], ['A3'])
                self.assertIsNone(result['reconciliation']['control_totals']['收入'])

    def test_raw_formula_operands_before_scaling_and_untrusted_headers(self):
        rows = [('客户编号', '金额（万元）', '含税（万元）'), ('00001', '3万元', 9), ('00002', 2, base.formula_no_cache('B3*1.13'))]
        for _ in self.examples(rows):
            kinds = {'含税（万元）': dict(type='amount', target_unit='元'), '金额（万元）': dict(type='amount', target_unit='元')}
            for result in self.query('A1:C3', kinds, {'含税': dict(op='sum', column='含税（万元）')}, formulas='recover_safe'):
                self.assertEqual(Decimal(result['reconciliation']['control_totals']['含税']), 112600)
                self.assertEqual(result['sources']['f']['formula_audit']['recovered_in_range'], 1)
            kinds = {'客户编号': dict(type='amount', target_unit='元', default_unit='元')}
            for result in self.query('A1:C3', kinds, {'错误': dict(op='sum', column='客户编号')}, 1):
                self.assertIn('Identifier-like', result['error'])
