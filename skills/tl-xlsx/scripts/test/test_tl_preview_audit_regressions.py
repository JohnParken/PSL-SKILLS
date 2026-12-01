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

    def test_missing_cache_locators_follow_sheet_and_xml_order_including_shared_consumers(self):
        wb = Workbook()
        first = wb.active
        first.title = 'First'
        first['A1'] = '=1+1'
        first['B1'] = '=1+2'
        second = wb.create_sheet('Second')
        for row in range(1, 4):
            second.cell(row, 1, '=1+1')
        wb.save(self.root / 'source.xlsx')
        wb.close()

        with zipfile.ZipFile(self.root / 'source.xlsx') as source, zipfile.ZipFile(self.root / 'input.xlsx', 'w') as out:
            for name in source.namelist():
                data = source.read(name)
                if name in ('xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml'):
                    tree = ET.fromstring(data)
                    if name.endswith('sheet1.xml'):
                        first_missing = tree.find(f".//{NS}c[@r='A1']")
                        first_missing.remove(first_missing.find(NS + 'v'))
                        cached = tree.find(f".//{NS}c[@r='B1']/{NS}v")
                        cached.text = '3'
                    else:
                        cells = {cell.get('r'): cell for cell in tree.findall(f'.//{NS}sheetData/{NS}row/{NS}c')}
                        primary_formula = cells['A1'].find(NS + 'f')
                        primary_formula.set('t', 'shared')
                        primary_formula.set('si', '0')
                        primary_formula.set('ref', 'A1:A3')
                        cells['A1'].find(NS + 'v').text = '2'
                        for ref in ('A2', 'A3'):
                            formula = cells[ref].find(NS + 'f')
                            formula.attrib.clear()
                            formula.set('t', 'shared')
                            formula.set('si', '0')
                            formula.text = None
                            cells[ref].remove(cells[ref].find(NS + 'v'))
                    data = ET.tostring(tree)
                out.writestr(name, data)

        audit = self.invoke('audit-formulas')
        self.assertEqual(audit['missing_cache_count'], 3)
        self.assertEqual(audit['missing_cache_cells'], [
            {'sheet': 'First', 'cell': 'A1'},
            {'sheet': 'Second', 'cell': 'A2'},
            {'sheet': 'Second', 'cell': 'A3'},
        ])
        self.assertEqual(audit['missing_cache_cells_omitted'], 0)

        first_only = self.invoke('audit-formulas', '--sheet', 'First')
        self.assertEqual(first_only['missing_cache_count'], 1)
        self.assertEqual(first_only['missing_cache_cells'], [{'sheet': 'First', 'cell': 'A1'}])
        self.assertEqual(first_only['missing_cache_cells_omitted'], 0)

        second_only = self.invoke('audit-formulas', '--sheet', 'Second')
        self.assertEqual(second_only['missing_cache_count'], 2)
        self.assertEqual(second_only['total_formulas'], 1)
        self.assertEqual(second_only['missing_cache_cells'], [
            {'sheet': 'Second', 'cell': 'A2'},
            {'sheet': 'Second', 'cell': 'A3'},
        ])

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
        self.assertEqual(audit['total_formulas'], 502)
        self.assertEqual(len(audit['missing_cache_cells']), 100)
        self.assertEqual(audit['missing_cache_cells'][0], {'sheet': 'Sheet', 'cell': 'A1'})
        self.assertEqual(audit['missing_cache_cells'][-1], {'sheet': 'Sheet', 'cell': 'A100'})
        self.assertEqual(audit['missing_cache_cells_omitted'], 401)
        self.assertNotIn({'sheet': 'Sheet', 'cell': 'C1'}, audit['missing_cache_cells'])
        self.assertEqual(audit['errors_by_type'], {'#REF!': 500, '#VALUE!': 1})
        for field in ('error', 'warning'):
            self.assertEqual(audit[field + '_count'], 501)
            self.assertEqual(audit[field + 's_omitted'], 1)
            self.assertEqual(len(audit[field + 's']), 500)
