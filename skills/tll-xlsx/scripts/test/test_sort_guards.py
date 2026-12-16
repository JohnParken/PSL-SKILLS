# SPDX-License-Identifier: MIT
"""Exercise sort-specific formula, continuation and publication safeguards."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

SCRIPTS = Path(__file__).resolve().parents[1]


class SortGuards(unittest.TestCase):
    """Use synthetic workbooks, a test-only router and an isolated task per case."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.sheet = self.book.active
        self.sheet.title = '业务'
        self.sheet.append(['编号', '本金', '本息'])
        self.sheet.append(['0001', 30, '=$B2*B$4'])
        self.sheet.append(['0002', 10, '=$B3*B$4'])
        self.sheet.append(['系数', 2])
        self.plan = {'sheet': '业务', 'range': 'A1:C4', 'footer_rows': 1, 'sort': [{'header': '本息'}]}

    def invoke(self, *extra, fail=False, digest=None, notice=('--ai-notice',)):
        """Check input immutability and the published/archive pair, including failed continuations."""
        source = self.folder / 'input.xlsx'
        output = self.folder / 'result.xlsx'
        archive = self.folder / 'output/sort-guard/result.xlsx'
        if not source.exists():
            self.book.save(source)
        original = source.read_bytes()
        previous = output.read_bytes() if output.exists() else None
        args = ['--continue-edit', output.name, digest] if digest else ['--sort', source.name, '--output', output.name]
        spec = {'sort_rows': self.plan} if digest else self.plan
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'sort-guard'}]}))
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), *notice, *args, *extra],
                                cwd=self.folder, input=json.dumps(spec), env=env, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, int(fail), result.stdout + result.stderr)
        self.assertEqual(original, source.read_bytes())
        if fail:
            for path in (output, archive):
                self.assertEqual(path.read_bytes() if path.exists() else None, previous)
        else:
            self.assertEqual(output.read_bytes(), archive.read_bytes())
        return json.loads(result.stdout)

    def test_formula_key_and_safe_continuation(self):
        """Sort by recomputed results, relocate mixed references and re-evaluate external dependents."""
        self.book.create_sheet('摘要')['A1'] = "='业务'!C2"
        self.sheet.auto_filter.ref = 'A1:C3'
        receipt = self.invoke('--expected-data-rows', '2')
        path = self.folder / 'result.xlsx'
        values = load_workbook(BytesIO(path.read_bytes()), data_only=True)
        self.assertEqual(list(values.active.values)[1:], [('0002', 10, 20), ('0001', 30, 60), ('系数', 2, None)])
        self.assertEqual(values['摘要']['A1'].value, 20)
        formulas = load_workbook(BytesIO(path.read_bytes()))
        self.assertEqual(formulas.active['C2'].value, '=$B2*B$4')
        self.assertEqual(formulas.active.auto_filter.ref, 'A1:C3')
        self.plan['sort'] = [{'column': 'B', 'descending': True}]
        final = self.invoke(digest=receipt['sha256'])
        self.assertEqual(load_workbook(BytesIO(path.read_bytes())).active['A2'].value, '0001')
        self.assertEqual(final['content_summary']['moved_rows'], 2)
        self.invoke(fail=True, digest=receipt['sha256'])
        self.invoke('--preserve-caches', fail=True, digest=final['sha256'])

    def test_bad_formulas_and_filter_conditions(self):
        """Unsupported formula semantics or active filter criteria must leave no delivery."""
        for formula in ('=B3', '=UNSUPPORTED(B2)', '=B2/0'):
            with self.subTest(formula=formula):
                self.sheet['C2'] = formula
                self.book.save(self.folder / 'input.xlsx')
                self.invoke(fail=True)
        self.sheet['C2'] = '=B2'
        self.sheet.auto_filter.ref = 'A1:C3'
        self.sheet.auto_filter.add_filter_column(0, ['0001'])
        self.book.save(self.folder / 'input.xlsx')
        self.invoke(fail=True)

    def test_selection_guards_and_notice_collision(self):
        """Reject ambiguous plans and unsafe disclosure placement before serialization is published."""
        self.invoke('--min-data-rows', '3', fail=True)
        self.invoke(fail=True, notice=('--ai-notice-cell', '业务', 'D2'))
        for keys in ([], [{'column': 'B'}, {'header': '本金'}], [{'column': 'B', 'header': '本金'}],
                     [{'column': 'B', 'custom_order': [30]}], [{'column': 'B', 'custom_order': [10, 10, 30]}]):
            with self.subTest(keys=keys):
                self.plan['sort'] = keys
                self.invoke(fail=True)

    def test_unmerged_title_and_subtotal_boundaries(self):
        """Do not include column labels or interior totals in a column-letter sort."""
        self.sheet.insert_rows(1)
        self.sheet['A1'] = '季度数据'
        self.sheet['C3'] = 60
        self.sheet['C4'] = 20
        self.plan.update(range='A1:C5', sort=[{'column': 'B'}])
        self.sheet['A3'] = '小计'
        self.book.save(self.folder / 'input.xlsx')
        self.invoke(fail=True)
        self.sheet['A3'] = '0001'
        self.book.save(self.folder / 'input.xlsx')
        receipt = self.invoke()
        self.assertEqual(receipt['content_summary']['header_rows'], 2)
        book = load_workbook(BytesIO((self.folder / 'result.xlsx').read_bytes()))
        self.assertEqual([row[0] for row in book.active.values], ['季度数据', '编号', '0002', '0001', '系数'])

    def test_merged_title_stays_above_sorted_detail(self):
        """Recognize a full-width merged title and keep a fixed-template disclosure out of detail rows."""
        self.sheet.insert_rows(1)
        self.sheet.merge_cells('A1:C1')
        self.sheet['A1'] = '季度数据'
        self.sheet['C3'] = '=B3*2'
        self.sheet['C4'] = '=B4*2'
        self.plan['range'] = 'A1:C5'
        receipt = self.invoke(notice=('--ai-notice-cell', '业务', 'D1'))
        self.assertEqual(receipt['content_summary']['header_rows'], 2)
        book = load_workbook(BytesIO((self.folder / 'result.xlsx').read_bytes()))
        self.assertEqual(book.sheetnames, ['业务'])
        self.assertEqual(str(book.active.merged_cells), 'A1:C1')
        self.assertEqual(book.active['D1'].value, '本内容由AI生成，仅供参考。')
        self.assertEqual(book.active['A3'].value, '0002')


if __name__ == '__main__':
    unittest.main()
