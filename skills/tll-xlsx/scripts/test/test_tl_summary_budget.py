# SPDX-License-Identifier: MIT
"""Summary inventory stays small and does not lose sheet discovery."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

# Isolated direct execution does not add the script directory to sys.path.
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from task_directory import TaskDirectory

CLI = Path(__file__).resolve().parents[1] / 'xlsx_cli.py'


class SummaryBudgetTests(unittest.TestCase):

    def run_read(self, *args, statuses=(0, 3)):
        proc = subprocess.run(
            [sys.executable, '-I', '-B', str(CLI), 'run', 'read', 'summary.xlsx', *args],
            capture_output=True, timeout=30, check=False,
        )
        self.assertIn(proc.returncode, statuses, proc.stdout.decode() + proc.stderr.decode())
        return json.loads(proc.stdout), len(proc.stdout)

    def test_preview_rows_argument_error_includes_lawful_summary_example(self):
        with TaskDirectory():
            Workbook().save('summary.xlsx')
            proc = subprocess.run(
                [sys.executable, '-I', '-B', str(CLI), 'run', 'read', 'summary.xlsx',
                 '--preview-rows', '5'],
                capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout, '')
            self.assertIn('--preview-rows requires --summary and a row count in 1..5', proc.stderr)
            self.assertIn('read input.xlsx --summary --preview-rows 5', proc.stderr)

    def test_compact_summary_omits_name_records_preserving_sheet_geometry(self):
        with TaskDirectory():
            book = Workbook()
            book.active.title = '经营概况'
            book.active['B7'] = 'VALUE_NOT_IN_SUMMARY'
            for i in range(600):
                book.defined_names.append(DefinedName(f'Name_{i:03d}', attr_text='#REF!'))
            book.save('summary.xlsx')
            page, size = self.run_read('--summary')
            self.assertLess(size, 4096)
            self.assertEqual(page['defined_name_count'], 600)
            self.assertNotIn('defined_names', page)
            self.assertNotIn('issues', page)
            self.assertNotIn('VALUE_NOT_IN_SUMMARY', json.dumps(page))
            self.assertFalse(page['has_more'])
            self.assertIsNone(page['next_arguments'])
            self.assertEqual(page['sheets'][0]['name'], '经营概况')
            self.assertEqual(page['sheets'][0]['max_row'], 7)
            self.assertEqual(page['sheets'][0]['max_column'], 2)

    def test_first_visible_sheet_preview_is_bounded_and_never_claims_full_data(self):
        with TaskDirectory():
            book = Workbook()
            book.active.title = 'Private'
            book.active.sheet_state = 'hidden'
            book.active['A1'] = 'hidden-sheet-marker'
            ws = book.create_sheet('Public')
            ws['A1'] = '标题' * 200
            ws['B1'] = '=1+2'
            ws['I1'] = 'outside-column'
            ws['A6'] = 'outside-row'
            for row in range(2, 6):
                for col in range(1, 9):
                    ws.cell(row, col, '复杂字段' * 100)
            book.save('summary.xlsx')
            for mode in ((), ('--streaming',)):
                with self.subTest(mode=mode):
                    default, _ = self.run_read('--summary', *mode)
                    page, size = self.run_read('--summary', '--preview-rows', '5', *mode)
                    self.assertLessEqual(size, 4096)
                    self.assertEqual(page['sheets'], default['sheets'])
                    self.assertEqual(default['coverage'], 'overview_only_no_cell_values')
                    self.assertNotIn('preview', default)
                    self.assertEqual(page['coverage'], 'overview_with_top_left_sample')
                    preview = page['preview']
                    self.assertEqual((preview['sheet'], preview['range']), ('Public', 'A1:H5'))
                    self.assertGreater(preview['omitted_cells'], 0)
                    cells = {item['cell']: item for item in preview['cells']}
                    self.assertEqual(len(cells['A1']['value']), 80)
                    self.assertTrue(cells['A1']['value_truncated'])
                    self.assertEqual(cells['B1']['formula_cache_status'], 'missing')
                    self.assertIsNone(cells['B1']['value'])
                    self.assertNotIn('outside-column', json.dumps(page))
                    self.assertNotIn('outside-row', json.dumps(page))
                    self.assertNotIn('hidden-sheet-marker', json.dumps(page))
                    tight, size = self.run_read('--summary', '--sheet=Public', '--preview-rows', '5',
                                                '--max-output-bytes', '650', *mode)
                    self.assertLessEqual(size, 650)
                    self.assertEqual(tight['sheets'], [sheet for sheet in default['sheets'] if sheet['name'] == 'Public'])
                    self.assertNotIn('preview', tight)
                    self.assertEqual(tight['preview_status'], 'omitted_budget')
            rejected, _ = self.run_read('--summary', '--preview-rows', '1', '--visible-only', '--streaming', statuses=(1,))
            self.assertIn('do not support --visible-only', rejected['message'])

    def test_many_non_ascii_sheet_names_roundtrip_both_reader_modes(self):
        with TaskDirectory():
            names = [f'机构年度报表_{n:03d}_' + '分支合计' * 4 for n in range(100)]
            book = Workbook()
            book.remove(book.active)
            for name in names:
                ws = book.create_sheet(name)
                ws.append(['first-row sample'])
            book.save('summary.xlsx')
            for mode in ((), ('--streaming',)):
                with self.subTest(mode=mode):
                    options = ['--summary', '--max-output-bytes', '2400', '--preview-rows', '2', *mode]
                    received = []
                    first = None
                    for _ in names:
                        page, size = self.run_read(*options)
                        self.assertLessEqual(size, 2400)
                        self.assertNotIn('next_cursor', page)
                        self.assertEqual(page['sheet_start'], len(received))
                        if received:
                            self.assertNotIn('preview', page)
                            self.assertNotIn('preview_status', page)
                        self.assertEqual(page['sheet_count'], len(names))
                        received.extend(sheet['name'] for sheet in page['sheets'])
                        if first is None:
                            first = page['next_arguments']
                        if not page['has_more']:
                            self.assertIsNone(page['next_arguments'])
                            break
                        options = page['next_arguments']
                    self.assertEqual(received, names)
                    self.assertIsNotNone(first)
                    self.assertIn('--preview-rows', first)
                    modified = [*first]
                    modified[modified.index('--preview-rows') + 1] = '3'
                    stale, _ = self.run_read(*modified, statuses=(1,))
                    self.assertEqual(stale['error_code'], 'output_view_error')
                    stale, _ = self.run_read(*first, '--sheet=' + names[0], statuses=(1,))
                    self.assertEqual(stale['error_code'], 'output_view_error')


if __name__ == '__main__':
    unittest.main()
