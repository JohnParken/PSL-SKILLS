# SPDX-License-Identifier: MIT
"""In-process workflow tests for tll-xlsx; synthetic fixtures only."""
import copy
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from xlsx_workflow import Workflow, encode
from xlsx_workflow_runtime import WorkflowBackend, WorkflowError, bounded_result, read_request, snapshot, workflow_source_stages
import run_xlsx_task as runner


def et_json_fixture(cells, *, status='ok', schema='ooxml_spreadsheet_readonly_v1', issues=None, coverage=None):
    """Build a bounded synthetic ET full extraction JSON payload."""
    parsed_key = 'spreadsheet_parsed' if schema == 'ooxml_spreadsheet_readonly_v1' else 'biff_parsed'
    payload = {
        'schema_version': schema,
        parsed_key: True,
        'status': status,
        'date_system': '1900',
        'sheets': [{'name': 'Data', 'cells': cells, 'merges': []}],
        'issues': issues or [],
    }
    if coverage:
        payload.update(coverage)
    return json.dumps(payload, ensure_ascii=False).encode('utf-8')


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tll-xlsx-workflow-test-')
        self.previous = Path.cwd()
        os.chdir(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, self.previous)
        environment = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': '', 'DOCX_DEBUG_ROUTER_CONFIG': '0'})
        environment.start()
        self.addCleanup(environment.stop)
        self.api = WorkflowBackend()
        self.book('current.xlsx', [['机构', '金额'], ['甲', 120], ['甲', 80], ['乙', 50]])
        self.book('prior.xlsx', [['机构', '金额'], ['甲', 150], ['乙', 100]])
        self.book('target.xlsx', [['机构', '余额', '增量', '增幅'], ['甲'], ['乙']])
        self.plan = self.base_plan()

    def book(self, path, rows, extra=None):
        cells = {
            self.api.analysis.column_name(col) + str(row): {'value': value}
            for row, values in enumerate(rows, 1) for col, value in enumerate(values, 1)
        }
        cells.update(extra or {})
        book = self.api.xlsx.Workbook.create({'sheets': [{'name': 'Data', 'cells': cells}]})
        book._save_for_delivery(path)
        return book

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def base_plan(self):
        def source(path, cell_range, period):
            return {
                'path': path,
                'sha256': self.digest(path),
                'sheet': 'Data',
                'range': cell_range,
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'unit': '元',
                'period': period,
                'repeated_keys': 'aggregate',
            }

        return {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {
                'current': source('current.xlsx', 'A1:B4', '2026-10'),
                'prior': source('prior.xlsx', 'A1:B3', '2026-09'),
            },
            'target': {
                'path': 'target.xlsx',
                'sha256': self.digest('target.xlsx'),
                'sheet': 'Data',
                'range': 'A1:D3',
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'columns': [
                    {'column': {'path': ['余额']}, 'metric': 'current', 'unit': '元', 'period': '2026-10', 'decimals': 2},
                    {'column': 'C', 'metric': 'change', 'unit': '元', 'period': '2026-10/09', 'decimals': 2},
                    {'column': 'D', 'metric': 'growth', 'unit': '%', 'period': '2026-10/09', 'decimals': 2},
                ],
            },
            'metrics': [
                {'id': name, 'source': name, 'operation': 'sum', 'measure': {'path': ['金额']}, 'basis': '按机构汇总明细'}
                for name in ('current', 'prior')
            ],
            'derived': [
                {
                    'id': 'change',
                    'formula': 'A1-B1',
                    'bindings': {'A1': 'current', 'B1': 'prior'},
                    'unit': '元',
                    'period': '2026-10/09',
                    'basis': '十月减九月',
                },
                {
                    'id': 'growth',
                    'formula': 'A1/B1*100',
                    'bindings': {'A1': 'change', 'B1': 'prior'},
                    'unit': '%',
                    'period': '2026-10/09',
                    'basis': '增量除以上月余额乘100',
                },
            ],
        }

    def prepare(self, plan=None):
        return Workflow(self.api).prepare(plan or self.plan)

    def test_date_ranges_and_prefixes_select_months_for_year_over_year(self):
        rows = [
            ['机构', '金额', '记账日期'],
            ['甲', 120, '2026-11-01'], ['甲', 80, '2026-11-30'], ['乙', 120, '2026-11-15'],
            ['甲', 100, '2025-11-01'], ['甲', 50, '2025-11-30'], ['乙', 80, '2025-11-15'],
            ['甲', 999, '2026-10-31'], ['甲', 999, '2026-12-01'], ['甲', 999, '2025-12-01'],
            ['甲', 999, 20261101], ['甲', 999, ' 2026-11-15'], ['甲', 999, None],
        ]
        self.book('ledger.xlsx', rows)
        digest = self.digest('ledger.xlsx')
        for use_prefix in (False, True):
            with self.subTest(use_prefix=use_prefix):
                plan = self.base_plan()
                for name, period in (('current', '2026-11'), ('prior', '2025-11')):
                    terms = [('startswith', period)] if use_prefix else [('ge', period + '-01'), ('le', period + '-30')]
                    plan['sources'][name].update(
                        path='ledger.xlsx', sha256=digest, range=f'A1:C{len(rows)}', period=period,
                        filters=[{'column': {'path': ['记账日期']}, 'op': op, 'value': value} for op, value in terms],
                    )
                plan['target']['columns'][0]['period'] = '2026-11'
                for column in plan['target']['columns'][1:]:
                    column['period'] = '2026-11/2025-11'
                for derived in plan['derived']:
                    derived['period'] = '2026-11/2025-11'
                    derived['basis'] = '十一月同比'
                candidate, audit = self.prepare(plan)
                cells = candidate.cells['Data']
                self.assertEqual(
                    [cells[ref]['value'] for ref in ('B2', 'C2', 'D2', 'B3', 'C3', 'D3')],
                    [Decimal('200'), Decimal('50'), Decimal('33.33'), Decimal('120'), Decimal('40'), Decimal('50')],
                )
                self.assertEqual([r['physical_rows'] for r in audit['metrics']['current']['row_membership']], [[2, 3], [4]])
                self.assertEqual([r['physical_rows'] for r in audit['metrics']['prior']['row_membership']], [[5, 6], [7]])
                cmd = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run', 'workflow', 'plan']
                result = subprocess.run(cmd, input=encode(plan), capture_output=True, text=True, timeout=60, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)['write_count'], 6)
                self.assertEqual(self.digest('ledger.xlsx'), digest)

    def replace_source(self, rows, name='current'):
        source = self.plan['sources'][name]
        Path(source['path']).unlink()
        self.book(source['path'], rows)
        source['sha256'] = self.digest(source['path'])
        source['range'] = 'A1:B' + str(len(rows))

    def test_union_validation_distinguishes_type_and_count_errors(self):
        secret = '/private/task/客户原文'
        for field, limit_message in (('unions', 'At most 16 source unions'), ('lookups', 'At most 16 dimension lookups')):
            for value, message in (({secret: {}}, f'{field} must be a JSON list of objects'),
                                   ([{secret: True}] * 17, limit_message),
                                   ([secret], f'{field}\\[0\\] must be a JSON object')):
                with self.subTest(field=field, message=message):
                    with self.assertRaisesRegex(ValueError, message) as caught:
                        self.prepare({**self.plan, field: value})
                    self.assertNotIn(secret, str(caught.exception))

    def test_unknown_sheets_locate_selector_without_echoing_paths(self):
        workflow = Workflow(self.api)
        with self.assertRaisesRegex(ValueError, r"files\[0\].sheet: 'Missing Sheet'.*workflow names"):
            workflow.inspect({'files': [{'path': 'current.xlsx', 'sheet': 'Missing Sheet'}]})
        spec = {**self.plan['sources']['current'], 'sheet': 'Missing Sheet'}
        with self.assertRaisesRegex(ValueError, r"sources\['current'\].sheet: 'Missing Sheet'.*workflow inspect"):
            workflow.source_table('current', spec)
        for selector in ('/private/host/客户原文', {'sheet': '客户原文'}):
            with self.subTest(selector_type=type(selector).__name__):
                with self.assertRaisesRegex(ValueError, r'Unknown target worksheet in target.sheet: <redacted>') as caught:
                    workflow.target({**self.plan['target'], 'sheet': selector})
                self.assertNotIn('客户原文', str(caught.exception))
                self.assertNotIn('/private', str(caught.exception))

    def test_target_range_distinguishes_empty_rows_and_budget(self):
        for area, message in (('A1:D1', 'target.range has no data rows'),
                              ('A1:D10002', 'target.range exceeds the 10000-row write limit')):
            with self.subTest(area=area):
                with self.assertRaisesRegex(ValueError, message) as caught:
                    Workflow(self.api).target({**self.plan['target'], 'range': area})
                self.assertNotIn('机构', str(caught.exception))
                self.assertNotIn(str(Path.cwd()), str(caught.exception))

    def test_union_deduplicates_at_source_granularity_then_groups_for_template(self):
        headers = ['项目编号', '期间', '金额', '机构']
        self.book('first.xlsx', [headers, ['001', '2026-10', 120, '甲'], ['009', '2026-09', 50, '甲']])
        self.book('second.xlsx', [headers, ['001', '2026-10', 120, '甲'], ['002', '2026-10', 65, '乙']])
        plan = self.base_plan()
        plan['sources'] = {
            name: {
                **plan['sources']['current'],
                'path': path,
                'sha256': self.digest(path),
                'range': 'A1:D3',
                'keys': ['A', 'B'],
                'filters': [{'column': 'B', 'op': 'eq', 'value': '2026-10'}],
            }
            for name, path in (('first', 'first.xlsx'), ('second', 'second.xlsx'))
        }
        plan['unions'] = [{
            'id': 'projects',
            'sources': ['first', 'second'],
            'deduplicate_by': ['A', 'B'],
            'group_by': ['D'],
            'basis': '按项目和期间去重',
        }]
        plan['metrics'] = [{'id': 'current', 'source': 'projects', 'operation': 'sum', 'measure': 'C', 'basis': '按机构汇总'}]
        plan['target']['columns'] = plan['target']['columns'][:1]
        plan['derived'] = []
        candidate, audit = self.prepare(plan)
        self.assertEqual([candidate.cells['Data'][ref]['value'] for ref in ('B2', 'B3')], [Decimal(120), Decimal(65)])
        self.assertEqual(audit['unions'][0]['duplicates_removed'], 1)
        self.assertEqual(audit['unions'][0]['row_sources'][1], [
            {'source': 'first', 'physical_row': 2}, {'source': 'second', 'physical_row': 2},
        ])
        self.assertIn('source_rows', audit['metrics']['current']['row_membership'][0])

        sensitive = '/private/host/内部业务'
        for field in ('column paths', 'unit', 'period', 'date_system'):
            with self.subTest(field=field):
                workflow = Workflow(self.api)
                tables = {name: workflow.source_table(name, spec) for name, spec in plan['sources'].items()}
                table, _ = tables['second']
                if field == 'column paths':
                    table[3]['header_schema']['columns'][0]['path'] = [{'value': sensitive}]
                else:
                    table[3][field] = sensitive
                with self.assertRaisesRegex(ValueError, f'different {field}') as caught:
                    workflow.combine_sources(plan['unions'], tables)
                self.assertNotIn(sensitive, str(caught.exception))

        Path('second.xlsx').unlink()
        self.book('second.xlsx', [headers, ['001', '2026-10', 121, '甲'], ['002', '2026-10', 65, '乙']])
        plan['sources']['second']['sha256'] = self.digest('second.xlsx')
        with self.assertRaisesRegex(WorkflowError, 'Conflicting source union duplicate') as error:
            self.prepare(plan)
        self.assertEqual(error.exception.diagnostics['conflicting'], {'source': 'second', 'physical_row': 2})

    def test_union_lookup_chains_write_back_with_row_lineage(self):
        headers = ['凭证号', '院系码', '金额']
        self.book('fact.xlsx', [headers, ['0001', 'D01', 120], ['0002', 'D01', 30]])
        et_rows = [headers, ['0001', 'D01', 120], ['0003', 'D02', 65]]
        cells = {column + str(number): {'type': 'text' if isinstance(value, str) else 'number', 'value': str(value)}
                 for number, row in enumerate(et_rows, 1) for column, value in zip('ABC', row)}
        Path('et_values.json').write_bytes(et_json_fixture(cells))
        self.book('dimension.xlsx', [['院系码', '院系'], ['D01', '甲'], ['D02', '乙']])
        plan = self.base_plan()
        base = plan['sources']['current']
        plan['sources'] = {
            alias: {**base, 'path': name, 'sha256': self.digest(name), 'range': area, 'keys': ['A']}
            for alias, name, area in (('fact', 'fact.xlsx', 'A1:C3'), ('et', 'et_values.json', 'A1:C3'),
                                      ('dimension', 'dimension.xlsx', 'A1:B3'))
        }
        union = {'id': 'dedup', 'sources': ['fact', 'et'], 'deduplicate_by': ['A'], 'group_by': ['B'], 'basis': '凭证去重'}
        lookup = {
            'id': 'enriched', 'left': 'dedup', 'right': 'dimension', 'left_keys': ['B'], 'right_keys': ['A'],
            'columns': [{'column': 'B', 'as': '院系'}], 'relationship': 'many_to_one',
            'max_rows': 20, 'keys': ['lookup:院系'], 'repeated_keys': 'aggregate', 'basis': '院系维表',
        }
        metric = {**plan['metrics'][0], 'source': 'enriched', 'measure': 'C'}
        plan.update(lookups=[lookup], unions=[union], metrics=[metric], derived=[])
        plan['target']['columns'] = plan['target']['columns'][:1]
        protected = {item['path']: item['sha256'] for item in [*plan['sources'].values(), plan['target']]}
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wf-union-lookup'}]})}
        command = [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--apply-plan', 'joined.xlsx',
                   '--audit', 'audit.json', '--ai-notice-cell', 'Data', 'F1']
        result = subprocess.run(command, input=encode(plan), capture_output=True, text=True, env=env, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)['archive_verified'])
        self.assertEqual({file: self.digest(file) for file in protected}, protected)
        output = self.api.xlsx.Workbook.load('joined.xlsx')
        self.assertEqual([output.cells['Data'][ref]['value'] for ref in ('B2', 'B3')], [Decimal(150), Decimal(65)])
        audit = json.loads(Path('audit.json').read_bytes())
        self.assertEqual(audit['unions'][0]['duplicates_removed'], 1)
        self.assertEqual(audit['lookups']['enriched']['row_lineage'][0], {'left_row': 1, 'right_row': 2})
        self.assertEqual(audit['metrics']['current']['row_membership'][0]['source_rows'][0],
                         [{'source': 'fact', 'physical_row': 2}, {'source': 'et', 'physical_row': 2}])
        self.assertEqual(audit['source_regions']['enriched']['lookup_chain'], ['enriched'])
        self.assertEqual(audit['source_regions']['enriched']['key_diagnostics']['duplicate_key_groups'], 1)

        reverse = {**plan, 'lookups': [{**lookup, 'id': alias + '_dim', 'left': alias} for alias in ('fact', 'et')],
                   'unions': [{**union, 'sources': ['fact_dim', 'et_dim'], 'group_by': ['lookup:院系']}],
                   'metrics': [{**metric, 'source': 'dedup'}]}
        candidate, audit = self.prepare(reverse)
        self.assertEqual([candidate.cells['Data'][ref]['value'] for ref in ('B2', 'B3')], [Decimal(150), Decimal(65)])
        self.assertEqual(audit['source_regions']['dedup']['lookup_chain'], ['fact_dim', 'et_dim'])
        self.assertEqual(audit['unions'][0]['row_sources'][1],
                         [{'source': 'fact_dim', 'physical_row': 2}, {'source': 'et_dim', 'physical_row': 2}])

    def test_source_stages_reject_cycles_and_nonraw_dimensions(self):
        lookup = {'id': 'enriched', 'left': 'dedup', 'right': 'dimension'}
        union = {'id': 'dedup', 'sources': ['fact', 'enriched']}
        for lookups, unions, message in (
            ([lookup], [union], 'Cyclic lookup/union dependencies'),
            ([{**lookup, 'left': 'enriched'}], [], 'Cyclic lookup/union dependencies'),
            ([{**lookup, 'right': 'dedup'}], [{**union, 'sources': ['fact', 'dimension']}], 'right must name a raw dimension'),
            ([{**lookup, 'left': 'unknown'}], [], 'unknown source or stage ID'),
            ([{**lookup, 'id': 'dedup'}], [union], 'id must be unique'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                workflow_source_stages({'lookups': lookups, 'unions': unions}, {'fact', 'dimension'})

    def test_end_to_end_apply_via_runner_with_ai_notice_and_same_turn_continue_edit(self):
        before = {path: Path(path).read_bytes() for path in ('current.xlsx', 'prior.xlsx', 'target.xlsx')}
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wf-same-turn'}]})
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': config}
        cmd = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--ai-notice-cell', 'Data', 'F1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
        ]
        child = subprocess.run(cmd, env=env, input=encode(self.plan), capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        receipt = json.loads(child.stdout)
        self.assertEqual(receipt['status'], 'validated')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertEqual(receipt['ai_notice'], {'status': 'applied', 'sheet': 'Data', 'cell': 'F1'})
        self.assertTrue(receipt['audit_written'])
        self.assertEqual(receipt['final_deliverables'], ['filled.xlsx', 'audit.json'])
        book = self.api.xlsx.Workbook.load('filled.xlsx')
        cells = book.cells['Data']
        self.assertEqual([cells[ref]['value'] for ref in ('B2', 'C2', 'D2', 'B3', 'C3', 'D3')],
                         [Decimal(200), Decimal(50), Decimal('33.33'), Decimal(50), Decimal(-50), Decimal(-50)])
        self.assertEqual(cells['F1']['value'], '本内容由AI生成，仅供参考。')
        audit = json.loads(Path('audit.json').read_text(encoding='utf-8'))
        self.assertEqual(audit['ai_notice'], {'status': 'applied', 'sheet': 'Data', 'cell': 'F1'})
        self.assertEqual(audit['metrics']['current']['row_membership'][0]['physical_rows'], [2, 3])
        for path, raw in before.items():
            self.assertEqual(Path(path).read_bytes(), raw)

        archived = Path('output/wf-same-turn')
        expected = {path: path.read_bytes() for path in
                    (Path('filled.xlsx'), Path('audit.json'), archived / 'filled.xlsx', archived / 'audit.json')}
        for args in (cmd, [*cmd[:-3], 'unused.xlsx', '--audit', 'audit.json']):
            collision = subprocess.run(args, env=env, input=encode(self.plan), capture_output=True, text=True, timeout=60)
            self.assertEqual(collision.returncode, 1, collision.stdout + collision.stderr)
            self.assertIn('already exists', json.loads(collision.stdout)['message'])
            self.assertEqual({path: path.read_bytes() for path in expected}, expected)
        self.assertFalse(Path('unused.xlsx').exists())

        # Same-turn continue-edit on the workflow-filled workbook using receipt sha256.
        cont_cmd = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--ai-notice-cell', 'Data', 'F1',
            '--continue-edit', 'filled.xlsx', receipt['sha256'],
        ]
        patch_spec = {'sheets': [{'name': 'Data', 'cells': {'E1': {'value': '备注'}}}]}
        cont = subprocess.run(cont_cmd, env=env, input=json.dumps(patch_spec), capture_output=True, text=True, timeout=60)
        self.assertEqual(cont.returncode, 0, cont.stdout + cont.stderr)
        cont_receipt = json.loads(cont.stdout)
        self.assertTrue(cont_receipt['archive_verified'])
        self.assertTrue(cont_receipt['same_turn_edit_ready'])
        self.assertEqual(self.api.xlsx.Workbook.load('filled.xlsx').cells['Data']['E1']['value'], '备注')
        self.assertEqual({path.name for path in archived.iterdir()}, {'filled.xlsx', 'audit.json'})

    def test_end_to_end_apply_via_runner_without_audit_and_same_turn_continue_edit(self):
        before = {path: Path(path).read_bytes() for path in ('current.xlsx', 'prior.xlsx', 'target.xlsx')}
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wf-no-audit'}]})
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': config}
        cmd = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--ai-notice-cell', 'Data', 'F1', '--apply-plan', 'filled.xlsx',
        ]
        child = subprocess.run(cmd, env=env, input=encode(self.plan), capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        receipt = json.loads(child.stdout)
        self.assertEqual(receipt['status'], 'validated')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertFalse(receipt['audit_written'])
        self.assertNotIn('audit', receipt)
        self.assertNotIn('audit_sha256', receipt)
        self.assertEqual(receipt['ai_notice'], {'status': 'applied', 'sheet': 'Data', 'cell': 'F1'})
        self.assertEqual(receipt['final_deliverables'], ['filled.xlsx'])
        book = self.api.xlsx.Workbook.load('filled.xlsx')
        cells = book.cells['Data']
        self.assertEqual(
            [cells[ref]['value'] for ref in ('B2', 'C2', 'D2', 'B3', 'C3', 'D3')],
            [Decimal(200), Decimal(50), Decimal('33.33'), Decimal(50), Decimal(-50), Decimal(-50)],
        )
        self.assertEqual(cells['F1']['value'], '本内容由AI生成，仅供参考。')
        self.assertFalse(Path('audit.json').exists())
        for path, raw in before.items():
            self.assertEqual(Path(path).read_bytes(), raw)

        cont_cmd = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--ai-notice-cell', 'Data', 'F1', '--continue-edit', 'filled.xlsx', receipt['sha256'],
        ]
        patch_spec = {'sheets': [{'name': 'Data', 'cells': {'E1': {'value': '续改'}}}]}
        cont = subprocess.run(
            cont_cmd, env=env, input=json.dumps(patch_spec), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(cont.returncode, 0, cont.stdout + cont.stderr)
        cont_receipt = json.loads(cont.stdout)
        self.assertTrue(cont_receipt['archive_verified'])
        self.assertTrue(cont_receipt['same_turn_edit_ready'])
        self.assertEqual(self.api.xlsx.Workbook.load('filled.xlsx').cells['Data']['E1']['value'], '续改')
        archived = Path('output/wf-no-audit')
        self.assertEqual({path.name for path in archived.iterdir()}, {'filled.xlsx'})
        self.assertEqual(
            {path.name for path in Path('.').iterdir()},
            {'current.xlsx', 'prior.xlsx', 'target.xlsx', 'filled.xlsx', 'output'},
        )
        self.assertFalse(Path('audit.json').exists())
        for path, raw in before.items():
            self.assertEqual(Path(path).read_bytes(), raw)

    def test_runner_rejects_standalone_audit_and_child_audit_abbreviations(self):
        standalone = subprocess.run(
            [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--audit', 'audit.json'],
            input=encode(self.plan), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(standalone.returncode, 1)
        self.assertIn('requires --apply-plan', json.loads(standalone.stdout)['message'])
        self.assertFalse(Path('audit.json').exists())

        config = {'plan': self.plan}
        for audit_arguments in (['--audit=rogue.json'], ['--aud', 'rogue.json']):
            specification = {
                'script': 'xlsx_workflow.py',
                'arguments': ['apply', '@plan', '--output', 'filled.xlsx', *audit_arguments],
                'output': 'filled.xlsx',
                'configs': config,
            }
            child = subprocess.run(
                [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
                 '--ai-notice-cell', 'Data', 'F1'],
                input=json.dumps(specification), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertIn('exact --audit', json.loads(child.stdout)['message'])
            self.assertFalse(Path('filled.xlsx').exists())
            self.assertFalse(Path('rogue.json').exists())
        self.assertEqual({path.name for path in Path('.').iterdir()}, {'current.xlsx', 'prior.xlsx', 'target.xlsx'})

    def test_runner_keeps_requested_audit_partial_unfinished_when_audit_is_missing(self):
        specification = {
            'script': 'xlsx_workflow.py',
            'arguments': ['apply', '@plan', '--output', 'filled.xlsx', '--audit', 'audit.json'],
            'output': 'filled.xlsx',
            'audit': 'audit.json',
            'configs': {'plan': self.plan},
        }

        def child_result(_script, _arguments, *, output=None, notice_options=None):
            self.assertIsNotNone(notice_options)
            Path(output).write_bytes(b'workbook without requested audit')
            return 3, {
                'schema_version': 'table_workflow_receipt_v1',
                'status': 'partial',
                'output': 'filled.xlsx',
                'output_written': True,
                'audit_written': False,
                'audit': 'audit.json',
                'final_deliverables': ['filled.xlsx', 'audit.json'],
                'delivery': {
                    'archive_status': 'not_attempted',
                    'archive_verified': False,
                    'archive_attempted': False,
                    'files': [],
                    'temporary_residuals': [],
                },
            }

        with patch.object(runner, '_run_child', side_effect=child_result):
            code, receipt = runner.run_task(
                specification, ai_notice_cell=('Data', 'F1'),
            )

        self.assertEqual(code, 3)
        self.assertTrue(Path('filled.xlsx').is_file())
        self.assertFalse(Path('audit.json').exists())
        self.assertEqual(receipt['status'], 'partial')
        self.assertTrue(receipt['output_written'])
        self.assertFalse(receipt['audit_written'])
        self.assertEqual(receipt['final_deliverables'], ['filled.xlsx', 'audit.json'])
        self.assertNotEqual(receipt['task_status'], 'completed')
        self.assertTrue(receipt['cleanup_complete'])

    def test_runner_rejects_apply_plan_without_ai_notice(self):
        cmd = [
            sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
        ]
        child = subprocess.run(cmd, input=encode(self.plan), capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 1)
        self.assertIn('ai-notice', json.loads(child.stdout)['message'])
        self.assertFalse(Path('filled.xlsx').exists())
        self.assertFalse(Path('audit.json').exists())

    def test_three_sources_and_input_order(self):
        self.book('third.xlsx', [['机构', '金额'], ['乙', 4], ['甲', 3]])
        third = copy.deepcopy(self.plan['sources']['prior'])
        third.update(path='third.xlsx', sha256=self.digest('third.xlsx'))
        self.plan['sources']['third'] = third
        self.plan['metrics'].append({'id': 'third', 'source': 'third', 'operation': 'sum', 'measure': 'B', 'basis': '第三来源'})
        self.plan['derived'][0].update(formula='A1-B1+C1', bindings={'A1': 'current', 'B1': 'prior', 'C1': 'third'})
        self.plan['sources'] = dict(reversed(list(self.plan['sources'].items())))
        _, audit = self.prepare()
        self.assertEqual(next(item['value'] for item in audit['writes'] if item['cell'] == 'C2'), Decimal(53))

    def test_duplicate_missing_and_unmatched_keys_rejected(self):
        self.plan['sources']['current']['repeated_keys'] = 'reject'
        with self.assertRaisesRegex(WorkflowError, 'repeated keys'):
            self.prepare()
        self.plan = self.base_plan()
        self.replace_source([['机构', '金额'], [None, 120], ['甲', 80], ['乙', 50]])
        with self.assertRaisesRegex(WorkflowError, 'Missing source keys'):
            self.prepare()
        self.replace_source([['机构', '金额'], ['甲', 200]])
        with self.assertRaisesRegex(ValueError, 'Unmatched target'):
            self.prepare()

    def test_unmatched_blank_does_not_count_existing_keys_or_clear_template(self):
        self.plan['sources'].pop('prior')
        self.plan['metrics'] = self.plan['metrics'][:1]
        self.plan['metrics'][0]['missing_target'] = 'blank'
        self.plan['derived'] = []
        target = self.plan['target']
        target['columns'] = target['columns'][:1]
        target['overwrite'] = 'replace_values'
        self.replace_source([['机构', '金额'], ['丙', 100]])
        self.book('filled.xlsx', [['机构', '余额', '增量', '增幅'], ['甲', 10], ['乙', 20]])
        for name, reason in [('target.xlsx', 'empty_write'), ('filled.xlsx', 'unapproved_clear')]:
            target.update(path=name, sha256=self.digest(name))
            with self.assertRaises(ValueError) as error:
                Workflow(self.api).apply(self.plan, 'copy.xlsx', 'audit.json', ai_notice=True)
            self.assertEqual(error.exception.receipt['reason_code'], reason)
            self.assertEqual(self.digest(name), target['sha256'])
            self.assertFalse(Path('copy.xlsx').exists())
            self.assertFalse(Path('audit.json').exists())

    def test_unit_period_scale_and_blank_policies(self):
        for field, value in [('unit', '万元'), ('period', '2026-09')]:
            plan = copy.deepcopy(self.plan)
            plan['target']['columns'][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'unit/period'):
                self.prepare(plan)
        self.plan['metrics'][0].update(scale='0.0001', unit='万元')
        self.plan['target']['columns'][0]['unit'] = '万元'
        self.plan['derived'][0]['formula'] = 'A1*10000-B1'
        _, audit = self.prepare()
        self.assertEqual(audit['writes'][0]['value'], Decimal('0.02'))

        self.plan = self.base_plan()
        self.replace_source([['机构', '金额'], ['甲', 200], ['甲', None], ['乙', 50]])
        with self.assertRaisesRegex(WorkflowError, 'Blank measure'):
            self.prepare()
        self.plan['metrics'][0]['missing'] = 'omit'
        _, audit = self.prepare()
        self.assertEqual(audit['status'], 'partial')
        self.assertEqual(audit['warnings'][0]['blank_measures_omitted'], 1)

    def test_text_amount_exclude_rows_filters_and_zero_denominator(self):
        self.replace_source([['机构', '金额'], ['甲', '200'], ['乙', 50]])
        with self.assertRaisesRegex(ValueError, 'Non-numeric'):
            self.prepare()
        self.replace_source([['机构', '金额'], ['甲', 120], ['甲', 80], ['乙', 50], ['甲', 200]])
        self.plan['sources']['current']['exclude_rows'] = [5]
        _, audit = self.prepare()
        self.assertEqual(audit['writes'][0]['value'], Decimal(200))
        self.plan['sources']['current']['filters'] = [{'column': 'B', 'op': 'le', 'value': 100}]
        _, audit = self.prepare()
        self.assertEqual(audit['writes'][0]['value'], Decimal(80))
        self.replace_source([['机构', '金额'], ['甲', 0], ['乙', 100]], 'prior')
        with self.assertRaises(self.api.formula.FormulaError):
            self.prepare()

    def test_source_formula_modes_and_template_protection(self):
        Path('current.xlsx').unlink()
        book = self.book('current.xlsx', [['机构', '金额'], ['甲'], ['乙', 50]], {'B2': {'formula': '120+80'}})
        self.plan['sources']['current'].update(sha256=self.digest('current.xlsx'), range='A1:B3')
        with self.assertRaisesRegex(ValueError, 'Formula'):
            self.prepare()
        self.plan['sources']['current']['formulas'] = 'cached'
        with self.assertRaisesRegex(ValueError, r"Missing formula cache at sheet 'Data', row 1, col 1.*Stop publication") as caught:
            self.prepare()
        self.assertNotIn('120+80', str(caught.exception))
        self.assertNotIn(str(Path.cwd()), str(caught.exception))
        book.calculate()
        Path('current.xlsx').unlink()
        book._save_for_delivery('current.xlsx')
        self.plan['sources']['current']['sha256'] = self.digest('current.xlsx')
        _, audit = self.prepare()
        self.assertEqual(audit['status'], 'partial')
        self.plan['sources']['current']['formulas'] = 'calculate'
        _, audit = self.prepare()
        self.assertEqual(audit['status'], 'validated')

        Path('target.xlsx').unlink()
        self.book('target.xlsx', [['机构', '余额', '增量', '增幅'], ['甲'], ['乙']], {'F1': {'formula': 'SUM(B2:B3)'}})
        self.plan['target']['sha256'] = self.digest('target.xlsx')
        candidate, _ = self.prepare()
        self.assertEqual(candidate.cells['Data']['F1']['value'], Decimal(250))

        Path('target.xlsx').unlink()
        self.book('target.xlsx', [['机构', '余额', '增量', '增幅'], ['甲'], ['乙']], {'F1': {'formula': 'UNKNOWN(B2)'}})
        self.plan['target']['sha256'] = self.digest('target.xlsx')
        with self.assertRaisesRegex(WorkflowError, 'preflight refused output. Stop publication') as caught:
            Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
        issue = caught.exception.diagnostics['calculation']['issues'][0]
        self.assertEqual((issue['row'], issue['col']), (0, 5))
        self.assertNotIn('UNKNOWN', json.dumps(caught.exception.diagnostics))
        self.assertNotIn(str(Path.cwd()), json.dumps(caught.exception.diagnostics))
        self.assertFalse(Path('filled.xlsx').exists())

    def test_et_json_sources_partial_and_direct_et_rejected(self):
        cells = {
            'A1': {'type': 'text', 'value': '机构'},
            'B1': {'type': 'text', 'value': '金额'},
            'A2': {'type': 'text', 'value': '甲'},
            'B2': {'type': 'number', 'value': '150'},
            'A3': {'type': 'text', 'value': '乙'},
            'B3': {'type': 'number', 'value': '100'},
        }
        Path('prior_et.json').write_bytes(et_json_fixture(cells))
        self.plan['sources']['prior'].update(path='prior_et.json', sha256=self.digest('prior_et.json'))
        candidate, audit = self.prepare()
        self.assertEqual(candidate.cells['Data']['C2']['value'], Decimal(50))
        self.assertEqual(audit['metrics']['prior']['summary']['input_schema'], 'ooxml_spreadsheet_readonly_v1')

        # Partial ET JSON requires accept_partial=True and declared cell coverage.
        Path('prior_et.json').write_bytes(et_json_fixture(
            cells,
            status='partial',
            schema='biff8_readonly_v1',
            issues=[{'code': 'synthetic_metadata_omission'}],
            coverage={'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False},
        ))
        self.plan['sources']['prior']['sha256'] = self.digest('prior_et.json')
        with self.assertRaisesRegex(WorkflowError, 'Partial ET'):
            self.prepare()
        self.plan['sources']['prior']['accept_partial'] = True
        _, audit = self.prepare()
        self.assertEqual(audit['status'], 'partial')

        # Direct .et/.ett path is refused with guidance to export full JSON first.
        Path('raw.et').write_bytes(b'dummy')
        self.plan['sources']['prior'].update(path='raw.et', sha256=self.digest('raw.et'))
        with self.assertRaisesRegex(WorkflowError, 'et_cli.py run'):
            self.prepare()

    def test_cli_workflow_inspect_and_plan_via_xlsx_cli(self):
        cmd = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run', 'workflow', 'inspect']
        res = subprocess.run(cmd, input=encode({'files': [{'path': 'current.xlsx'}, {'path': 'target.xlsx'}]}),
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data['schema_version'], 'table_workflow_inspection_v1')
        self.assertFalse(data['complete_data_for_computation'])

        plan_cmd = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run', 'workflow', 'plan']
        plan_res = subprocess.run(plan_cmd, input=encode(self.plan), capture_output=True, text=True, timeout=60)
        self.assertEqual(plan_res.returncode, 0, plan_res.stdout + plan_res.stderr)
        self.assertEqual(json.loads(plan_res.stdout)['write_count'], 6)

    def test_bare_filenames_path_safety_and_number_format(self):
        for name in ('./result', 'nested/result', '../result'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Workflow(self.api).apply(self.plan, name + '.xlsx', 'audit.json')
        with self.assertRaisesRegex(ValueError, 'Duplicate JSON'):
            read_request(io.BytesIO(b'{"files":[],"files":[]}'))
        Path('alias.xlsx').symlink_to('current.xlsx')
        with self.assertRaises(ValueError):
            snapshot('alias.xlsx')
        self.plan['target']['columns'][0]['number_format'] = '0.00'
        candidate, audit = self.prepare()
        self.assertEqual(audit['writes'][0]['number_format'], '0.00')
        self.assertEqual(candidate.cells['Data']['B2']['value'], Decimal(200))

    def test_output_budget_retains_core_and_archive_diagnostics(self):
        request = {'files': [{'path': 'current.xlsx'}] * 17}
        result = bounded_result(Workflow(self.api).inspect(request), limit=12000)
        self.assertLessEqual(len(encode(result)), 12000)
        self.assertTrue(result['projection_truncated'])
        diagnostic = {'reason_code': 'archive_target_unavailable', 'message': '归档目标暂不可用。', 'output': 'filled.xlsx'}
        receipt = {
            'schema_version': 'table_workflow_receipt_v1',
            'status': 'validated',
            'verification': 'written_package_and_inputs_passed',
            'output': 'filled.xlsx',
            'audit': 'audit.json',
            'output_written': True,
            'audit_written': True,
            'archive_status': 'failed',
            'archive_diagnostics': [diagnostic],
            'message': 'x' * 6000,
        }
        compact = bounded_result(receipt, limit=3000)
        self.assertLessEqual(len(encode(compact)), 3000)
        self.assertEqual(compact['archive_diagnostics'], [diagnostic])

        no_audit_receipt = {
            'schema_version': 'table_workflow_receipt_v1',
            'status': 'validated',
            'verification': 'written_package_and_inputs_passed',
            'output': 'filled.xlsx',
            'output_written': True,
            'audit_written': False,
            'final_deliverables': ['filled.xlsx'],
            'delivery_batch_status': 'complete',
            'delivery_incomplete': False,
            'cleanup_complete': True,
            'message': 'x' * 6000,
        }
        compact = bounded_result(no_audit_receipt, limit=3000)
        self.assertLessEqual(len(encode(compact)), 3000)
        self.assertIn('read-only plan', compact['next'])
        self.assertNotIn('audit', compact['next'])


if __name__ == '__main__':
    unittest.main()
