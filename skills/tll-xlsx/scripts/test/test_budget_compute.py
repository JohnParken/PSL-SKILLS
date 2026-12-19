"""CLI regressions for budget regions and formula trust."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.styles import PatternFill

ENTRY = Path(__file__).resolve().parents[1] / 'run_xlsx_task.py'


class BudgetComputeTests(unittest.TestCase):
    """Exercise public CLI behavior on workbooks with explicit saved caches."""

    def invoke(self, folder, *args, expected=0):
        """Check the process status separately from its JSON results."""
        path = Path(folder) / args[1]
        digest = hashlib.sha256(path.read_bytes()).digest()
        proc = subprocess.run([sys.executable, '-I', '-B', str(ENTRY), 'compute', *args],
                              cwd=folder, capture_output=True, timeout=45, check=False)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
        return json.loads(proc.stdout)

    def test_trust_blank_and_unsafe_operands(self):
        """Separate verified blanks from text, conflicts and unknown references."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'book.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.title = '明细'
            sheet['A1'] = 5
            sheet['A2'].fill = PatternFill('solid', fgColor='FFFF00')
            sheet['B1'] = '=SUM(A1:A3)'
            sheet['B2'] = '=SUM(C1:C3)'
            sheet['C1'] = '文本'
            sheet['B3'] = '=SUM(A1:A5)'
            sheet['B4'] = '=SUM(A1:A3)'
            sheet['D1'] = ''
            sheet['D2'] = '=SUM(D1:D1)'
            sheet['D3'] = '=SUM(B1:B1)'
            sheet['D4'] = '=A2+5'
            book.save(path)
            with ZipFile(path) as archive:
                parts = {name: archive.read(name) for name in archive.namelist()}
            key = 'xl/worksheets/sheet1.xml'
            parts[key] = parts[key].replace(b'<f>SUM(A1:A3)</f><v></v>', b'<f>SUM(A1:A3)</f><v>5</v>', 1)
            parts[key] = parts[key].replace(b'<f>SUM(A1:A3)</f><v></v>', b'<f>SUM(A1:A3)</f><v>9</v>', 1)
            parts[key] = parts[key].replace(b'<f>SUM(B1:B1)</f><v></v>', b'<f>SUM(B1:B1)</f><v>5</v>')
            with ZipFile(path, 'w') as archive:
                for name, data in parts.items():
                    archive.writestr(name, data)
            result = self.invoke(folder, '--trust', path.name, '--sheet', '明细', '--range', 'A1:D4', expected=3)
            items = {item['cell']: item for item in result['items']}
            self.assertEqual(items['B1']['level'], 'L1')
            self.assertEqual(items['B1']['calculated_value'], '5')
            self.assertEqual(items['B2']['level'], 'L5')
            self.assertEqual(items['B3']['level'], 'L5')
            self.assertEqual(items['B4']['level'], 'L4')
            self.assertEqual(items['D2']['level'], 'L5')
            self.assertEqual(items['D3']['level'], 'L1')
            self.assertEqual(items['D3']['depth'], 2)
            self.assertEqual(items['D4']['level'], 'L5')

    def test_regions(self):
        """Split independent budgets while preserving ambiguous wide tables."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'book.xlsx'
            book = Workbook()
            sheet = book.active
            headers = ['科目', '2025年决算数', '2026年预算数', '2026年调整预算数']
            sheet.append(headers * 2)
            sheet.append(['工资', 1, 2, 3, '设备', 4, 5, 6])
            sheet.append(['办公', 7, 8, 9, '维修', 10, 11, 12])
            book.save(path)
            result = self.invoke(folder, '--regions', path.name)
            self.assertEqual([r['range'] for r in result['regions']], ['A1:D3', 'E1:H3'])
            self.assertEqual([r['columns'] for r in result['regions']], [headers, headers])
            sheet['E2'] = '工资'
            sheet['E3'] = '办公'
            book.save(path)
            result = self.invoke(folder, '--regions', path.name)
            self.assertEqual([r['range'] for r in result['regions']], ['A1:H3'])
            sheet.delete_rows(1, 3)
            sheet.append(['科目', '金额', '金额', '金额'])
            sheet.append(['工资', 1, 2, 3])
            sheet.append(['办公', 4, 5, 6])
            book.save(path)
            result = self.invoke(folder, '--regions', path.name)
            self.assertEqual([r['range'] for r in result['regions']], ['A1:D3'])


if __name__ == '__main__':
    unittest.main()
