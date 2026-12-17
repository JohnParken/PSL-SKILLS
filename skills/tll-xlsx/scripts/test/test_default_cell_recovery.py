"""Ordinary CLI recovery tests with independent expectations and immutable source bytes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
SHEET = 'xl/worksheets/sheet1.xml'
OTHER = 'xl/worksheets/sheet2.xml'


def sheet(body):
    """Generate only the worksheet markup needed by the fixture."""
    return f'<worksheet xmlns="{NS}"><sheetData>{body}</sheetData></worksheet>'.encode()


class DefaultRecovery(unittest.TestCase):
    """Require usable rows, explicit gaps, and refusal at safety boundaries."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/'业务.xlsx'
        book = Workbook()
        book.active.title = '业务'
        book.active.append(['001', 20])
        book.create_sheet('说明')['A1'] = '保留'
        book.save(self.path)
        book.close()
        with ZipFile(self.path) as archive:
            self.parts = {name: archive.read(name) for name in archive.namelist()}

    def save(self):
        """Rebuild the fixture before starting a read chain."""
        with ZipFile(self.path, 'w') as archive:
            for name, data in self.parts.items():
                archive.writestr(name, data)

    def read(self, *args, code=3):
        """Read through the public entry point without using internal data structures."""
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        cmd = [sys.executable, '-I', '-B', str(ROOT/'xlsx_cli.py'), 'run', 'read', self.path.name, *args]
        proc = subprocess.run(cmd, cwd=self.path.parent, capture_output=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, code, proc.stdout[:500]+proc.stderr)
        self.assertLessEqual(len(proc.stdout), 32768)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), digest)
        result = json.loads(proc.stdout)
        if code == 3:
            self.assertEqual(result['source_sha256'], digest)
            self.assertTrue(result['partial'] and result['review_required'])
            self.assertFalse(result['safe_for_automatic_handoff'])
        return result

    def test_scalar_and_formula(self):
        """Keep good cells on both sides of an invalid number, flag, date and formula cache."""
        self.parts[SHEET] = sheet('<row r="1"><c r="A1" t="inlineStr"><is><t>001</t></is></c>'
                                  '<c r="B1" t="b"><v>yes</v></c><c r="C1"><v>bad</v></c>'
                                  '<c r="D1"><f>1+1</f><v>oops</v></c><c r="E1" t="d"><v>2026-02-30</v></c>'
                                  '<c r="F1"><v>3.20</v></c></row>')
        self.save()
        result = self.read('--sheet', '业务')
        self.assertTrue(result['omissions_affect_cell_values'])
        header, row = result['items']
        self.assertEqual(header['data']['gaps']['count'], 4)
        self.assertEqual(set(row['cells']), {'A', 'D', 'F'})
        self.assertEqual(row['cells']['A'], '001')
        self.assertEqual(row['cells']['F']['v'], '3.20')
        self.assertEqual(row['cells']['D'], dict(t='n', v=None, f='1+1', cache='missing'))
        self.read('--visible-only', code=1)

    def test_missing_sheet_and_paging(self):
        """A broken first sheet is unknown, never zero. Continuation retains the later sheet."""
        self.parts[SHEET] = b'<worksheet'
        self.save()
        page = self.read('--page-size', '1')
        self.assertEqual(page['unreadable_sheet_count'], 1)
        self.assertIsNone(page['sheets'][0]['stored_cells'])
        items = page['items']
        while page['has_more']:
            page = self.read(*page['next_arguments'])
            items.extend(page['items'])
        self.assertEqual(items[-1]['cells']['A'], '保留')
        self.read('--sheet', '业务', code=1)

    def test_styles_and_coordinates(self):
        """Keep the stored number without interpreting the broken format, and only infer bracketed addresses."""
        self.parts['xl/styles.xml'] = b'<styleSheet'
        self.parts[SHEET] = sheet('<row r="1"><c r="A1"><v>7</v></c><c><v>8</v></c><c r="C1"><v>9</v></c><c><v>10</v></c></row>')
        self.save()
        result = self.read()
        self.assertEqual(result['warnings']['unreadable_styles'], 1)
        self.assertEqual(result['items'][0]['data']['warnings']['ambiguous_cell_coordinate'], 1)
        self.assertEqual(result['items'][1]['cells'], {key: dict(t='n', v=str(value)) for key, value in zip('ABC', (7, 8, 9))})

    def test_unreadable_styles_only(self):
        """Unknown display formats do not turn reliable numeric operands into gaps."""
        self.parts['xl/styles.xml'] = b'<styleSheet'
        self.save()
        result = self.read()
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(result['items'][1]['cells']['B']['v'], '20')

    def test_formatted_blanks_are_not_records(self):
        """Use the same blank-range projection on both sides of a style failure."""
        self.parts[SHEET] = sheet('<row r="1"><c r="A1"><v>7</v></c></row><row r="2"><c r="A2" s="0"/><c r="B2" s="0"/></row>')
        self.parts['xl/styles.xml'] = b'<styleSheet'
        self.save()
        result = self.read('--sheet', '业务')
        self.assertEqual(result['cell_count'], 3)
        self.assertEqual([item['row'] for item in result['items'] if item['kind'] == 'row'], [1])
        self.assertEqual([item['data'] for item in result['items'] if item['kind'] == 'blank_range'], ['A2:B2'])

    def test_shared_strings(self):
        """Neither a damaged SST entry nor a cut-off final item may shift later indices."""
        rel = 'xl/_rels/workbook.xml.rels'
        self.parts[rel] = self.parts[rel].replace(b'</Relationships>', b'<Relationship Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
                                                 b'Id="ss" Target="sharedStrings.xml"/></Relationships>')
        path = 'xl/sharedStrings.xml'
        self.parts[SHEET] = sheet('<row r="1">'+''.join(f'<c r="{key}1" t="s"><v>{index}</v></c>' for index, key in enumerate('ABC'))+'</row>')
        prefix = f'<sst xmlns="{NS}"><si><t>北京</t></si>'
        for xml, expected in [(prefix+'<si><t>坏\x01值</t></si><si><t>重庆</t></si></sst>', {'A': '北京', 'C': '重庆'}),
                              (prefix+'<si><t>重庆</t></si><si><t>不完整', {'A': '北京', 'B': '重庆'})]:
            self.parts[path] = xml.encode()
            self.save()
            result = self.read()
            self.assertEqual(result['items'][1]['cells'], expected)
            self.assertEqual(result['items'][0]['data']['gaps']['count'], 1)

    def test_truncated_row(self):
        """Never turn a cut-off row into a complete record."""
        self.parts[SHEET] = sheet('<row r="1"><c r="A1"><v>20</v></c></row><row r="2"><c r="A2"><v>30').split(b'</sheetData>')[0]
        self.save()
        result = self.read()
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertEqual(result['items'][0]['data']['warnings']['truncated_worksheet'], 1)
        self.assertEqual([item['row'] for item in result['items'] if item.get('sheet') == '业务' and item['kind'] == 'row'], [1])

    def test_declaration_and_merge_limits(self):
        """An early bad value must not hide a later declaration or oversized merged area."""
        self.parts[SHEET] = sheet('<row r="1"><c r="A1" t="b"><v>yes</v></c></row>')
        original = self.parts[OTHER]
        for bad in [b'<!DOCTYPE worksheet>'+original, original.replace(b'</worksheet>', b'<mergeCells><mergeCell ref="A1:XFD1000"/></mergeCells></worksheet>')]:
            self.parts[OTHER] = bad
            self.save()
            self.read(code=1)
