# SPDX-License-Identifier: MIT
"""Exercise the public runner with a mocked ET provider and real native workbooks."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / 'test')]
from task_directory import TaskDirectory
import run_xlsx_task
import xlsx_et_edit


class EditTests(unittest.TestCase):
    """No file may be published until both input snapshots and the mapping pass."""

    def setUp(self):
        directory = TaskDirectory()
        self.addCleanup(directory.cleanup)
        Path('input.ett').write_bytes(b'et snapshot')
        self.cells = {'A1': {'type': 'text', 'value': '编号'}, 'B1': {'type': 'text', 'value': '金额'},
                      'A2': {'type': 'text', 'value': '001'}, 'B2': {'type': 'number', 'value': '0'},
                      'A3': {'type': 'text', 'value': '002'}, 'B3': {'type': 'number', 'value': '12.5'}}
        self.plan = {'sheet': '来源', 'target': '台账', 'key': '编号', 'target_key': '代码', 'columns': {'金额': '余额'}}
        self.args = ['--from-et-edit', 'input.ett', '--edit', 'template.xlsx', '--output', 'out.xlsx']
        self.archive = Path('output/edit/out.xlsx')
        self.template([['002', None, '保留'], ['001']])

    def template(self, rows):
        book = Workbook()
        book.active.title = '台账'
        book.active.append(['代码', '余额', '备注'])
        for row in rows:
            book.active.append(row)
        book.create_sheet('保留')['A1'] = '不变'
        book.save('template.xlsx')
        book.close()
        self.original = Path('template.xlsx').read_bytes()

    def invoke(self, *flags, code=0, plan=None, args=None, hosted=True):
        source = {'schema_version': 'biff8_readonly_v1', 'status': 'ok', 'partial': False,
                  'date_system': '1900', 'biff_parsed': True, 'cell_count': len(self.cells),
                  'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False,
                  'sheets': [{'name': '来源', 'cells': self.cells}]}
        argv = ['runner', '--ai-notice-cell', '台账', 'D1', *(args or self.args), *flags]
        output = StringIO()
        with TextIOWrapper(BytesIO(json.dumps(plan if plan is not None else self.plan).encode())) as stream, patch.dict(os.environ):
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            if hosted:
                os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'edit'}]})
            with patch.object(sys, 'stdin', stream), patch.object(sys, 'argv', argv), redirect_stdout(output), \
                    patch('xlsx_et_batch._extract', return_value=json.dumps(source).encode()):
                status = run_xlsx_task.main()
        self.assertEqual(status, code, output.getvalue())
        self.assertEqual(Path('template.xlsx').read_bytes(), self.original)
        self.assertFalse(list(Path('.').glob('*.json')))
        if code == 1 and '--continue-edit' not in argv:
            self.assertFalse(Path('out.xlsx').exists())
            self.assertFalse(self.archive.exists())
        return json.loads(output.getvalue())

    def values(self):
        self.assertEqual(Path('out.xlsx').read_bytes(), self.archive.read_bytes())
        book = load_workbook(BytesIO(self.archive.read_bytes()))
        try:
            self.assertEqual(book['保留']['A1'].value, '不变')
            return list(book['台账'].values)[1:]
        finally:
            book.close()

    def test_reordered_text_keys_zero_and_archive(self):
        receipt = self.invoke('--require-data', '--min-data-rows', '2')
        self.assertTrue(receipt['delivery_complete'])
        self.assertTrue(receipt['format_preservation']['verified'])
        self.assertEqual(receipt['content_summary']['matched_rows'], 2)
        self.assertEqual(self.values(), [('002', 12.5, '保留', None), ('001', 0, None, None)])

    def test_empty_or_conflicting_values(self):
        self.template([['001', 90], ['002', 80]])
        self.assertEqual(self.invoke(code=1)['reason_code'], 'target_not_blank')
        self.plan['overwrite'] = 'replace_values'
        missing = self.cells.pop('B3')
        self.assertEqual(self.invoke(code=1)['reason_code'], 'missing_source_value')
        self.cells['B3'] = missing
        self.assertEqual(self.invoke()['content_summary']['updated_cells'], 2)
        self.assertEqual(self.values()[0][1], 0)

    def test_missing_source_policies_preserve_target_and_default(self):
        self.cells.pop('B3')
        self.assertEqual(self.invoke(code=1)['reason_code'], 'missing_source_value')
        self.plan['on_missing_source'] = 'keep_blank'
        receipt = self.invoke()
        self.assertEqual(receipt['content_summary']['missing_source_cells'], 1)
        self.assertEqual(self.values()[0][1], None)

    def test_missing_source_keep_blank_refuses_existing_value_and_skip_preserves_it(self):
        self.cells.pop('B3')
        self.template([['002', 80], ['001']])
        self.plan['on_missing_source'] = 'keep_blank'
        self.assertEqual(self.invoke(code=1)['reason_code'], 'target_not_blank')
        self.plan['on_missing_source'] = 'skip'
        self.assertEqual(self.invoke()['content_summary']['missing_source_cells'], 1)
        self.assertEqual(self.values()[0][1], 80)

    def test_missing_formula_cache_is_not_treated_as_blank(self):
        self.cells['B3'] = {'type': 'blank', 'value': None, 'formula': {'text': '1+1'}, 'cache_status': 'missing'}
        self.plan['on_missing_source'] = 'skip'
        self.assertEqual(self.invoke(code=1)['status'], 'failed')

    def test_unmatched_duplicate_formula_and_minimum(self):
        self.template([['001', '=1+2'], ['002']])
        self.plan['overwrite'] = 'replace_values'
        self.assertEqual(self.invoke(code=1)['reason_code'], 'protected_formula')
        self.template([['001'], ['001']])
        self.assertEqual(self.invoke(code=1)['reason_code'], 'duplicate_key')
        self.template([[1], [2]])
        self.assertEqual(self.invoke(code=1)['reason_code'], 'no_matching_rows')
        self.template([['002'], ['003', 88]])
        self.assertEqual(self.invoke(code=1)['reason_code'], 'unmatched_target_rows')
        self.plan['unmatched'] = 'keep'
        self.assertEqual(self.invoke('--min-data-rows', '2', code=1)['reason_code'], 'insufficient_data_rows')
        self.assertEqual(self.invoke()['content_summary']['unmatched_target_rows'], 1)
        self.assertEqual(self.values()[1][1], 88)

    def test_header_only_continue_and_conflict(self):
        self.template([])
        self.assertEqual(self.invoke(code=1)['reason_code'], 'no_matching_rows')
        first = self.invoke('--allow-empty-data', args=['--create', 'out.xlsx'],
                            plan={'sheets': [{'name': '台账', 'rows': [['代码', '余额']]}]})
        self.assertTrue(first['task_complete'])
        self.assertFalse(first['requires_continuation'])
        args = ['--from-et-edit', 'input.ett', '--continue-edit', 'out.xlsx', first['sha256']]
        self.plan['mode'] = 'fill_rows'
        second = self.invoke(args=args)
        self.assertTrue(second['archive_verified'])
        self.assertEqual(second['content_summary']['output_data_rows'], 2)
        saved = self.archive.read_bytes()
        self.invoke(args=args, code=1)
        args[-1] = second['sha256']
        self.assertEqual(self.invoke(args=args, code=1)['reason_code'], 'template_not_empty')
        self.assertEqual(self.archive.read_bytes(), saved)
        self.assertEqual(Path('out.xlsx').read_bytes(), saved)

    def test_draft_and_recover_mapping_without_mutation(self):
        draft = {'sheets': [{'name': '台账', 'rows': [['代码', '余额']]}]}
        first = self.invoke('--header-draft', args=['--create', 'out.xlsx'], plan=draft)
        self.assertTrue(first['requires_continuation'])
        self.assertFalse(first['task_complete'])
        self.assertEqual(first['content_status'], 'header_only')
        self.assertIn('--from-et-edit', first['next_action'])
        saved = self.archive.read_bytes()
        args = ['--continue-edit', 'out.xlsx', first['sha256']]
        mapping = dict(self.plan, mode='fill_rows')
        for payload, reason in [(mapping, 'et_edit_source_required'), ({'arguments': [], 'configs': {}}, 'edit_patch_required')]:
            failure = self.invoke(args=args, plan=payload, code=1)
            self.assertEqual(failure['reason_code'], reason)
            self.assertFalse(failure['output_written'])
            self.assertFalse(failure['archive_attempted'])
            self.assertEqual(self.archive.read_bytes(), saved)
            self.assertEqual(Path('out.xlsx').read_bytes(), saved)
        final = self.invoke(args=['--from-et-edit', 'input.ett', *args], plan=mapping)
        self.assertTrue(final['task_complete'])
        self.assertFalse(final['requires_continuation'])
        self.assertEqual(final['content_summary']['output_data_rows'], 2)
        self.assertEqual(self.archive.read_bytes(), Path('out.xlsx').read_bytes())

    def test_draft_rejects_incompatible_flags(self):
        self.invoke('--header-draft', code=1)
        self.invoke('--header-draft', '--require-data', args=['--create', 'out.xlsx'], code=1)

    def test_snapshot_and_plan_rejection(self):
        for flags in (['--allow-clear'], ['--allow-empty-data'], ['--expected-sha256', '0' * 64], ['--legacy-exit'], ['--header-rows', '0']):
            self.invoke(*flags, code=1)
        for fields in ({'template_sha256': 'bad'}, {'columns': {'金额': '代码'}}, {'unknown': 1}, {'columns': {}}, {'target': 'missing'}):
            self.invoke(plan={**self.plan, **fields}, code=1)
        self.cells['A3']['value'] = '001'
        self.assertEqual(self.invoke(code=1)['reason_code'], 'duplicate_key')

    def test_changed_input_stops_before_publication(self):
        original = xlsx_et_edit.snapshot
        def changed(name):
            if name == 'input.ett':
                Path(name).write_bytes(b'new snapshot')
            return original(name)
        with patch.object(xlsx_et_edit, 'snapshot', changed):
            self.assertEqual(self.invoke(code=1)['reason_code'], 'input_changed')

    def test_unavailable_archive_preserves_primary(self):
        result = self.invoke(code=4, hosted=False)
        self.assertTrue(result['output_written'])
        self.assertFalse(result['delivery_complete'])
        self.assertTrue(Path('out.xlsx').exists())
        self.assertFalse(self.archive.exists())
