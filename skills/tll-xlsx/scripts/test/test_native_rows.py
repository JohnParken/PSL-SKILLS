"""Exercise native row selection, preservation and delivery through the public runner."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

import openpyxl
from openpyxl.styles import PatternFill

sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_directory import read_fixture

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from stdlib_xlsx import Workbook
from xlsx_sort import sort_workbook

ENTRY = SCRIPTS / 'run_xlsx_task.py'
QUESTION_ID = 'native-rows-integration'
AI_NOTICE = '本内容由AI生成，仅供参考。'
RECORDS = (
    ('001', 10, 'Y', '首笔'),
    ('002', 20, 'Y', '待删'),
    ('001', 30, 'Y', '保留后笔'),
    (1, 25, 'Y', '数值键'),
    ('003', 5, 'N', '筛掉'),
)


class NativeRowsTests(unittest.TestCase):
    """Run row selection in fresh task directories with independently built books."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='tll-xlsx-native-rows-'))
        self.addCleanup(shutil.rmtree, self.root)
        self.env = os.environ.copy()
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': QUESTION_ID}]})

    def make_workbook(self, filename='input.xlsx', *, change=None):
        """Create styled physical rows whose source identity remains observable."""
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '明细'
        sheet.append(['编号', '金额', '状态', '说明'])
        metadata = {}
        for offset, record in enumerate(RECORDS, 2):
            for column, value in enumerate(record, 1):
                cell = sheet.cell(offset, column, value)
                cell.fill = PatternFill(fill_type='solid', fgColor=f'FF{offset:06X}')
            sheet.cell(offset, 1).number_format = '@'
            sheet.row_dimensions[offset].height = 18 + offset
            metadata[record[3]] = (sheet.cell(offset, 1).fill.fgColor.rgb,
                                   sheet.row_dimensions[offset].height)
        other = book.create_sheet('参数')
        other['A1'] = '固定参数'
        other['B1'] = 17
        other['B1'].fill = PatternFill(fill_type='solid', fgColor='FF00AA00')
        other.row_dimensions[1].height = 29
        if change:
            change(sheet, other)
        path = self.root / filename
        book.save(path)
        book.close()
        return path, metadata

    def run_rows(self, input_name, output_name, payload, *extra):
        """Call the strict public runner in an isolated working directory."""
        return subprocess.run(
            [sys.executable, '-I', '-B', str(ENTRY), '--ai-notice', '--rows', input_name,
             '--output', output_name, *extra],
            cwd=self.root,
            env=self.env,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def receipt(self, process):
        """Decode the strict runner receipt for assertions."""
        try:
            return json.loads(process.stdout)
        except json.JSONDecodeError as exc:
            return self.fail(f'CLI did not return a JSON receipt: {exc}; stderr={process.stderr!r}')

    @staticmethod
    def digest(path):
        """Hash source bytes before and after a potentially rejected edit."""
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def assert_rejected(self, input_name, payload, *, change=None, extra=()):
        """Require rejection to preserve the source and create no output or archive."""
        source, _ = self.make_workbook(input_name, change=change)
        original = self.digest(source)
        output_name = 'rejected.xlsx'
        process = self.run_rows(input_name, output_name, payload, *extra)
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(self.digest(source), original)
        self.assertFalse((self.root / output_name).exists())
        self.assertFalse((self.root / 'output' / QUESTION_ID / output_name).exists())
        return self.receipt(process)

    def test_delete_filter_deduplicate_and_sort_keeps_typed_rows_and_delivery(self):
        """Apply operations in order and carry the retained source rows with their styles."""
        source, metadata = self.make_workbook()
        original = self.digest(source)
        plan = {
            'sheet': '明细',
            'range': 'A1:D6',
            'delete_rows': [3],
            'filters': [{'column': 'C', 'op': 'eq', 'value': 'Y'}],
            'deduplicate': {'columns': ['A'], 'keep': 'last'},
            'sort': [{'column': 'B', 'descending': True}],
        }
        process = self.run_rows('input.xlsx', 'selected.xlsx', plan)
        receipt = self.receipt(process)
        self.assertEqual(process.returncode, 0, receipt)
        self.assertTrue(receipt['business_content_verified'], receipt)
        self.assertTrue(receipt['format_preservation']['verified'], receipt)
        self.assertEqual(receipt['format_preservation']['unexpected_style_changes'], 0)
        self.assertTrue(receipt['delivery_complete'], receipt)
        self.assertEqual(receipt['archive_status'], 'success', receipt)
        self.assertTrue(receipt['archive_verified'], receipt)
        self.assertTrue(receipt['cleanup_complete'], receipt)
        self.assertEqual(self.digest(source), original)
        summary = receipt['content_summary']
        self.assertEqual(summary['source_data_rows'], 5)
        self.assertEqual(summary['output_data_rows'], 2)
        self.assertEqual(summary['removed_rows'], 3)
        self.assertEqual(summary['deleted_rows'], 1)
        self.assertEqual(summary['filtered_out_rows'], 1)
        self.assertEqual(summary['removed_duplicate_rows'], 1)
        self.assertEqual(summary['moved_rows'], 2)
        self.assertEqual(summary['sort_columns'], ['B'])
        self.assertEqual(summary['cleared_cells'], 12)

        output = self.root / 'selected.xlsx'
        book = read_fixture(self, output, data_only=False)
        sheet = book['明细']
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual(sheet.calculate_dimension(), 'A1:D3')
        self.assertEqual([sheet.cell(row, 1).value for row in (2, 3)], ['001', 1])
        self.assertIsInstance(sheet['A2'].value, str)
        self.assertIsInstance(sheet['A3'].value, int)
        self.assertEqual([sheet.cell(row, 2).value for row in (2, 3)], [30, 25])
        for row, description in ((2, '保留后笔'), (3, '数值键')):
            fill, height = metadata[description]
            self.assertEqual(sheet.cell(row, 1).fill.fgColor.rgb, fill)
            self.assertEqual(sheet.row_dimensions[row].height, height)
        self.assertEqual(book['参数']['A1'].value, '固定参数')
        self.assertEqual(book['参数']['B1'].value, 17)
        self.assertEqual(book['参数']['B1'].fill.fgColor.rgb, 'FF00AA00')
        self.assertEqual(book['参数'].row_dimensions[1].height, 29)
        self.assertEqual(book['AI生成声明']['A1'].value, AI_NOTICE)
        archive = self.root / 'output' / QUESTION_ID / 'selected.xlsx'
        self.assertEqual(archive.read_bytes(), output.read_bytes())
        with zipfile.ZipFile(output) as package:
            xml = package.read('xl/worksheets/sheet1.xml').decode('utf-8')
        self.assertIn('ref="A1:D3"', xml)
        self.assertNotIn('<row r="4"', xml)

    def test_check_mapping_records_each_removed_physical_source_row(self):
        """Keep a direct lineage check for kept, filtered, deduplicated and explicit rows."""
        source, _ = self.make_workbook()
        book = Workbook.load(source)
        book.content_policy = {}
        check = sort_workbook(book, {
            'sheet': '明细',
            'range': 'A1:D6',
            'delete_rows': [3],
            'filters': [{'column': 'C', 'op': 'eq', 'value': 'Y'}],
            'deduplicate': {'columns': ['A'], 'keep': 'last'},
            'sort': [{'column': 'B', 'descending': True}],
        }, select=True)
        self.assertEqual(check.mapping, {2: None, 3: None, 4: 2, 5: 3, 6: None})
        candidate = Workbook(dict(book.parts))
        check(candidate, None)

    def test_removal_keeps_merged_title_in_recomputed_dimension(self):
        """Preserve a merged title while trimming the old table extent."""
        def add_title(sheet, _other):
            sheet.insert_rows(1)
            sheet.merge_cells('A1:D1')
            sheet['A1'] = '业务明细'

        self.make_workbook(change=add_title)
        process = self.run_rows('input.xlsx', 'merged-title.xlsx', {
            'sheet': '明细', 'range': 'A1:D7', 'header_rows': 2, 'delete_rows': [4],
        })
        receipt = self.receipt(process)
        self.assertEqual(process.returncode, 0, receipt)
        book = read_fixture(self, self.root / 'merged-title.xlsx', data_only=True)
        sheet = book['明细']
        self.assertEqual(str(sheet.merged_cells), 'A1:D1')
        self.assertEqual(sheet['A1'].value, '业务明细')
        self.assertEqual(sheet.calculate_dimension(), 'A1:D6')
        self.assertEqual([sheet.cell(row, 1).value for row in range(3, 7)],
                         ['001', '001', 1, '003'])

    def test_rejects_unsafe_removal_layouts_and_ambiguous_plans(self):
        """Reject formulas, footer/subsequent rows, filters, and missing operations."""
        base = {'sheet': '明细', 'range': 'A1:D6', 'delete_rows': [2]}
        cases = [
            ('formula', lambda sheet, other: other.__setitem__('C1', '=B1+1'), base),
            ('autofilter', lambda sheet, other: setattr(sheet.auto_filter, 'ref', 'A1:D6'), base),
            ('footer', lambda sheet, other: sheet.__setitem__('A7', '总计'),
             {'sheet': '明细', 'range': 'A1:D7', 'footer_rows': 1, 'delete_rows': [2]}),
            ('subsequent', lambda sheet, other: sheet.__setitem__('A7', '后续说明'), base),
        ]
        for name, change, plan in cases:
            with self.subTest(name=name):
                self.assert_rejected('input.xlsx', plan, change=change)
        self.assert_rejected('input.xlsx', {'sheet': '明细', 'range': 'A1:D6'})
        self.assert_rejected('input.xlsx', {
            'sheet': '明细', 'range': 'A1:D6',
            'filters': [{'column': 'B', 'op': 'gt', 'value': 1000}],
        })
        self.assert_rejected('input.xlsx', {
            'sheet': '明细', 'range': 'A1:D6', 'delete_rows': [2, 2],
        })
        self.assert_rejected('input.xlsx', {
            'sheet': '明细', 'range': 'A1:D6', 'delete_rows': [1],
        })

    def test_retained_row_expectation_is_checked_after_selection(self):
        """Do not apply expected row counts to source rows before the query runs."""
        self.make_workbook()
        plan = {
            'sheet': '明细', 'range': 'A1:D6',
            'filters': [{'column': 'C', 'op': 'eq', 'value': 'Y'}],
            'deduplicate': {'columns': ['A'], 'keep': 'last'},
        }
        receipt = self.assert_rejected('input.xlsx', plan, extra=('--expected-data-rows', '4'))
        self.assertEqual(receipt.get('reason_code'), 'row_count_mismatch')

    def test_refuses_occupied_output_and_source_overwrite(self):
        """Protect both the original workbook and any prior output bytes."""
        source, _ = self.make_workbook()
        original = self.digest(source)
        occupied = self.root / 'occupied.xlsx'
        occupied.write_bytes(b'prior output')
        plan = {'sheet': '明细', 'range': 'A1:D6', 'delete_rows': [2]}

        process = self.run_rows('input.xlsx', 'occupied.xlsx', plan)
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(occupied.read_bytes(), b'prior output')
        self.assertEqual(self.digest(source), original)
        self.assertFalse((self.root / 'output' / QUESTION_ID / 'occupied.xlsx').exists())

        overwrite = self.run_rows('input.xlsx', 'input.xlsx', plan)
        self.assertNotEqual(overwrite.returncode, 0, overwrite.stdout + overwrite.stderr)
        self.assertEqual(self.digest(source), original)
        self.assertFalse((self.root / 'output' / QUESTION_ID / 'input.xlsx').exists())


if __name__ == '__main__':
    unittest.main()
