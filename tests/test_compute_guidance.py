"""Cross-provider selection, automatic routing and review checks using independent expected totals."""
import unittest
from zipfile import ZipFile

import test_compute_business_units as units


class GuidanceTests(unittest.TestCase):
    """Use the same isolated CLI and immutable-source assertions as the unit tests."""

    examples = units.BusinessTests.examples
    run_cli = units.BusinessTests.run_cli
    inspect = units.BusinessTests.inspect
    path = None
    cmd = None

    def test_sections(self):
        """A clipped footer or left banner must not cause an implicit resubmission."""
        rows = [('综合', '预算科目', '金额（万元）'), (None, '基本', 10), (None, '项目', 12),
                (None, '其他科目', '金额（万元）'), (None, '其他', 14), ('备注', '附注', None), (None, None, None)]
        for _ in self.examples(rows):
            with ZipFile(self.path) as book:
                parts = {name: book.read(name) for name in book.namelist()}
            sheet = 'xl/worksheets/sheet1.xml'
            parts[sheet] = parts[sheet].replace(b'</worksheet>', b'<mergeCells><mergeCell ref="A1:A5"/><mergeCell ref="B6:C7"/></mergeCells></worksheet>')
            with ZipFile(self.path, 'w') as book:
                for name, data in parts.items():
                    book.writestr(name, data)
            for area, reason in [('B1:C6', 'clipped_merge'), ('A1:C6', 'merge_crosses_header')]:
                info = self.inspect(area, code=1)['diagnostics']
                self.assertEqual(info['reason_code'], reason)
                self.assertEqual(info['suggested_range'], 'B1:C3')
                self.assertTrue(info['confirmation_required'])
                self.assertFalse(info['safe_for_automatic_handoff'])
                self.assertEqual(self.inspect('B1:C3', extra=['--expected-sha256', info['sha256']])['items'][1]['unit'], '万元')
            report = self.run_cli(0, ['--probe', self.path.name, '--intent', 'statistics'])
            self.assertEqual(report['detail_blocks'][0]['range'], 'B1:C3')
            self.assertEqual(report['recommendation']['entry'], 'business')

    def test_routing_and_subtotals(self):
        """Subtotals cannot safely terminate a detail block."""
        rows = [('科目', '金额'), ('工程', 100), ('东区小计', 100), ('项目', 140), ('其他', '金额')]
        for _ in self.examples(rows):
            for intent, area, entry in [('content', 'C2', 'ordinary_range'), ('cells', 'A1:P16', 'preview'), ('cells', 'A1:P17', 'ordinary_range'),
                                        ('statistics', 'A1:D90000', 'compute'), ('trust', 'A1:D90000', 'split_range'), ('trust', 'B2', 'trust')]:
                result = self.run_cli(0, ['--probe', self.path.name, '--intent', intent, '--range', area])
                self.assertEqual(result['detail_blocks'], [])
                self.assertEqual(result['recommendation']['entry'], entry)
                self.assertFalse(result['safe_for_automatic_handoff'])

    def payload(self):
        """Two saved values and an independently stated row count and total."""
        return {'schema_version': 'tabular_compute_v1', 'from': 'f', 'sources': {'f': dict(file=self.path.name, sheet='明细', range='A1:B3', header_rows=1)},
                'quality': {'business_key': ['项目编号']}, 'aggregates': {'支出': dict(op='sum', column='金额'), '项目数': dict(op='count_distinct', column='项目编号')},
                'verification': dict(matched_rows=2, control_totals={'支出': '30.50'})}

    def test_measure_units(self):
        """Filter by the actual unit and keep nonadjacent rows including a zero."""
        rows = [('品名', '计量单位', '数量', '金额（万元）'), ('床笠', '个', 3, 6), ('护理床', '床', 5, 50), ('柜', '个', 0, 1)]
        for _ in self.examples(rows):
            units.workbook(self.path, {'上期': ([rows[0], ('床笠', '个', 900, 800)], {}, []), '明细': (rows, {}, [])})
            for mode in (False, True):
                query = dict(self.payload(), streaming=mode)
                del query['verification'], query['quality']
                query['sources']['f']['range'] = 'A1:D4'
                query['aggregates'] = {'件数': dict(op='sum', column='数量'), '费用': dict(op='sum', column='金额（万元）')}
                full = self.run_cli(0, payload=query)
                self.assertFalse(full['safe_for_automatic_handoff'])
                self.assertIn('check_measure_units', full['review_reasons'])
                grouped = self.run_cli(0, payload=dict(query, group_by=['计量单位']))
                self.assertNotIn('check_measure_units', grouped['review_reasons'])
                mixed = self.run_cli(3, ['--review'], query)
                self.assertIn('check_measure_units', mixed['review_reasons'])
                query['where'] = dict(column='计量单位', op='eq', value='个')
                report = self.run_cli(0, ['--review'], query)
                detail = report['detail_check']
                self.assertEqual((detail['sheet'], detail['matched_row_examples']), ('明细', [2, 4]))
                self.assertEqual(detail['measure_units']['计量单位']['values'], [dict(unit='个', count=2, examples=[2, 4])])
                self.assertEqual(report['metrics']['费用']['unit_evidence']['unit'], '万元')
                self.assertEqual(report['metrics']['件数']['control_total'], '3')
                self.assertEqual(report['metrics']['费用']['control_total'], '7')

    def test_distinct_measures(self):
        """Mixed physical units cannot redefine an explicit currency heading."""
        rows = [('计量单位', '金额（万元）'), ('个', 2), ('床', 3)]
        for _ in self.examples(rows):
            query = self.payload()
            del query['verification'], query['quality']
            query['sources']['f']['types'] = {'金额（万元）': dict(type='amount', target_unit='元')}
            query['aggregates'] = {'支出': dict(op='sum', column='金额（万元）')}
            report = self.run_cli(3, ['--review'], query)
            self.assertEqual(report['metrics']['支出']['control_total'], '50000')
            self.assertNotIn('check_measure_units', report['review_reasons'])

    def test_unit_source(self):
        """An output scale is never evidence for an original unstated scale."""
        for _ in self.examples([('项目编号', '金额'), ('001', 10), ('002', 20.5)]):
            query = self.payload()
            report = self.run_cli(0, ['--review'], query)
            self.assertIsNone(report['metrics']['支出']['unit_evidence']['unit'])
            self.assertNotIn('unit_evidence', report['metrics']['项目数'])
            query['sources']['f']['types'] = {'金额': dict(type='amount', default_unit='万元', target_unit='元')}
            query.pop('verification')
            converted = self.run_cli(3, ['--review'], query)
            self.assertEqual(converted['metrics']['支出']['unit_evidence'], dict(unit='元', basis='conversion_target'))

    def test_controls(self):
        """Require explicit evidence of identity and report mismatches separately."""
        for _ in self.examples([('项目编号', '金额'), ('001', 10), ('01', 20.5)]):
            for mode in (False, True):
                query = dict(self.payload(), streaming=mode)
                result = self.run_cli(0, ['--review'], query)
                self.assertEqual(result['metrics']['支出']['comparison'], 'matched')
                self.assertEqual(result['key_check'], 'unique_in_selection')
                self.assertFalse(result['safe_for_automatic_handoff'])
                self.assertNotIn('groups', result)
                query['verification'] = dict(matched_rows=1, control_totals={'支出': 31})
                result = self.run_cli(3, ['--review'], query)
                self.assertIn('matched_rows_mismatch', result['review_reasons'])
                self.assertEqual(result['metrics']['支出']['comparison'], 'mismatch')
                self.assertEqual(result['statistics_status'], 'complete')
                query['group_by'] = ['项目编号']
                result = self.run_cli(3, ['--review'], query)
                self.assertEqual(result['key_check'], 'uniqueness_unverified')
                self.assertEqual(result['groups_checked'], 2)
            self.run_cli(1, ['--review', '--output-temp', '结果.json'], query)
            self.assertFalse((self.path.parent/'结果.json').exists())
            self.run_cli(1, ['--review'], dict(query, verification=dict(control_totals={'未知': 0})))

    def test_trailing_note(self):
        """Refuse a clipped vertical note and never remove a business column by inference."""
        for label in ('备注', '单价'):
            for _ in self.examples([('项目编号', '金额', label), ('A', 20, '另见合同'), ('合计', 20, None)]):
                with ZipFile(self.path) as book:
                    parts = {name: book.read(name) for name in book.namelist()}
                sheet = 'xl/worksheets/sheet1.xml'
                parts[sheet] = parts[sheet].replace(b'</worksheet>', b'<mergeCells><mergeCell ref="C2:C3"/></mergeCells></worksheet>')
                with ZipFile(self.path, 'w') as book:
                    for name, data in parts.items():
                        book.writestr(name, data)
                query = self.payload()
                del query['verification']
                query['streaming'] = True
                query['sources']['f']['range'] = 'A1:C2'
                info = self.run_cli(1, payload=query)['diagnostics']
                self.assertEqual(info['conflicting_merges'], ['C2:C3'])
                self.assertFalse(info['safe_for_automatic_handoff'])
                if label == '备注':
                    self.assertEqual(info['suggested_range'], 'A1:B2')
                    self.assertEqual(info['candidates'][0]['excluded_note_column'], 'C')
                else:
                    self.assertNotIn('suggested_range', info)

    def test_group_total(self):
        """A balanced total can include an unfiltered business summary row."""
        for _ in self.examples([('项目编号', '金额'), ('A', 20), ('总计', 20)]):
            query = self.payload()
            del query['verification'], query['quality']
            query['group_by'] = ['项目编号']
            result = self.run_cli(3, ['--review'], query)
            self.assertEqual(result['group_label_check']['possible_summary_fields'], ['项目编号'])
            self.assertIn('possible_summary_group', result['review_reasons'])
            self.assertEqual(result['reconciliation_status'], 'balanced')

    def test_all_rows_before_top(self):
        """Neither Top N nor omission from group_by conceals a selected summary row."""
        for _ in self.examples([('项目编号', '金额', '类型'), ('甲', 100, '明细'), ('总计', 10, '小计：')]):
            for mode in (True, False):
                query = dict(self.payload(), streaming=mode, group_by=['项目编号'], top_n=dict(metric='支出', n=1))
                del query['verification'], query['quality']
                query['sources']['f']['range'] = 'A1:C3'
                result = self.run_cli(3, ['--review'], query)
                self.assertEqual(result['group_label_check']['inspected_groups'], 2)
                self.assertEqual(result['group_label_check']['possible_summary_fields'], ['项目编号'])
                self.assertEqual(result['summary_row_check']['possible_summary_rows'], 1)
                self.assertEqual(result['summary_row_check']['examples'][0]['row'], 3)
                del query['top_n'], query['group_by']
                self.assertIn('possible_summary_row', self.run_cli(3, ['--review'], query)['review_reasons'])
                query['where'] = dict(column='项目编号', op='ne', value='总计')
                filtered = self.run_cli(3, ['--review'], query)
                self.assertIn('possible_summary_or_header', filtered['review_reasons'])
                self.assertNotIn('possible_summary_row', filtered['review_reasons'])
                self.assertEqual(filtered['summary_row_check']['possible_summary_rows'], 0)

    def test_equations(self):
        """Check independently chosen relationships using raw decimal controls."""
        for _ in self.examples([('项目编号', '金额', '甲', '乙'), ('A', 0.3, 0.1, 0.2), ('B', 30, 10, 20)]):
            query = self.payload()
            query['sources']['f']['range'] = 'A1:D3'
            query['aggregates'].update({name: dict(op='sum', column=name) for name in ('甲', '乙')})
            equation = dict(total='支出', parts=['甲', '乙'])
            query['verification'] = dict(equations=[equation])
            self.assertEqual(self.run_cli(0, ['--review'], query)['equations'][0]['comparison'], 'matched')
            equation.update(total='甲', parts=['支出', '乙'])
            self.assertEqual(self.run_cli(3, ['--review'], query)['equations'][0]['comparison'], 'mismatch')
            equation['parts'] = ['乙', '乙']
            self.run_cli(1, ['--review'], query)

    def test_adjacent_notes(self):
        """Keep both vertical annotations out of the suggestion and preserve the rejection."""
        for _ in self.examples([('编号', '金额', '附注', '备注'), ('甲', 10, '说明甲', '说明乙'), ('总计', 10, None, None)]):
            with ZipFile(self.path) as book:
                parts = {name: book.read(name) for name in book.namelist()}
            sheet = 'xl/worksheets/sheet1.xml'
            parts[sheet] = parts[sheet].replace(b'</worksheet>', b'<mergeCells><mergeCell ref="C2:C3"/><mergeCell ref="D2:D3"/></mergeCells></worksheet>')
            with ZipFile(self.path, 'w') as book:
                for name, data in parts.items():
                    book.writestr(name, data)
            info = self.inspect('A1:D2', code=1)['diagnostics']
            self.assertEqual(info['suggested_range'], 'A1:B2')
            self.assertEqual(info['candidates'][0]['excluded_note_columns'], ['C', 'D'])
            self.assertEqual(info['conflict_count'], 2)
            report = self.run_cli(0, ['--probe', self.path.name, '--intent', 'statistics'])
            self.assertEqual(report['candidates'][0]['excluded_merged_note_columns'], ['C', 'D'])

    def test_summary_budget(self):
        """Retain all hits in the count even if only eight examples can be shown."""
        for _ in self.examples([('项目编号', '金额')]+[(f'分公司{i}合计（元）', i) for i in range(12)]):
            query = self.payload()
            del query['verification'], query['quality']
            query['sources']['f']['range'] = 'A1:B13'
            result = self.run_cli(3, ['--review'], query)
            report = result['summary_row_check']
            self.assertEqual(report['possible_summary_rows'], 12)
            self.assertEqual(len(report['examples']), 8)
            self.assertTrue(report['truncated'])
            self.assertEqual(result['metrics']['支出']['control_total'], '66')

    def test_partial_equation(self):
        """Known totals may balance despite missing operands."""
        for _ in self.examples([('金额', '甲', '乙'), (30, 10, 20), ('未核定', 0, 0)]):
            query = self.payload()
            del query['quality']
            query['sources']['f'].update(range='A1:C3', types={'金额': dict(type='amount', default_unit='元', target_unit='元')})
            query['aggregates'] = {name: dict(op='sum', column=name) for name in ('金额', '甲', '乙')}
            query['verification'] = dict(equations=[dict(total='金额', parts=['甲', '乙'])])
            result = self.run_cli(3, ['--review'], query)
            self.assertEqual(result['equations'][0]['comparison'], 'unverified')
            self.assertIn('equations_not_confirmed', result['review_reasons'])

    def test_type_location(self):
        """Reject ambiguous root-level types with the correct source path before computing."""
        for _ in self.examples([("项目编号", "金额"), ("A", 20), ("B", 10)]):
            query = self.payload()
            del query["verification"]
            query["types"] = {"金额": "decimal"}
            for mode in (True, False):
                query["streaming"] = mode
                result = self.run_cli(1, payload=query)
                self.assertIn("sources.f.types", result["error"])
                self.assertNotIn("groups", result)


    def test_filter_gaps_and_limit(self):
        """Do not classify an unknown operand as a confirmed non-match."""
        for _ in self.examples([('项目编号', '金额'), ('001', '未核定'), ('002', 10)]):
            for mode in (False, True):
                query = self.payload()
                del query['verification']
                query['streaming'] = mode
                query['sources']['f']['types'] = {'金额': dict(type='decimal')}
                query['type_errors'] = 'isolate'
                query['where'] = dict(column='金额', op='gt', value=100)
                result = self.run_cli(3, payload=query)
                self.assertEqual(result['filter_check']['status'], 'unknown')
                self.assertEqual(result['filter_check']['conditions'][0]['unknown'], 1)
                self.assertFalse(result['safe_for_automatic_handoff'])
                query['where'] = {'or': [dict(column='项目编号', op='eq', value=f'{i:03}') for i in range(9)]}
                result = self.run_cli(3, payload=query)
                self.assertEqual(len(result['filter_check']['conditions']), 8)
                self.assertTrue(result['filter_check']['truncated'])
                self.assertEqual(result['matched_rows'], 2)

    def test_signature_rows(self):
        """A footer warning must preserve zero and never discard an otherwise complete record."""
        rows = [('项目编号', '金额'), ('审核人：分行', 0), ('综合报价（元）', None), ('经办人签字', None), ('投标人盖章', None)]
        for _ in self.examples(rows):
            for mode in (False, True):
                query = self.payload()
                del query['verification']
                query.update(streaming=mode, quality={'required_fields': ['项目编号', '金额']})
                query['sources']['f']['range'] = 'A1:B5'
                result = self.run_cli(3, ['--review'], query)
                self.assertEqual(result['matched_rows'], 4)
                self.assertEqual(result['detail_check']['counts']['candidate'], 1)
                self.assertEqual(result['detail_check']['counts']['possible_note'], 3)

    def test_filter_evidence(self):
        """A valid empty query is not evidence of a zero amount."""
        for _ in self.examples([('资金类别', '金额'), ('专项债', 0), ('一般债', 8)]):
            for streaming in (False, True):
                query = self.payload()
                del query['verification']
                query.update(streaming=streaming, quality={'required_fields': ['金额']}, aggregates={'金额': dict(op='sum', column='金额')})
                clause = dict(column='资金类别', op='eq', value='专项债支出')
                query['where'] = clause
                result = self.run_cli(0, payload=query)
                self.assertFalse(result['safe_for_automatic_handoff'])
                self.assertEqual(result['matched_rows'], 0)
                self.assertEqual(result['filter_check']['conditions'][0]['similar'], ['专项债'])
                review = self.run_cli(3, ['--review'], dict(query, verification={'detail_rows': 0}))
                self.assertEqual(review['detail_check']['comparison'], 'unverified')
                self.assertEqual(review['filter_check'], result['filter_check'])
                clause['value'] = '专项债'
                result = self.run_cli(0, payload=query)
                self.assertTrue(result['safe_for_automatic_handoff'])
                self.assertEqual(result['matched_rows'], 1)
                self.assertEqual(str(result['groups'][0]['values']['金额']['raw']), '0')
                query['where'] = {'and': [clause, dict(column='金额', op='eq', value=8)]}
                result = self.run_cli(0, payload=query)
                self.assertEqual(result['filter_check']['status'], 'no_joint_match')
                query['where'] = {'or': [clause, dict(clause, value='其他债')]}
                result = self.run_cli(0, payload=query)
                self.assertIn('unmatched_filter_branch', result['review_reasons'])
                del query['where']
                query['aggregates']['金额']['where'] = dict(clause, value='其他债')
                result = self.run_cli(0, payload=query)
                self.assertIn('empty_metric_selection', result['review_reasons'])

    def test_business_detail(self):
        """Keep the total, protect the row count and identify notes even without grouping."""
        rows = [('项目编号', '金额'), ('001', 0), ('002', 30), ('注：按实结算', None), ('003', None), ('总  计', 30), ('项目编号', '金额')]
        for _ in self.examples(rows):
            for stream in (True, False):
                query = self.payload()
                query.update(streaming=stream, quality={'required_fields': ['项目编号', '金额']})
                query['sources']['f']['range'] = 'A1:B5'
                query['aggregates']['记录数'] = dict(op='count')
                del query['verification']
                output = self.run_cli(0, payload=query)
                self.assertEqual(output['matched_rows'], 4)
                self.assertFalse(output['safe_for_automatic_handoff'])
                self.assertIn('row_count_differs_from_metric', output['review_reasons'])
                query['verification'] = dict(detail_rows=2)
                result = self.run_cli(3, ['--review'], query)
                detail = result['detail_check']
                self.assertEqual(detail['counts']['possible_note'], 1)
                self.assertEqual(detail['counts']['missing_fields'], 1)
                self.assertEqual(detail['valid_business_rows'], 2)
                self.assertEqual(detail['comparison'], 'unverified')
                self.assertEqual(detail['examples'][0]['row'], 4)
                self.assertEqual(result['metrics']['支出']['control_total'], '30')
                query['where'] = dict(column='金额', op='not_blank')
                detail = self.run_cli(0, ['--review'], query)['detail_check']
                self.assertEqual(detail['valid_business_rows'], 2)
                self.assertEqual(detail['comparison'], 'matched')
                query['verification']['detail_rows'] = 1
                self.assertEqual(self.run_cli(3, ['--review'], query)['detail_check']['comparison'], 'mismatch')
                del query['quality']
                self.run_cli(1, ['--review'], query)

    def test_repeated_label(self):
        """Separate repeated headings and spaced subtotal labels without deleting rows."""
        for _ in self.examples([('项目编号', '机构'), ('001', '合计公司'), ('项目编号', '机构'), ('小  计', '华南')]):
            query = self.payload()
            del query['verification']
            query['aggregates'] = {'总笔数': dict(op='count')}
            query['sources']['f']['range'] = 'A1:B4'
            audit = self.run_cli(3, ['--review'], query)
            detail = audit['detail_check']
            self.assertEqual(detail['counts']['possible_summary'], 1)
            self.assertEqual(detail['counts']['candidate'], 1)
            self.assertEqual(detail['counts']['repeated_header'], 1)
            self.assertIsNone(detail['valid_business_rows'])
            self.assertEqual(audit['matched_rows'], 3)

    def test_unknown_detail(self):
        """Do not certify a coincidentally matching partial amount or row count."""
        for _ in self.examples([('项目编号', '金额'), ('001', 30.5), ('002', '未核定')]):
            query = self.payload()
            query['quality'] = dict(required_fields=['项目编号', '金额'])
            query['verification']['detail_rows'] = 1
            query['sources']['f']['types'] = {'金额': dict(type='amount', default_unit='元', target_unit='元')}
            detail = self.run_cli(3, ['--review'], query)['detail_check']
            self.assertEqual(detail['counts']['unknown'], 1)
            self.assertIsNone(detail['valid_business_rows'])
            self.assertEqual(detail['comparison'], 'unverified')

    def test_duplicate(self):
        """A complete key can still occur twice."""
        for _ in self.examples([('项目编号', '金额'), ('001', 10), ('001', 20.5)]):
            result = self.run_cli(3, ['--review'], self.payload())
            self.assertEqual(result['key_check'], 'duplicate_in_selection')
            self.assertEqual(result['metrics']['支出']['comparison'], 'matched')

    def test_unverified(self):
        """A partial sum equal to the expected number must not pass."""
        for _ in self.examples([('项目编号', '金额'), ('001', 30.5), ('002', '未核定')]):
            query = self.payload()
            query['sources']['f']['types'] = {'金额': dict(type='amount', default_unit='元', target_unit='元')}
            result = self.run_cli(3, ['--review'], query)
            self.assertEqual(result['metrics']['支出']['comparison'], 'unverified')
            self.assertIn('B3', result['metrics']['支出']['affected_cells'])
            self.assertEqual(result['metrics']['项目数']['status'], 'complete')
