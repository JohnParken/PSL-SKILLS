# SPDX-License-Identifier: MIT
"""Exercise format inheritance and fail-closed delivery with independent XLSX fixtures."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch as mock_patch
from zipfile import ZipFile

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.formatting.rule import CellIsRule

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / 'test')]
from task_directory import TaskDirectory
from stdlib_xlsx import MAIN, Workbook
from xlsx_format_guard import FormatError
from xlsx_cli import Session


def patch(cells):
    """Build a minimal single-sheet edit."""
    return {'sheets': [{'name': '明细', 'cells': cells}]}


class FormatGuardTests(unittest.TestCase):
    """Verify the archived copy and original, including edits with no style instructions."""

    def setUp(self):
        directory = TaskDirectory()
        self.addCleanup(directory.cleanup)
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '明细'
        sheet.append(['编号', '比例'])
        sheet.append(['0001', 0.2])
        sheet.append(['0002', 0.4])
        sheet.freeze_panes = 'B2'
        sheet.column_dimensions['B'].width = 27
        sheet.row_dimensions[2].height = 32
        for row, color in enumerate(['FF012345', 'FF88AACC', 'FF118822'], start=1):
            cell = sheet['B' + str(row)]
            cell.fill = PatternFill('solid', fgColor=color)
            cell.font = Font(name='宋体', bold=True, color='FFBB0033')
            cell.border = Border(bottom=Side(style='thin', color='FF000000'))
            cell.alignment = Alignment(horizontal='center')
            if row > 1:
                cell.number_format = '0.00%'
        sheet.conditional_formatting.add('B2:B3', CellIsRule(operator='greaterThan', formula=['0.3'], font=Font(italic=True)))
        other = book.create_sheet('参数')
        other.merge_cells('A1:C1')
        other['A1'] = '保留'
        other.sheet_state = 'hidden'
        book.save('input.xlsx')
        book.close()
        self.original = Path('input.xlsx').read_bytes()

    def invoke(self, payload, *args, failure=False, output='result.xlsx'):
        """Publish via the actual public runner, with a dedicated local archive."""
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'format-test'}]}))
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice', *args],
                                input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, int(failure), result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(Path('input.xlsx').read_bytes(), self.original)
        archive = Path('output/format-test') / output
        if failure:
            self.assertFalse(Path(output).exists() or archive.exists())
            self.assertEqual(receipt['reason_code'], 'format_mismatch', receipt)
        else:
            self.assertTrue(receipt['archive_verified'])
            self.assertEqual(Path(output).read_bytes(), archive.read_bytes())
        return receipt

    def test_edit_extend_and_continue(self):
        """Carry adjacent visual style without turning a new currency amount into a percentage."""
        spec = patch({'C1': {'value': '金额'}, 'C2': {'value': 10}, 'C3': {'formula': '=C2*2', 'number_format': '#,##0.00'}, 'B2': {'value': 0.5}})
        receipt = self.invoke(spec, '--edit', 'input.xlsx', '--output', 'result.xlsx')
        info = receipt['format_preservation']
        self.assertTrue(info['verified'])
        self.assertEqual((info['sheets_checked'], info['inherited_cells'], info['unexpected_style_changes']), (2, 3, 0))
        updated = self.invoke(patch({'B3': {'value': 0.4, 'number_format': '0%'}}), '--continue-edit', 'result.xlsx', receipt['sha256'], '--preserve-caches')
        self.assertTrue(updated['format_preservation']['verified'])
        book = openpyxl.load_workbook(BytesIO(Path('result.xlsx').read_bytes()))
        self.addCleanup(book.close)
        sheet = book['明细']
        self.assertEqual((sheet.freeze_panes, sheet.column_dimensions['B'].width, sheet.row_dimensions[2].height), ('B2', 27, 32))
        self.assertEqual((book['参数'].sheet_state, str(book['参数'].merged_cells), len(sheet.conditional_formatting)), ('hidden', 'A1:C1', 1))
        self.assertEqual([sheet[ref].number_format for ref in ('B2', 'B3', 'C2', 'C3')], ['0.00%', '0%', 'General', '#,##0.00'])
        self.assertEqual((sheet['B2'].value, sheet['C3'].value), (0.5, '=C2*2'))
        for row, color in enumerate(['FF012345', 'FF88AACC', 'FF118822'], start=1):
            for cell in sheet[row][1:3]:
                self.assertEqual((cell.fill.fgColor.rgb, cell.font.color.rgb, cell.font.bold), (color, 'FFBB0033', True))
                self.assertEqual((cell.border.bottom.style, cell.alignment.horizontal), ('thin', 'center'))

    def test_public_session_checks_the_same_format_contract(self):
        """The in-memory publication API also copies adjacent visual styles and reports verification."""
        session = Session()
        handle = session.execute('open', {'raw': self.original, 'source': 'input.xlsx'})['handle']
        session.execute('patch', {'handle': handle, 'spec': patch({'C1': {'value': '状态'}, 'C2': {'value': '已办'}})})
        router = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'session-test'}]})
        with mock_patch.dict(os.environ, ROUTER_CONFIG_VARIABLES=router):
            receipt = session.execute('publish', {'handle': handle, 'output': 'session.xlsx', 'ai_notice': True})
        self.assertTrue(receipt['format_preservation']['verified'])
        self.assertEqual(receipt['format_preservation']['inherited_cells'], 2)
        self.assertEqual(Path('session.xlsx').read_bytes(), Path('output/session-test/session.xlsx').read_bytes())

    def test_template_defaults_override_left_neighbour(self):
        """Use the template's own column default even next to a brightly colored cell."""
        book = openpyxl.load_workbook(BytesIO(self.original))
        book.active.column_dimensions['C'].fill = PatternFill('solid', fgColor='FFAACCEE')
        book.save('input.xlsx')
        book.close()
        self.original = Path('input.xlsx').read_bytes()
        receipt = self.invoke(patch({'C1': {'value': '状态'}, 'C2': {'value': '已办'}}), '--edit', 'input.xlsx', '--output', 'result.xlsx')
        self.assertEqual(receipt['format_preservation']['inherited_cells'], 2)
        book = openpyxl.load_workbook(BytesIO(Path('result.xlsx').read_bytes()))
        self.assertEqual(book.active['C2'].fill.fgColor.rgb, 'FFAACCEE')
        book.close()

    def test_format_drift_cannot_publish(self):
        """Inject changes after a legitimate edit, before serializing the candidate."""
        for tag, attribute, value in [('c', 's', '2'), ('col', 'width', '99'), ('row', 'ht', '42'), ('pane', 'topLeftCell', 'Z12'),
                                      ('sheet', 'state', 'hidden'), ('conditionalFormatting', 'sqref', 'A1')]:
            with self.subTest(tag=tag):
                book = Workbook.load('input.xlsx')
                book.patch(patch({'B2': {'value': 0.7}}))
                part = 'xl/workbook.xml' if tag == 'sheet' else book.sheets['明细']
                nodes = book.document(part).getElementsByTagNameNS(MAIN, tag)
                nodes[0].setAttribute(attribute, value)
                with self.assertRaises(FormatError) as caught:
                    book.publish_edit('bad.xlsx', ai_notice=True)
                self.assertFalse(caught.exception.receipt['format_preservation']['verified'])
                self.assertFalse(Path('bad.xlsx').exists())

    def test_rich_text_survives_unrelated_edits_and_cannot_be_flattened(self):
        """Preserve in-cell character formatting even if the overall style index is unchanged."""
        with ZipFile(BytesIO(self.original)) as source, ZipFile('input.xlsx', 'w') as output:
            for name in source.namelist():
                data = source.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    data = data.replace(b'<t>0001</t>', b'<r><rPr><b/></rPr><t>0001</t></r>')
                    self.assertIn(b'<rPr>', data)
                output.writestr(name, data)
        self.original = Path('input.xlsx').read_bytes()
        blocked = self.invoke(patch({'A2': {'value': '0003'}}), '--edit', 'input.xlsx', '--output', 'result.xlsx', failure=True)
        self.assertFalse(blocked['format_preservation']['verified'])
        self.assertEqual(blocked['recovery_action'], 'inspect_original_format')
        self.invoke(patch({'B2': {'value': 0.6}}), '--edit', 'input.xlsx', '--output', 'result.xlsx')
        with ZipFile('result.xlsx') as result:
            self.assertIn(b'<rPr><b/></rPr>', result.read('xl/worksheets/sheet1.xml'))

    def test_number_format_does_not_authorize_other_style_changes(self):
        """Even on an authorized number format edit, reject changes to the original color table."""
        book = Workbook.load('input.xlsx')
        book.patch(patch({'B2': {'value': 0.32, 'number_format': '0%'}}))
        book.parts['xl/styles.xml'] = book.parts['xl/styles.xml'].replace(b'FF88AACC', b'FFFF0000')
        with self.assertRaises(FormatError):
            book.publish_edit('bad.xlsx', ai_notice=True)
        self.assertFalse(Path('bad.xlsx').exists())

    def test_new_workbook_and_rejected_reconstruction(self):
        """A fresh creation must never claim evidence of source inheritance."""
        spec = patch({'A1': {'value': '编号'}, 'A2': {'value': '0001'}})
        self.invoke({'arguments': ['create', '@spec', 'result.xlsx'], 'inputs': ['input.xlsx'], 'configs': {'spec': spec}}, failure=True)
        self.invoke({'status': 'selected', 'rows': []}, '--create', 'result.xlsx', failure=True)
        receipt = self.invoke(spec, '--create', 'result.xlsx')
        self.assertEqual(receipt['format_preservation'], {'required': False, 'mode': 'new_workbook'})

    def test_read_rows_cannot_silently_become_static_report(self):
        """Exercise a real read-only JSON round trip, including an empty query."""
        Path('query.json').write_text('{}', encoding='utf-8')
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_rows.py'), 'input.xlsx', '--sheet', '明细', '--query', 'query.json'],
                                capture_output=True, check=True, timeout=30)
        Path('result.json').write_bytes(result.stdout)
        task = {'script': 'xlsx_result_export.py', 'arguments': ['result.json', 'result.xlsx'], 'output': 'result.xlsx'}
        self.invoke(task, failure=True)
        task['arguments'].append('--data-only')
        receipt = self.invoke(task)
        self.assertEqual(receipt['format_preservation']['mode'], 'new_workbook')
