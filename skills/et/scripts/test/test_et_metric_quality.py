# SPDX-License-Identifier: MIT
"""Independent examples of scoped ET calculations and missing operands."""
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_compute_et as compute
from et_table_analysis import analyze
from read_et import read_bytes


class MetricQualityTests(unittest.TestCase):
    setUp = compute.TestEtCompute.setUp
    invoke = compute.TestEtCompute.invoke
    write_book = compute.TestEtCompute.write_book
    work: Path

    def run_rows(self, rows, **settings):
        xml = []
        for number, values in enumerate([['机构', '金额', '月份'], *rows], 1):
            xml.append(f'<row r="{number}">')
            for col, value in zip('ABC', values):
                if value is None:
                    continue
                content = f't="str"><v>{value}</v>' if isinstance(value, str) else f'><v>{value}</v>'
                if value == '?':
                    content = '><f>1+1</f>'
                if value == '!':
                    content = 't="e"><v>#DIV/0!</v>'
                xml.append(f'<c r="{col}{number}" {content}</c>')
            xml.append('</row>')
        self.write_book((f'<worksheet xmlns="{compute.T}"><sheetData>{"".join(xml)}</sheetData></worksheet>').encode())
        spec = dict(file='source.et', sheet='Data', range=f'A1:C{len(rows)+1}', header_rows=1)
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'sources': {'f': spec},
                 'aggregates': {'金额合计': dict(op='sum', column='金额')}, **settings}
        return self.invoke(query=query)

    def test_two_pivot_axes_and_independent_total(self):
        for row, ref in [(['?', 200, '二月'], 'A3'), (['乙', 200, '?'], 'C3')]:
            code, result = self.run_rows([['甲', 100, '一月'], row], pivot=dict(rows=['机构'], columns=['月份'], metrics=['金额合计']))
            self.assertEqual(code, 3, result)
            self.assertEqual(result['pivot_integrity']['affected_cell_examples'], [ref])
            self.assertEqual(result['metric_integrity']['金额合计']['status'], 'complete')
            self.assertEqual(result['groups'][0]['values']['金额合计']['raw'], '300')
            self.assertEqual(result['sources']['f']['field_integrity']['required_columns'], ['A', 'B', 'C'])

    def test_filtered_out_and_unknown_are_distinct(self):
        for damage in ('?', '!'):
            rows = [['甲', 100, '一月'], ['乙', damage, '二月']]
            code, result = self.run_rows(rows, where=dict(column='机构', op='eq', value='甲'))
            self.assertEqual(code, 0, result)
            self.assertEqual(result['groups'][0]['values']['金额合计']['raw'], '100')
            self.assertEqual(result['business_quality']['excluded_rows'], 1)
            code, result = self.run_rows(rows, where=dict(column='金额', op='is_blank'))
            self.assertEqual(code, 3, result)
            self.assertEqual(result['matched_rows'], 0)
            self.assertEqual(result['business_quality']['filter_unknown_rows'], 1)

    def test_partial_metric_and_conditional_values(self):
        metrics = {'金额': dict(op='sum', column='金额'), '机构数': dict(op='count_distinct', column='机构'),
                   '甲': dict(op='sum', column='金额', where=dict(column='机构', op='eq', value='甲')),
                   '空白': dict(op='count', where=dict(column='金额', op='is_blank'))}
        code, result = self.run_rows([['甲', 100, '一月'], ['乙', '?', '二月']], aggregates=metrics,
                                     derived={'翻倍': dict(op='multiply', left={'metric': '金额'}, right=2)})
        self.assertEqual(code, 3, result)
        reports = result['metric_integrity']
        self.assertEqual({name for name, info in reports.items() if info['status'] == 'complete'}, {'机构数', '甲'})
        self.assertEqual(reports['翻倍']['affected_cell_examples'], ['B3'])
        self.assertEqual(result['groups'][0]['values']['空白']['raw'], 0)
        self.assertEqual(reports['金额']['unavailable_rows'], 1)
        raw = read_bytes((self.work / 'source.et').read_bytes())
        analysis = analyze(raw, dict(sheet='Data', range='A1:C3', header_rows='1', formula_policy='cached',
                                     aggregates=[{'as': '金额', 'op': 'sum', 'column': 'B'}, {'as': '机构数', 'op': 'count_distinct', 'column': 'A'}]))
        self.assertEqual(analysis['metric_integrity']['金额']['status'], 'unverified')
        self.assertEqual(analysis['metric_integrity']['机构数']['status'], 'complete')

    def test_missing_product_operand_does_not_remove_other_metrics(self):
        code, result = self.run_rows([['甲', 5, 2], ['乙', 10, '?']], row_products={'加权': ['金额', '月份']},
                                     aggregates={'总数': dict(op='count'), '加权合计': dict(op='sum', column='加权')})
        self.assertEqual(code, 3, result)
        self.assertEqual(result['metric_integrity']['加权合计']['affected_cell_examples'], ['C3'])
        self.assertEqual(result['groups'][0]['values']['加权合计']['raw'], '10')
        self.assertEqual(result['metric_integrity']['总数']['status'], 'complete')

    def test_row_bases_blank_zero_and_required_quality(self):
        code, result = self.run_rows([['甲', 0, '?'], ['乙', None, '二月'], [], [None, '?', None]],
                                     quality={'business_key': ['机构'], 'required_fields': ['金额']}, aggregates={'行数': {'op': 'count'}})
        self.assertEqual(code, 0, result)
        quality = result['business_quality']
        self.assertEqual([quality[k] for k in ('physical_rows', 'nonempty_rows', 'blank_rows', 'unknown_rows')], [4, 2, 1, 1])
        self.assertEqual([quality[k] for k in ('key_valid_rows', 'required_valid_rows', 'required_blank_rows', 'required_unknown_rows')], [2, 1, 2, 1])
        self.assertTrue(quality['review_required'])
        self.assertEqual(result['groups'][0]['values']['行数']['raw'], 4)
