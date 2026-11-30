"""Exercise truncation and audit counts through the public CLI."""
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

from openpyxl import Workbook

CLI = Path(__file__).resolve().parents[1] / 'stdlib_xlsx.py'
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


class PreviewAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def invoke(self, operation, *args, expected=0):
        proc = subprocess.run([sys.executable, '-I', '-B', str(CLI), operation, 'input.xlsx', *args],
                              capture_output=True, text=True, cwd=self.root, check=False)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_default_preview_marks_both_omitted_axes(self):
        wb = Workbook()
        wb.active['A1'] = 1
        wb.active.cell(11, 65, 'outside')
        wb.save(self.root / 'input.xlsx')
        wb.close()
        page = self.invoke('preview')
        self.assertEqual(page['window'], 'A1:BL10')
        self.assertTrue(page['truncated_rows'])
        self.assertTrue(page['truncated_columns'])
        page = self.invoke('preview', '--range', 'A1:BL10')
        self.assertFalse(page['truncated_rows'])
        self.assertFalse(page['truncated_columns'])

    def test_documented_read_budgets_and_full_schema(self):
        reference = (CLI.parents[1] / 'references/bounded-reading.md').read_text(encoding='utf-8')
        budget_line = next(line for line in reference.splitlines() if '预算与辅助模式' in line)
        options = re.findall(r'`(--[a-z-]+)`（([0-9]+)(?:\.\.| 至 )([0-9]+)，默认 ([0-9]+)）', budget_line)
        self.assertEqual(len(options), 2)
        wb = Workbook()
        wb.active['A1'] = 'ok'
        wb.save(self.root / 'input.xlsx')
        wb.close()
        for flag, minimum, maximum, default in options:
            self.assertEqual(self.invoke('read', flag, default)['mode'], 'content_page')
            self.assertEqual(self.invoke('read', flag, maximum)['mode'], 'content_page')
            invalid = self.invoke('read', flag, str(int(minimum) - 1), expected=1)
            self.assertIn(minimum, invalid['message'])
            self.assertIn(flag.lstrip('-'), invalid['message'])
        full = self.invoke('read', '--all-content')
        self.assertIn('返回 `' + full['schema_version'] + '`', budget_line)

    def test_cache_semantics_and_totals_beyond_detail_limit(self):
        wb = Workbook()
        ws = wb.active
        for row in range(1, 502):
            ws.cell(row, 1, '=UnknownName')
            ws.cell(row, 2, '#VALUE!' if row == 501 else '#REF!')
        ws['C1'] = '=""'
        wb.save(self.root / 'source.xlsx')
        wb.close()
        with zipfile.ZipFile(self.root / 'source.xlsx') as source, zipfile.ZipFile(self.root / 'input.xlsx', 'w') as out:
            for name in source.namelist():
                data = source.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    tree = ET.fromstring(data)
                    tree.find(f".//{NS}c[@r='C1']").set('t', 'str')
                    cell = tree.find(f".//{NS}c[@r='A1']")
                    cell.remove(cell.find(NS + 'v'))
                    data = ET.tostring(tree)
                out.writestr(name, data)
        audit = self.invoke('audit-formulas', expected=1)
        self.assertEqual(audit['missing_cache_count'], 501)
        self.assertEqual(audit['errors_by_type'], {'#REF!': 500, '#VALUE!': 1})
        for field in ('error', 'warning'):
            self.assertEqual(audit[field + '_count'], 501)
            self.assertEqual(audit[field + 's_omitted'], 1)
            self.assertEqual(len(audit[field + 's']), 500)
