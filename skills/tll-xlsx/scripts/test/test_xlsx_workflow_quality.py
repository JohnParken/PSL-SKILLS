# SPDX-License-Identifier: MIT
"""Quality/lookup workflow regressions for tll-xlsx."""
import copy
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for p in (SCRIPTS, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import test_xlsx_workflow as fixtures
from xlsx_workflow import Workflow, encode


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.WorkflowTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.api = self.case.api
        self.plan = self.case.plan

    def source(self, path, bounds, keys, repeated='reject'):
        return {
            'path': path,
            'sha256': self.case.digest(path),
            'sheet': 'Data',
            'range': bounds,
            'header_rows': '1',
            'keys': keys,
            'unit': '元',
            'period': '2026-10',
            'repeated_keys': repeated,
        }

    def lookup_plan(self):
        self.case.replace_source([['账户', '金额', '客户'], ['a', 120, 'x'], ['b', 80, 'x'], ['c', 50, 'y']])
        self.plan['sources']['current'].update(range='A1:C4', keys=['A'], repeated_keys='reject')
        Path('dimension.xlsx').unlink(missing_ok=True)
        self.case.book('dimension.xlsx', [['客户', '机构'], ['x', '甲'], ['y', '乙'], ['unused', '丙']])
        self.plan['sources']['dimension'] = self.source('dimension.xlsx', 'A1:B4', ['A'])
        self.plan['lookups'] = [{
            'id': 'enriched',
            'left': 'current',
            'right': 'dimension',
            'left_keys': ['C'],
            'right_keys': ['A'],
            'relationship': 'many_to_one',
            'columns': [{'column': 'B', 'as': '机构'}],
            'keys': ['lookup:机构'],
            'repeated_keys': 'aggregate',
            'max_rows': 10,
            'basis': '客户维表归属',
        }]
        self.plan['metrics'][0]['source'] = 'enriched'
        self.plan['metrics'][0]['measure'] = 'B'
        return self.plan

    def quality_check(self, **changes):
        item = {
            'id': 'balance',
            'kind': 'equal',
            'left': 'current',
            'right': 'current',
            'scope': 'each_target',
            'basis': 'Independent explicit control',
            'absolute_tolerance': '0',
            'relative_tolerance': '0',
        }
        item.update(changes)
        self.plan['checks'] = [item]
        return item

    def only_current(self):
        self.plan['metrics'] = [self.plan['metrics'][0]]
        self.plan['derived'] = []
        self.plan['target']['columns'] = [self.plan['target']['columns'][0]]

    def run_plan(self):
        return Workflow(self.api).prepare(self.plan)

    def test_lookup_full_apply_conservation_and_lineage(self):
        self.lookup_plan()
        result = Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
        self.assertEqual(result['status'], 'validated')
        book = self.api.xlsx.Workbook.load('filled.xlsx')
        self.assertEqual(book.cells['Data']['B2']['value'], Decimal(200))
        audit = json.loads(Path('audit.json').read_text(encoding='utf-8'))
        lookup = audit['lookups']['enriched']
        self.assertEqual(lookup['row_lineage'], [
            {'left_row': 2, 'right_row': 2}, {'left_row': 3, 'right_row': 2}, {'left_row': 4, 'right_row': 3},
        ])
        self.assertEqual((lookup['input_rows'], lookup['output_rows'], lookup['diagnostics']['unused_right_rows']), (3, 3, 1))
        amount = next(item for item in lookup['fact_conservation'] if item['column'] == 'B')
        self.assertEqual((amount['before_sum'], amount['after_sum']), ('250', '250'))
        self.assertIn('dimension', audit['source_regions'])
        self.assertEqual(audit['metrics']['current']['row_membership'][0]['physical_rows'], [2, 3])

    def test_one_to_one_and_duplicate_dimension_and_unmatched_fact(self):
        self.lookup_plan()['lookups'][0]['relationship'] = 'one_to_one'
        with self.assertRaisesRegex(ValueError, 'cardinality'):
            self.run_plan()
        self.plan['sources']['current']['exclude_rows'] = [3]
        candidate, _ = self.run_plan()
        self.assertEqual(candidate.cells['Data']['B2']['value'], Decimal(120))

        self.plan = self.case.plan = self.case.base_plan()
        self.lookup_plan()
        Path('dimension.xlsx').unlink()
        self.case.book('dimension.xlsx', [['客户', '机构'], ['x', '甲'], ['x', '乙'], ['y', '乙']])
        self.plan['sources']['dimension'].update(sha256=self.case.digest('dimension.xlsx'), repeated_keys='aggregate')
        with self.assertRaisesRegex(ValueError, 'cardinality'):
            self.run_plan()

        self.plan = self.case.plan = self.case.base_plan()
        self.lookup_plan()
        self.plan['sources']['dimension']['exclude_rows'] = [2]
        with self.assertRaisesRegex(ValueError, 'Unmatched lookup') as caught:
            self.run_plan()
        self.assertEqual(caught.exception.diagnostics['unmatched_left_rows'], 2)

    def test_lookup_chain_and_et_json_partial_dimension(self):
        self.lookup_plan()
        self.case.book('labels.xlsx', [['机构', '标识'], ['甲', '甲'], ['乙', '乙']])
        self.plan['sources']['labels'] = self.source('labels.xlsx', 'A1:B3', ['A'])
        second = {
            **self.plan['lookups'][0],
            'id': 'final',
            'left': 'enriched',
            'right': 'labels',
            'left_keys': ['lookup:机构'],
            'columns': [{'column': 'B', 'as': '归类'}],
            'keys': ['lookup:归类'],
        }
        self.plan['lookups'].append(second)
        self.plan['metrics'][0]['source'] = 'final'
        _, audit = self.run_plan()
        self.assertEqual(audit['source_regions']['final']['lookup_chain'], ['enriched', 'final'])

        Path('dimension_et.json').write_bytes(fixtures.et_json_fixture(
            {
                'A1': {'type': 'text', 'value': '客户'}, 'B1': {'type': 'text', 'value': '机构'},
                'A2': {'type': 'text', 'value': 'x'}, 'B2': {'type': 'text', 'value': '甲'},
                'A3': {'type': 'text', 'value': 'y'}, 'B3': {'type': 'text', 'value': '乙'},
            },
            status='partial',
            coverage={'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False},
        ))
        self.plan['sources']['dimension'].update(path='dimension_et.json', sha256=self.case.digest('dimension_et.json'), range='A1:B3')
        with self.assertRaisesRegex(ValueError, 'Partial ET'):
            self.run_plan()
        self.plan['sources']['dimension']['accept_partial'] = True
        _, audit = self.run_plan()
        self.assertEqual(audit['status'], 'partial')

    def test_equality_range_tolerance_and_total_scopes(self):
        self.quality_check()
        self.plan['checks'].append({
            'id': 'range',
            'kind': 'range',
            'left': 'current',
            'scope': 'each_target',
            'minimum': '50',
            'maximum': '200',
            'basis': 'Inclusive boundaries',
        })
        _, audit = self.run_plan()
        self.assertTrue(all(item['status'] == 'passed' for item in audit['checks']))

        self.plan['derived'].append({
            'id': 'control',
            'formula': 'A1+1',
            'bindings': {'A1': 'current'},
            'unit': '元',
            'period': '2026-10',
            'basis': 'Synthetic shifted control',
        })
        check = self.quality_check(right='control', absolute_tolerance='1')
        self.run_plan()
        check.update(absolute_tolerance='0', relative_tolerance='0.02')
        _, audit = self.run_plan()
        self.assertEqual(audit['checks'][0]['observations'][1]['tolerance'], Decimal('1.02'))
        check.update(relative_tolerance='0.019')
        with self.assertRaisesRegex(ValueError, 'reconciliation'):
            self.run_plan()
        check['on_failure'] = 'partial'
        result = Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
        self.assertEqual(result['status'], 'partial')

    def test_period_coverage_ratio_and_blank_propagation(self):
        self.case.replace_source([['机构', '金额', '月份'], ['甲', 120, '2026-09'], ['甲', 80, '2026-10'], ['乙', 50, '2026-10']])
        self.plan['sources']['current'].update(
            range='A1:C4',
            period_check={'column': 'C', 'expected': ['2026-09', '2026-10'], 'missing': 'reject'},
        )
        with self.assertRaisesRegex(ValueError, 'periods are missing'):
            self.run_plan()
        self.plan['sources']['current']['period_check']['missing'] = 'partial'
        _, audit = self.run_plan()
        self.assertEqual(audit['status'], 'partial')
        self.assertEqual(audit['source_regions']['current']['period_coverage']['missing_entity_periods'][0]['periods'], ['2026-09'])

        self.plan = self.case.plan = self.case.base_plan()
        self.plan['derived'] = [{
            'id': 'ratio',
            'operation': 'ratio',
            'numerator': 'current',
            'denominator': 'prior',
            'unit': '%',
            'period': '2026-10/09',
            'basis': 'Current divided by prior',
            'scale': '100',
        }]
        self.plan['target']['columns'] = [{'column': 'B', 'metric': 'ratio', 'unit': '%', 'period': '2026-10/09', 'decimals': 2}]
        self.case.replace_source([['机构', '金额'], ['甲', 0], ['乙', -100]], 'prior')
        with self.assertRaisesRegex(ValueError, 'zero_denominator'):
            self.run_plan()
        self.plan['derived'][0]['zero_denominator'] = 'blank'
        candidate, audit = self.run_plan()
        self.assertIsNone(candidate.cells['Data']['B2']['value'])
        self.assertEqual(candidate.cells['Data']['B3']['value'], Decimal(-50))
        self.assertEqual(audit['status'], 'partial')

    def test_cli_reports_checks_and_lookup_without_printing_full_rows(self):
        self.lookup_plan()
        self.quality_check()
        command = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_workflow.py'),
            'apply', '--output', 'filled.xlsx', '--audit', 'audit.json',
        ]
        child = subprocess.run(command, input=encode(self.plan), text=True, capture_output=True, timeout=60)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        payload = json.loads(child.stdout)
        self.assertTrue(payload['delivery_incomplete'])
        self.assertEqual(payload['status'], 'validated')
        self.assertEqual(child.stderr, '')

    def test_partial_single_workbook_delivery_archives_and_cleans_with_compact_receipt(self):
        self.case.replace_source([
            ['机构', '金额', '月份'], ['甲', 120, '2026-09'], ['甲', 80, '2026-10'], ['乙', 50, '2026-10'],
        ])
        self.plan['sources']['current'].update(
            range='A1:C4',
            period_check={'column': 'C', 'expected': ['2026-09', '2026-10'], 'missing': 'partial'},
        )
        before = set(Path('.').iterdir())
        routing = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'partial-single-workbook'}]})
        command = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--apply-plan', 'filled.xlsx', '--ai-notice-cell', 'Data', 'F1',
        ]
        process = subprocess.run(
            command, input=encode(self.plan), text=True, capture_output=True,
            env={**os.environ, 'ROUTER_CONFIG_VARIABLES': routing}, timeout=60, check=False,
        )
        self.assertEqual(process.returncode, 3, process.stdout + process.stderr)
        receipt = json.loads(process.stdout)
        self.assertEqual(receipt['status'], 'partial')
        self.assertEqual(receipt['final_deliverables'], ['filled.xlsx'])
        self.assertIs(receipt['audit_written'], False)
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertNotIn('delivery', receipt)
        self.assertNotIn('manifest', receipt)
        self.assertEqual(set(Path('.').iterdir()) - before, {Path('filled.xlsx'), Path('output')})
        archived = Path('output/partial-single-workbook/filled.xlsx')
        self.assertEqual(archived.read_bytes(), Path('filled.xlsx').read_bytes())

    def test_accepted_metadata_only_delivery_is_complete_with_warning(self):
        cells = {'A1': {'type': 'text', 'value': '机构'}, 'B1': {'type': 'text', 'value': '金额'},
                 'A2': {'type': 'text', 'value': '甲'}, 'B2': {'type': 'number', 'value': '150'},
                 'A3': {'type': 'text', 'value': '乙'}, 'B3': {'type': 'number', 'value': '100'}}
        Path('prior_et.json').write_bytes(fixtures.et_json_fixture(
            cells, status='partial', schema='biff8_readonly_v1',
            issues=[{'code': 'non_cell_metadata_not_decoded'}],
            coverage={'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False,
                      'issues_truncated': False},
        ))
        self.plan['sources']['prior'].update(path='prior_et.json', sha256=self.case.digest('prior_et.json'), accept_partial=True)
        routing = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'metadata-only'}]})
        command = [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
                   '--apply-plan', 'filled.xlsx', '--ai-notice-cell', 'Data', 'F1']
        result = subprocess.run(command, input=encode(self.plan), text=True, capture_output=True,
                                env={**os.environ, 'ROUTER_CONFIG_VARIABLES': routing}, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt['status'], 'partial')
        for key in ('accepted_metadata_only', 'business_complete', 'delivery_complete', 'archive_verified', 'cleanup_complete'):
            self.assertTrue(receipt[key], key)
        self.assertGreater(receipt['warning_count'], 0)
        self.assertEqual(Path('filled.xlsx').read_bytes(), Path('output/metadata-only/filled.xlsx').read_bytes())
        command[command.index('filled.xlsx')] = 'unarchived.xlsx'
        failure = subprocess.run(command, input=encode(self.plan), text=True, capture_output=True,
                                 env={**os.environ, 'ROUTER_CONFIG_VARIABLES': ''}, timeout=60, check=False)
        self.assertNotEqual(failure.returncode, 0, failure.stdout + failure.stderr)
        incomplete = json.loads(failure.stdout)
        self.assertFalse(incomplete['delivery_complete'])
        self.assertFalse(incomplete['archive_verified'])
        self.assertTrue(Path('unarchived.xlsx').exists())

    def test_truncated_or_unknown_source_issue_is_not_complete(self):
        cells = {'A1': {'type': 'text', 'value': '机构'}, 'B1': {'type': 'text', 'value': '金额'},
                 'A2': {'type': 'text', 'value': '甲'}, 'B2': {'type': 'number', 'value': '150'},
                 'A3': {'type': 'text', 'value': '乙'}, 'B3': {'type': 'number', 'value': '100'}}
        for code, truncated in (('non_cell_metadata_not_decoded', True), ('unknown_issue', False)):
            with self.subTest(code=code, truncated=truncated):
                Path('prior_et.json').write_bytes(fixtures.et_json_fixture(
                    cells, status='partial', schema='biff8_readonly_v1', issues=[{'code': code}],
                    coverage={'cell_value_coverage': 'complete_within_declared_sheets',
                              'omissions_affect_cell_values': False, 'issues_truncated': truncated},
                ))
                self.plan['sources']['prior'].update(path='prior_et.json', sha256=self.case.digest('prior_et.json'), accept_partial=True)
                _, report = Workflow(self.api).prepare(self.plan)
                self.assertFalse(report['accepted_metadata_only'])


if __name__ == '__main__':
    unittest.main()
