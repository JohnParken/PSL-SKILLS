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

    def test_compact_summary_omits_name_records_preserving_sheet_geometry(self):
        with TaskDirectory():
            book = Workbook()
            book.active.title = '经营概况'
            book.active['B7'] = 'VALUE_NOT_IN_SUMMARY'
            for i in range(600):
                book.defined_names.add(DefinedName(f'Name_{i:03d}', attr_text='#REF!'))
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

    def test_many_non_ascii_sheet_names_roundtrip_both_reader_modes(self):
        with TaskDirectory():
            names = [f'机构年度报表_{n:03d}_' + '分支合计' * 4 for n in range(100)]
            book = Workbook()
            book.remove(book.active)
            for name in names:
                ws = book.create_sheet(name)
                ws.append(['not returned'])
            book.save('summary.xlsx')
            for mode in ((), ('--streaming',)):
                with self.subTest(mode=mode):
                    options = ['--summary', '--max-output-bytes', '2400', *mode]
                    received = []
                    first = None
                    for _ in names:
                        page, size = self.run_read(*options)
                        self.assertLessEqual(size, 2400)
                        self.assertNotIn('next_cursor', page)
                        self.assertEqual(page['sheet_start'], len(received))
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
                    stale, _ = self.run_read(*first, '--sheet=' + names[0], statuses=(1,))
                    self.assertEqual(stale['error_code'], 'output_view_error')


if __name__ == '__main__':
    unittest.main()
