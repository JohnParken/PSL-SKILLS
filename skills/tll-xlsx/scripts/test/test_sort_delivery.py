"""Independent CLI integration coverage for XLSX row sorting and delivery."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import openpyxl
from openpyxl.styles import PatternFill


SCRIPTS = Path(__file__).resolve().parents[1]
ENTRY = SCRIPTS / 'run_xlsx_task.py'
QUESTION_ID = 'sort-integration'
AI_NOTICE = '本内容由AI生成，仅供参考。'
SOURCE_ROWS = (
    ('A-02', 20, '中'),
    ('A-01', 20, '中'),
    ('B-01', 30, '高'),
    ('C-00', None, '低'),
)
SOURCE_AMOUNTS = {record[0]: record[1] for record in SOURCE_ROWS}


class SortDeliveryTests(unittest.TestCase):
    """Exercise sorting through the public runner in isolated task directories."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='tll-xlsx-sort-'))
        self.addCleanup(shutil.rmtree, self.root)
        self.env = os.environ.copy()
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': QUESTION_ID}]})

    def make_workbook(self, filename='input.xlsx', *, change=None, title_row=False):
        """Create a workbook whose styled rows can be identified after sorting."""
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '明细'
        if title_row:
            sheet.append(['销售明细'])
        sheet.append(['编号', '金额', '类别', '金额倍数'])
        first_data_row = 3 if title_row else 2
        row_metadata = self.add_detail_rows(sheet, first_data_row)
        total_row = first_data_row + len(SOURCE_ROWS)
        sheet.cell(total_row, 1, '总计')
        sheet.cell(total_row, 2, f'=SUM(B{first_data_row}:B{total_row - 1})')
        sheet.row_dimensions[total_row].height = 32
        for cell in sheet[total_row][:4]:
            cell.fill = PatternFill(fill_type='solid', fgColor='FFFFFF00')
        other = book.create_sheet('参数')
        other['A1'] = '保留'
        other['B1'] = 99
        other['C1'] = '=B1+1'
        other['C1'].number_format = '0'
        if change:
            change(sheet)
        path = self.root / filename
        book.save(path)
        book.close()
        return path, row_metadata, first_data_row, total_row

    @staticmethod
    def add_detail_rows(sheet, first_row):
        """Add identifiable styles, formulas and heights to each source row."""
        row_metadata = {}
        for offset, record in enumerate(SOURCE_ROWS):
            identifier, amount, category = record
            row = first_row + offset
            sheet.cell(row, 1, identifier)
            sheet.cell(row, 2, amount)
            sheet.cell(row, 3, category)
            sheet.cell(row, 4, f'=B{row}*2')
            fill = PatternFill(fill_type='solid', fgColor=f'FF{offset + 1:06X}')
            for cell in sheet[row][:4]:
                cell.fill = fill
            sheet.cell(row, 2).number_format = '#,##0.00'
            sheet.row_dimensions[row].height = 21 + offset
            row_metadata[identifier] = (fill.fgColor.rgb, sheet.row_dimensions[row].height)
        return row_metadata

    def run_sort(self, input_name, output_name, payload):
        """Call the installed public entrypoint and return its process result."""
        return subprocess.run(
            [sys.executable, '-I', '-B', str(ENTRY), '--ai-notice', '--sort',
             input_name, '--output', output_name],
            cwd=self.root,
            env=self.env,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def receipt(self, process):
        """Parse the runner's machine-readable stdout without importing internals."""
        try:
            return json.loads(process.stdout)
        except json.JSONDecodeError as exc:
            return self.fail(f'CLI did not return a JSON receipt: {exc}; stderr={process.stderr!r}')

    @staticmethod
    def digest(path):
        """Hash a source or delivery workbook for byte-level protection checks."""
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def assert_delivered(self, process, output_name, expected_rows):
        """Check the write receipt and independent automatic archive copy."""
        receipt = self.receipt(process)
        self.assertEqual(process.returncode, 0, receipt)
        self.assertTrue(receipt['business_content_verified'], receipt)
        self.assertEqual(receipt['content_summary']['output_data_rows'], expected_rows, receipt)
        self.assertTrue(receipt['delivery_complete'], receipt)
        self.assertEqual(receipt['archive_status'], 'success', receipt)
        self.assertTrue(receipt['archive_verified'], receipt)
        self.assertTrue(receipt['cleanup_complete'], receipt)
        self.assertTrue((self.root / output_name).is_file())
        archive = self.root / 'output' / QUESTION_ID / output_name
        self.assertTrue(archive.is_file(), receipt)
        self.assertEqual(archive.read_bytes(), (self.root / output_name).read_bytes())
        return receipt

    def assert_rejected_without_publication(self, input_name, output_name, payload):
        """Require a failed sort to preserve its source and publish no output."""
        source = self.root / input_name
        source_digest = self.digest(source)
        process = self.run_sort(input_name, output_name, payload)
        self.assertNotEqual(process.returncode, 0, process.stdout)
        self.assertEqual(self.digest(source), source_digest)
        self.assertFalse((self.root / output_name).exists())
        self.assertFalse((self.root / 'output' / QUESTION_ID / output_name).exists())

    def assert_sorted_detail(self, sheet, calculated, identifiers, metadata):
        """Compare complete record order, row styling and translated formulas."""
        for offset, identifier in enumerate(identifiers):
            row = 2 + offset
            style, height = metadata[identifier]
            self.assertEqual(sheet.cell(row, 1).value, identifier)
            self.assertEqual(sheet.cell(row, 1).fill.fgColor.rgb, style)
            self.assertEqual(sheet.row_dimensions[row].height, height)
            self.assertEqual(sheet.cell(row, 4).value, f'=B{row}*2')
            amount = SOURCE_AMOUNTS[identifier]
            self.assertEqual(calculated.cell(row, 4).value, 0 if amount is None else amount * 2)

    def test_multikey_sort_keeps_whole_rows_formulas_totals_and_archive(self):
        """Sort all table columns while preserving formulas, totals, styles and delivery."""
        source, row_metadata, _, total_row = self.make_workbook()
        source_digest = self.digest(source)
        payload = {
            'sheet': '明细',
            'range': 'A1:D6',
            'sort': [
                {'header': '金额', 'descending': True, 'blanks': 'last'},
                {'column': 'A'},
            ],
        }
        process = self.run_sort('input.xlsx', 'sorted.xlsx', payload)
        receipt = self.assert_delivered(process, 'sorted.xlsx', 4)
        self.assertEqual(self.digest(source), source_digest)
        self.assertTrue(receipt['output_written'], receipt)
        self.assertEqual(receipt['ai_notice']['status'], 'applied', receipt)

        book = openpyxl.load_workbook(self.root / 'sorted.xlsx', data_only=False)
        values = openpyxl.load_workbook(self.root / 'sorted.xlsx', data_only=True)
        self.addCleanup(book.close)
        self.addCleanup(values.close)
        sheet = book['明细']
        calculated = values['明细']
        expected_ids = ['B-01', 'A-01', 'A-02', 'C-00']
        self.assert_sorted_detail(sheet, calculated, expected_ids, row_metadata)
        self.assertEqual(sheet.cell(total_row, 1).value, '总计')
        self.assertEqual(sheet.cell(total_row, 2).value, '=SUM(B2:B5)')
        self.assertEqual(calculated.cell(total_row, 2).value, 70)
        self.assertEqual(sheet['B2'].number_format, '#,##0.00')
        self.assertEqual(book['参数']['A1'].value, '保留')
        self.assertEqual(book['参数']['B1'].value, 99)
        self.assertEqual(book['参数']['C1'].value, '=B1+1')
        self.assertEqual(book['AI生成声明']['A1'].value, AI_NOTICE)

    def test_blank_position_and_custom_order_are_explicit_and_stable(self):
        """Honor both blank positions and exact custom order without disturbing ties."""
        self.make_workbook()
        for position, expected in (
            ('first', ['C-00', 'B-01', 'A-02', 'A-01']),
            ('last', ['B-01', 'A-02', 'A-01', 'C-00']),
        ):
            output_name = f'blank-{position}.xlsx'
            payload = {
                'sheet': '明细',
                'range': 'A1:D5',
                'sort': [{'header': '金额', 'descending': True, 'blanks': position}],
            }
            process = self.run_sort('input.xlsx', output_name, payload)
            self.assert_delivered(process, output_name, 4)
            book = openpyxl.load_workbook(self.root / output_name, read_only=True, data_only=True)
            self.addCleanup(book.close)
            self.assertEqual([book['明细'].cell(row, 1).value for row in range(2, 6)], expected)

        ordered_name = 'custom-order.xlsx'
        ordered = self.run_sort('input.xlsx', ordered_name, {
            'sheet': '明细',
            'range': 'A1:D5',
            'sort': [{'header': '类别', 'custom_order': ['高', '中', '低']}],
        })
        self.assert_delivered(ordered, ordered_name, 4)
        book = openpyxl.load_workbook(self.root / ordered_name, read_only=True, data_only=True)
        self.addCleanup(book.close)
        self.assertEqual([book['明细'].cell(row, 1).value for row in range(2, 6)],
                         ['B-01', 'A-02', 'A-01', 'C-00'])

    def test_header_rows_override_keeps_two_header_rows_and_trailing_total(self):
        """Use the declared header count when sorting a titled table."""
        self.make_workbook(title_row=True)
        process = self.run_sort('input.xlsx', 'two-headers.xlsx', {
            'sheet': '明细',
            'range': 'A1:D7',
            'header_rows': 2,
            'sort': [{'header': '金额', 'descending': True}],
        })
        self.assert_delivered(process, 'two-headers.xlsx', 4)
        book = openpyxl.load_workbook(self.root / 'two-headers.xlsx', data_only=True)
        self.addCleanup(book.close)
        sheet = book['明细']
        self.assertEqual(sheet['A1'].value, '销售明细')
        self.assertEqual([sheet.cell(row, 1).value for row in range(2, 9)],
                         ['编号', 'B-01', 'A-02', 'A-01', 'C-00', '总计', None])

    def test_rejects_hidden_rows_merges_truncated_ranges_duplicate_headers_and_bad_keys(self):
        """Reject structures that could split or ambiguously identify whole rows."""
        def hide_detail(sheet):
            sheet.row_dimensions[3].hidden = True

        def merge_inside_range(sheet):
            sheet.merge_cells('C2:D2')

        def add_out_of_range_data(sheet):
            sheet['E3'] = '未纳入排序范围'

        def duplicate_key_header(sheet):
            sheet['C1'] = '金额'

        cases = [
            ('hidden.xlsx', hide_detail, {'header': '金额'}),
            ('merged.xlsx', merge_inside_range, {'header': '金额'}),
            ('truncated.xlsx', add_out_of_range_data, {'header': '金额'}),
            ('duplicate.xlsx', duplicate_key_header, {'header': '金额'}),
        ]
        for filename, change, key in cases:
            output_name = 'out-' + filename
            self.make_workbook(filename, change=change)
            with self.subTest(filename=filename):
                self.assert_rejected_without_publication(filename, output_name, {
                    'sheet': '明细', 'range': 'A1:D6', 'sort': [key],
                })

        self.make_workbook('bad-key.xlsx')
        self.assert_rejected_without_publication('bad-key.xlsx', 'bad-key-output.xlsx', {
            'sheet': '明细', 'range': 'A1:D6', 'sort': [{'header': '不存在'}],
        })

    def test_rejects_occupied_output_and_input_overwrite(self):
        """Protect prior outputs and the original source workbook."""
        source, _, _, _ = self.make_workbook()
        source_digest = self.digest(source)
        occupied = self.root / 'occupied.xlsx'
        occupied.write_bytes(b'prior output')
        process = self.run_sort('input.xlsx', 'occupied.xlsx', {
            'sheet': '明细', 'range': 'A1:D6', 'sort': [{'header': '金额'}],
        })
        self.assertNotEqual(process.returncode, 0, process.stdout)
        self.assertEqual(occupied.read_bytes(), b'prior output')
        self.assertEqual(self.digest(source), source_digest)
        self.assertFalse((self.root / 'output' / QUESTION_ID / 'occupied.xlsx').exists())

        overwrite = self.run_sort('input.xlsx', 'input.xlsx', {
            'sheet': '明细', 'range': 'A1:D6', 'sort': [{'header': '金额'}],
        })
        self.assertNotEqual(overwrite.returncode, 0, overwrite.stdout)
        self.assertEqual(self.digest(source), source_digest)
        self.assertFalse((self.root / 'output' / QUESTION_ID / 'input.xlsx').exists())


if __name__ == '__main__':
    unittest.main()
