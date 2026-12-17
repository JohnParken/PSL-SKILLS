"""End-to-end release checks using the public runner and independent XLSX readback."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from openpyxl import Workbook, load_workbook

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS / 'test'))
from task_directory import TaskDirectory


def table(rows, start='A1'):
    return {'sheets': [{'name': '明细', 'rows': rows, 'start_cell': start}]}


def values(path):
    with Path(path).open('rb') as stream, closing(load_workbook(stream, read_only=True, data_only=True)) as book:
        return list(book['明细'].values)


class ContentTests(unittest.TestCase):
    """Refusing a write must leave both the source and previous archive untouched."""

    def setUp(self):
        directory = TaskDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path('output/guard')
        self.rows = [['编号', '金额'], ['001', 10], ['002', 20]]
        book = Workbook()
        book.active.title = '明细'
        for row in self.rows:
            book.active.append(row)
        book.save('source.xlsx')
        book.close()
        self.original = Path('source.xlsx').read_bytes()

    def invoke(self, spec, *args, code=0):
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'guard'}]}))
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice', *args],
                                env=env, input=json.dumps(spec), text=True, capture_output=True, timeout=30, check=False)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(Path('source.xlsx').read_bytes(), self.original)
        return json.loads(result.stdout)

    def test_rejects_empty_or_header_only_creation_before_publication(self):
        for rows in ([], self.rows[:1], [['标题'], *self.rows[:1]], [*self.rows[:1], [' ', None]]):
            receipt = self.invoke(table(rows), '--create', 'bad.xlsx', code=1)
            self.assertFalse(receipt['business_content_verified'])
            self.assertFalse(receipt['archive_attempted'])
            self.assertFalse(Path('bad.xlsx').exists())
            self.assertFalse((self.archive / 'bad.xlsx').exists())

    def test_authorized_header_then_fill_and_protect_continuation(self):
        first = self.invoke(table(self.rows[:1]), '--create', 'form.xlsx', '--allow-empty-data')
        self.assertTrue(first['content_summary']['header_only'])
        second = self.invoke(table(self.rows[1:], 'A2'), '--continue-edit', 'form.xlsx', first['sha256'], '--min-data-rows', '2')
        self.assertEqual(second['content_summary']['output_data_rows'], 2)
        self.assertEqual(second['content_summary']['added_cells'], 4)
        self.assertEqual(values(self.archive / 'form.xlsx'), list(map(tuple, self.rows)))
        for spec in (table([], 'A2'), table([[None, None], [None, None]], 'A2')):
            failure = self.invoke(spec, '--continue-edit', 'form.xlsx', second['sha256'], code=1)
            self.assertIn(failure['reason_code'], ('empty_patch', 'unapproved_clear'))
            self.assertFalse(failure['delivery_complete'])
            for name in (Path('form.xlsx'), self.archive / 'form.xlsx'):
                self.assertEqual(hashlib.sha256(name.read_bytes()).hexdigest(), second['sha256'])

    def test_prior_rows_and_blank_semantics(self):
        first = self.invoke(table(self.rows), '--create', 'retained.xlsx')
        args = ('--continue-edit', 'retained.xlsx', first['sha256'])
        receipt = self.invoke(table([[None, None]], 'A3'), *args, '--allow-clear', code=1)
        self.assertEqual(receipt['reason_code'], 'lost_business_rows')
        for name in (Path('retained.xlsx'), self.archive / 'retained.xlsx'):
            self.assertEqual(hashlib.sha256(name.read_bytes()).hexdigest(), first['sha256'])
        self.invoke(table([['状态'], [''], ['已报']], 'C1'), *args, '--expected-data-rows', '2')
        self.assertEqual(values('retained.xlsx')[1:], [('001', 10, None), ('002', 20, '已报')])
        self.assertEqual(Path('retained.xlsx').read_bytes(), (self.archive / 'retained.xlsx').read_bytes())

    def test_clear_only_by_explicit_authorization(self):
        spec = table([[None], [None]], 'B2')
        for args in ([], ['--allow-empty-data']):
            failure = self.invoke(spec, '--edit', 'source.xlsx', '--output', 'copy.xlsx', *args, code=1)
            self.assertEqual(failure['content_summary']['cleared_cells'], 2)
            self.assertFalse(Path('copy.xlsx').exists())
        result = self.invoke(spec, '--edit', 'source.xlsx', '--output', 'copy.xlsx', '--allow-clear')
        self.assertEqual(result['content_summary']['cleared_cells'], 2)
        self.assertEqual(result['content_summary']['nonempty_writes'], 0)
        self.assertEqual(values('copy.xlsx')[1:], [('001', None), ('002', None)])

    def test_false_zero_and_text_ids_are_real_values(self):
        receipt = self.invoke(table([[0], [False]], 'B2'), '--edit', 'source.xlsx', '--output', 'copy.xlsx', '--require-data')
        self.assertEqual(receipt['content_summary']['updated_cells'], 2)
        self.assertEqual(values('copy.xlsx')[1:], [('001', 0), ('002', False)])
        self.assertTrue(receipt['archive_verified'])

    def test_limits_exclude_notice_and_multiple_header_rows(self):
        for options in (['--header-rows', '3'], ['--min-data-rows', '3'], ['--allow-empty-data', '--require-data']):
            self.invoke(table(self.rows), '--create', 'bad.xlsx', *options, code=1)
            self.assertFalse(Path('bad.xlsx').exists())
        good = self.invoke(table([['金额'], [0]]), '--create', 'good.xlsx', '--require-data')
        self.assertEqual(good['content_summary']['nonempty_business_cells'], 1)

    def test_no_cells_and_legacy_exit_cannot_bypass(self):
        receipt = self.invoke({'sheets': [{'name': '明细', 'cells': {}}]}, '--edit', 'source.xlsx', '--output', 'copy.xlsx', '--legacy-exit', code=1)
        self.assertEqual(receipt['reason_code'], 'empty_patch')
        self.assertFalse(Path('copy.xlsx').exists())
