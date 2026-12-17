# SPDX-License-Identifier: MIT
"""Opt-in AI notice publication, positioning and lifecycle regressions."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from task_directory import read_fixture
from stdlib_xlsx import Workbook, MAIN, PKG, REL, CT
from run_xlsx_task import run_task
from xlsx_ai_notice import (NOTICE_TEXT, NOTICE_SHEET, RUNNER_OPTIONS_ENV,
                            RUNNER_TARGET_ENV)
from xlsx_delivery import compact_write_receipt


def book_spec(cells=None, name='Data'):
    return {'sheets': [{'name': name, 'cells': cells or {'A1': {'value': 'data'}}}]}


def set_active_tab(book, index):
    doc = book.document('xl/workbook.xml')
    views = book.element(doc, 'bookViews')
    view = book.element(doc, 'workbookView')
    view.setAttribute('activeTab', str(index))
    views.appendChild(view)
    sheets = doc.getElementsByTagNameNS(MAIN, 'sheets')[0]
    doc.documentElement.insertBefore(views, sheets)
    book.flush()


def hide_row(book, sheet, row_number):
    doc = book.document(book.sheets[sheet])
    rows = doc.getElementsByTagNameNS(MAIN, 'row')
    row = next((node for node in rows if node.getAttribute('r') == str(row_number)), None)
    if row is None:
        data = doc.getElementsByTagNameNS(MAIN, 'sheetData')[0]
        row = book.element(doc, 'row')
        row.setAttribute('r', str(row_number))
        data.appendChild(row)
    row.setAttribute('hidden', '1')
    book.flush()


def hide_column(book, sheet, col_number):
    doc = book.document(book.sheets[sheet])
    cols = doc.getElementsByTagNameNS(MAIN, 'cols')
    if cols:
        container = cols[0]
    else:
        container = book.element(doc, 'cols')
        data = doc.getElementsByTagNameNS(MAIN, 'sheetData')[0]
        doc.documentElement.insertBefore(container, data)
    col = book.element(doc, 'col')
    col.setAttribute('min', str(col_number))
    col.setAttribute('max', str(col_number))
    col.setAttribute('hidden', '1')
    container.appendChild(col)
    book.flush()


def add_merge(book, sheet, merged):
    doc = book.document(book.sheets[sheet])
    container = book.element(doc, 'mergeCells')
    item = book.element(doc, 'mergeCell')
    item.setAttribute('ref', merged)
    container.appendChild(item)
    doc.documentElement.appendChild(container)
    book.flush()


class AiNoticeTests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.temp = tempfile.TemporaryDirectory(prefix='xlsx-ai-notice-')
        os.chdir(self.temp.name)
        self.environment = patch.dict(os.environ, {
            'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'notice-test'}]}),
            'DOCX_DEBUG_ROUTER_CONFIG': '0',
        }, clear=True)
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        os.chdir(self.previous)
        self.temp.cleanup()

    def test_runner_requires_notice_for_every_native_delivery_before_any_write(self):
        def invoke(args, spec):
            return subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), *args],
                                  input=json.dumps(spec), text=True, capture_output=True)
        for args, spec in [(['--create', 'result.xlsx'], book_spec()),
                           ([], {'arguments': ['create', '@spec', 'result.xlsx'], 'configs': {'spec': book_spec()}}),
                           ([], {'arguments': ['edit', 'source.xlsx', '@patch', 'result.xlsx']}),
                           ([], {'arguments': ['calculate', 'source.xlsm', 'result.XLSM']}),
                           ([], {'script': 'xlsx_result_export.py', 'arguments': ['@result', 'result.xlsx'],
                                 'output': 'result.xlsx', 'configs': {'result': {}}}),
                           ([], {'script': 'xlsx_tabular.py', 'arguments': ['import', 'source.csv', 'result.xlsx'],
                                 'output': 'result.xlsx'}),
                           (['--apply-plan', 'result.xlsx'], {})]:
            with self.subTest(args=args, spec=spec):
                result = invoke(args, spec)
                self.assertEqual(result.returncode, 1)
                self.assertIn('--ai-notice-cell', json.loads(result.stdout)['message'])
                self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_standard_cli_requires_notice_before_native_writes(self):
        """The public run entry rejects unmarked writes before reading or saving files."""
        for arguments in [
            ['create', 'spec.json', 'out.xlsx'],
            ['edit', 'source.xlsx', 'patch.json', 'out.xlsx'],
            ['calculate', 'source.xlsx', 'out.xlsx'],
            ['workflow', 'apply', '--output', 'out.xlsx'],
        ]:
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run', *arguments],
                                        input='', text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('--ai-notice-cell', json.loads(result.stdout)['message'])
                self.assertEqual(list(Path.cwd().iterdir()), [])

    def test_runner_calculate_marks_a_previously_unmarked_workbook(self):
        """Mark the verified result of recalculation without replacing the source."""
        Workbook.create(book_spec({'A1': {'formula': '2*3'}}))._save_for_delivery('input.xlsx')
        original = Path('input.xlsx').read_bytes()
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice'],
                                input=json.dumps({'arguments': ['calculate', 'input.xlsx', 'result.xlsx']}),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt['ai_notice'], {'status': 'applied', 'sheet': NOTICE_SHEET, 'cell': 'A1'})
        self.assertTrue(receipt['archive_verified'])
        reopened = Workbook.load('result.xlsx')
        self.assertEqual(reopened.cells['Data']['A1']['value'], 6)
        self.assertEqual(reopened.cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)
        self.assertEqual(Path('input.xlsx').read_bytes(), original)

    def test_runner_exports_csv_without_workbook_notice(self):
        """The native workbook requirement leaves the CSV export contract intact."""
        Workbook.create(book_spec())._save_for_delivery('input.xlsx')
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py')],
                                input=json.dumps({'script': 'xlsx_tabular.py',
                                                  'arguments': ['export', 'input.xlsx', 'output.csv', '--sheet', 'Data'],
                                                  'output': 'output.csv'}),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('ai_notice', json.loads(result.stdout))
        self.assertEqual(Path('output.csv').read_text(encoding='utf-8-sig').splitlines(), ['data'])

    def test_reuse_existing_cell_and_refuse_relocation_without_publication(self):
        Workbook.create(book_spec()).save('initial.xlsx', ai_notice_cell=('Data', 'D1'))
        result = Workbook.load('initial.xlsx')
        result.save('again.xlsx', ai_notice=True)
        self.assertEqual(result.ai_notice_result['sheet'], 'Data')
        self.assertEqual(list(Workbook.load('again.xlsx').sheets), ['Data'])
        from xlsx_ai_notice import verify_file_notice
        self.assertEqual(verify_file_notice('again.xlsx', {'cell': None})['cell'], 'D1')
        before = Path('again.xlsx').read_bytes()
        with self.assertRaisesRegex(ValueError, 'already exists at Data!D1'):
            Workbook.load('again.xlsx').save('other.xlsx', ai_notice_cell=('Data', 'E1'))
        self.assertFalse(Path('other.xlsx').exists())
        self.assertEqual(before, Path('again.xlsx').read_bytes())

    def test_dedicated_sheet_cannot_be_duplicated_by_a_same_turn_edit(self):
        def invoke(args, spec):
            child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), *args],
                                   input=json.dumps(spec), text=True, capture_output=True)
            return child.returncode, json.loads(child.stdout)
        code, first = invoke(['--create', 'a.xlsx', '--ai-notice'], book_spec())
        self.assertEqual(code, 0, first)
        archive = Path('output/notice-test/a.xlsx')
        original, backup = Path('a.xlsx').read_bytes(), archive.read_bytes()
        code, second = invoke(['--continue-edit', 'a.xlsx', first['sha256'], '--ai-notice-cell', 'Data', 'D1'],
                              book_spec({'B2': {'value': 'different'}}))
        self.assertNotEqual(code, 0, second)
        self.assertEqual((Path('a.xlsx').read_bytes(), archive.read_bytes()), (original, backup))

    def test_multiple_existing_literals_stop_before_publish(self):
        book = Workbook.create(book_spec({'A1': {'value': NOTICE_TEXT}, 'B1': {'value': NOTICE_TEXT}}))
        with self.assertRaisesRegex(ValueError, 'Multiple AI notice'):
            book.save('bad.xlsx', ai_notice=True)
        self.assertFalse(Path('bad.xlsx').exists())

    def test_plain_notice_appends_without_switching_new_workbook_opening_sheet(self):
        book = Workbook.create({'sheets': [
            {'name': 'Data', 'cells': {'A1': {'value': 'source'}, 'B1': {'formula': '2*3'}}},
            {'name': 'Summary', 'cells': {'A1': {'formula': 'Data!B1+1'}}},
        ]})
        book.calculate()
        digest = book.save('created.xlsx', ai_notice=True)
        reopened = Workbook.load('created.xlsx')
        self.assertEqual(list(reopened.sheets), ['Data', 'Summary', NOTICE_SHEET])
        self.assertEqual(reopened.cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)
        self.assertEqual(reopened.cells['Data']['B1']['value'], 6)
        self.assertEqual(reopened.cells['Summary']['A1']['value'], 7)
        self.assertEqual(book.ai_notice_result, {'status': 'applied', 'sheet': NOTICE_SHEET, 'cell': 'A1'})
        self.assertEqual(digest, hashlib.sha256(Path('created.xlsx').read_bytes()).hexdigest())
        self.assertEqual(read_fixture(self, 'created.xlsx').active.title, 'Data')

    def test_notice_preserves_opening_sheet_and_frozen_header_for_readable_preset(self):
        """The frozen header already defines a workbook view before publication."""
        styled = Workbook.create({'sheets': [
            {'name': 'Data', 'cells': {'A1': {'value': '项'}, 'A2': {'value': '内容'}}},
            {'name': 'Summary', 'cells': {'A1': {'value': '汇总'}}},
        ]}, appearance={
            'preset': 'readable',
            'sheets': {'Data': {'range': 'A1:A2', 'header_rows': '1', 'freeze_headers': True}},
        })
        styled.save('styled.xlsx', ai_notice=True)
        reopened = read_fixture(self, 'styled.xlsx')
        self.assertEqual(reopened.active.title, 'Data')
        self.assertEqual(reopened.active.freeze_panes, 'A2')
        self.assertEqual(reopened.sheetnames, ['Data', 'Summary', NOTICE_SHEET])
        self.assertEqual(reopened[NOTICE_SHEET]['A1'].value, NOTICE_TEXT)

    def test_loaded_template_preserves_order_opening_sheet_caches_and_untouched_parts(self):
        book = Workbook.create({'sheets': [
            {'name': 'Data', 'cells': {'A1': {'value': 2}, 'B1': {'formula': 'A1*3'}}},
            {'name': 'Summary', 'cells': {'A1': {'formula': 'Data!B1+1'}}},
        ]})
        book.calculate()
        book.parts['custom/opaque.bin'] = b'unchanged-source-part\x00\x01'
        set_active_tab(book, 1)
        book._save_for_delivery('template.xlsx')
        self.assertEqual(read_fixture(self, 'template.xlsx').active.title, 'Summary')
        source = Workbook.load('template.xlsx')
        original_parts = dict(source.parts)
        digest = source.save('marked.xlsx', ai_notice=True)
        reopened = Workbook.load('marked.xlsx')
        self.assertEqual(list(reopened.sheets), ['Data', 'Summary', NOTICE_SHEET])
        self.assertEqual(reopened.cells['Data']['B1']['formula'], 'A1*3')
        self.assertEqual(reopened.cells['Data']['B1']['value'], 6)
        self.assertEqual(reopened.cells['Summary']['A1']['value'], 7)
        self.assertEqual(reopened.parts['custom/opaque.bin'], original_parts['custom/opaque.bin'])
        self.assertEqual(digest, hashlib.sha256(Path('marked.xlsx').read_bytes()).hexdigest())
        for name, contents in original_parts.items():
            if name not in ('xl/workbook.xml', 'xl/_rels/workbook.xml.rels', '[Content_Types].xml'):
                self.assertEqual(reopened.parts[name], contents, name)
        self.assertEqual(read_fixture(self, 'marked.xlsx').active.title, 'Summary')

    def test_existing_notice_is_deduplicated_and_unrelated_name_uses_suffix(self):
        book = Workbook.create(book_spec({'A1': {'value': 'business'}}))
        book.save('base.xlsx', ai_notice=True)
        loaded = Workbook.load('base.xlsx')
        loaded.save('again.xlsx', ai_notice=True)
        reopened = Workbook.load('again.xlsx')
        self.assertEqual(list(reopened.sheets), ['Data', NOTICE_SHEET])
        self.assertEqual(reopened.cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)

        conflict = Workbook.create({'sheets': [
            {'name': NOTICE_SHEET, 'cells': {'A1': {'value': 'existing content'}}},
            {'name': 'Data', 'cells': {'A1': {'value': 'business'}}},
        ]})
        conflict.save('conflict.xlsx', ai_notice=True)
        reopened = Workbook.load('conflict.xlsx')
        self.assertEqual(list(reopened.sheets), [NOTICE_SHEET, 'Data', NOTICE_SHEET + '_2'])
        self.assertEqual(reopened.cells[NOTICE_SHEET]['A1']['value'], 'existing content')
        self.assertEqual(reopened.cells[NOTICE_SHEET + '_2']['A1']['value'], NOTICE_TEXT)

    def test_reserved_cell_writes_only_an_empty_visible_cell_and_is_idempotent(self):
        book = Workbook.create(book_spec({'A1': {'value': 'business'}, 'B1': {'value': None}}))
        book.save('reserved.xlsx', ai_notice_cell=('Data', 'B1'))
        loaded = Workbook.load('reserved.xlsx')
        self.assertEqual(list(loaded.sheets), ['Data'])
        self.assertEqual(loaded.cells['Data']['B1']['value'], NOTICE_TEXT)
        loaded.save('reserved-again.xlsx', ai_notice_cell=('data', 'b1'))
        self.assertEqual(list(Workbook.load('reserved-again.xlsx').sheets), ['Data'])

    def test_reserved_cell_refuses_business_formula_merged_child_and_hidden_locations(self):
        book = Workbook.create(book_spec({
            'A1': {'value': 'business'}, 'B1': {'formula': '1+2'}, 'C1': {'value': None},
            'A2': {'value': 'row'}, 'C2': {'value': 'column'},
        }))
        add_merge(book, 'Data', 'C1:D1')
        for sheet, ref in (('Data', 'A1'), ('Data', 'B1'), ('Data', 'D1')):
            with self.subTest(sheet=sheet, ref=ref):
                with self.assertRaises(ValueError):
                    book.save('refused.xlsx', ai_notice_cell=(sheet, ref))
                self.assertFalse(Path('refused.xlsx').exists())

        hide_row(book, 'Data', 2)
        with self.assertRaisesRegex(ValueError, 'row is hidden'):
            book.save('hidden-row.xlsx', ai_notice_cell=('Data', 'B2'))
        self.assertFalse(Path('hidden-row.xlsx').exists())
        hide_column(book, 'Data', 3)
        with self.assertRaisesRegex(ValueError, 'column is hidden'):
            book.save('hidden-column.xlsx', ai_notice_cell=('Data', 'C1'))
        self.assertFalse(Path('hidden-column.xlsx').exists())

        sheet_doc = book.document('xl/workbook.xml')
        sheet_doc.getElementsByTagNameNS(MAIN, 'sheet')[0].setAttribute('state', 'hidden')
        book.flush()
        with self.assertRaisesRegex(ValueError, 'sheet must be visible'):
            book.save('hidden-sheet.xlsx', ai_notice_cell=('Data', 'A3'))
        self.assertFalse(Path('hidden-sheet.xlsx').exists())

    def test_macro_content_and_parts_survive_notice_save(self):
        book = Workbook.create(book_spec({'A1': {'value': 'macro'}}))
        book.parts['xl/vbaProject.bin'] = b'fake-vba-project-bytes'
        types = book.document('[Content_Types].xml')
        workbook_type = next(node for node in types.getElementsByTagNameNS(CT, 'Override')
                             if node.getAttribute('PartName') == '/xl/workbook.xml')
        workbook_type.setAttribute('ContentType',
            'application/vnd.ms-excel.sheet.macroEnabled.main+xml')
        rels = book.document('xl/_rels/workbook.xml.rels')
        relation = rels.createElementNS(PKG, 'Relationship')
        relation.setAttribute('Id', 'vbaProject')
        relation.setAttribute('Type', REL + '/vbaProject')
        relation.setAttribute('Target', 'vbaProject.bin')
        rels.documentElement.appendChild(relation)
        vba_type = types.createElementNS(CT, 'Override')
        vba_type.setAttribute('PartName', '/xl/vbaProject.bin')
        vba_type.setAttribute('ContentType', 'application/vnd.ms-office.vbaProject')
        types.documentElement.appendChild(vba_type)
        book.flush()
        book.save('marked.xlsm', ai_notice=True)
        reopened = Workbook.load('marked.xlsm')
        self.assertEqual(reopened.parts['xl/vbaProject.bin'], b'fake-vba-project-bytes')
        self.assertIn('macroEnabled', reopened.parts['[Content_Types].xml'].decode('utf-8'))
        self.assertEqual(reopened.cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)

    def test_runner_context_marks_standard_and_specialized_xlsx_outputs(self):
        result_spec = {
            'status': 'selected', 'sheet': 'Data', 'range': 'A1:B2', 'columns': ['A', 'B'],
            'headers': None, 'output_rows': 1,
            'rows': [{'source_row': 2, 'cells': [
                {'type': 'text', 'value': 'identifier'}, {'type': 'number', 'value': '12.5'}
            ]}],
        }
        code, result = run_task({
            'script': 'xlsx_result_export.py', 'arguments': ['@result', 'specialized.xlsx'],
            'output': 'specialized.xlsx', 'configs': {'result': result_spec},
        }, ai_notice=True)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['ai_notice'], {'status': 'applied', 'sheet': NOTICE_SHEET, 'cell': 'A1'})
        self.assertEqual(Workbook.load('specialized.xlsx').cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)
        self.assertEqual(result['sha256'], hashlib.sha256(Path('specialized.xlsx').read_bytes()).hexdigest())
        self.assertTrue(result['archive_verified'])

    def test_runner_context_does_not_mark_temporary_builds(self):
        target = str(Path('final.xlsx').resolve())
        context = patch.dict(os.environ, {
            RUNNER_OPTIONS_ENV: '{"cell":null}', RUNNER_TARGET_ENV: target,
        })
        with context:
            temporary = Workbook.create(book_spec())
            temporary._save_for_delivery('temporary.xlsx')
            self.assertFalse(hasattr(temporary, 'ai_notice_result'))
            self.assertEqual(list(Workbook.load('temporary.xlsx').sheets), ['Data'])
            final = Workbook.create(book_spec())
            final._save_for_delivery('final.xlsx')
        self.assertEqual(Workbook.load('final.xlsx').cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)

    def test_runner_rejects_notice_for_fixed_text_before_starting_child(self):
        Path('source.xlsx').write_bytes(b'input placeholder')
        specification = {'script': 'xlsx_tabular.py',
                         'arguments': ['export', 'source.xlsx', 'result.csv', '--sheet', 'Data'],
                         'output': 'result.csv'}
        with patch('run_xlsx_task._run_child') as child:
            with self.assertRaisesRegex(ValueError, 'only for .xlsx and .xlsm'):
                run_task(specification, ai_notice=True)
        child.assert_not_called()
        self.assertFalse(Path('result.csv').exists())

    def test_xlsx_cli_run_create_accepts_child_notice_flag(self):
        Path('spec.json').write_text(json.dumps(book_spec({'A1': {'value': 'cli'}})), encoding='utf-8')
        child = subprocess.run(
            [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run',
             'create', 'spec.json', 'cli.xlsx', '--ai-notice'],
            capture_output=True, text=True,
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        result = json.loads(child.stdout)
        self.assertEqual(result['ai_notice'], {'status': 'applied', 'sheet': NOTICE_SHEET, 'cell': 'A1'})
        self.assertEqual(Workbook.load('cli.xlsx').cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)
        receipt = compact_write_receipt(result)
        self.assertEqual(receipt['ai_notice'], result['ai_notice'])

    def test_runner_outer_notice_option_supports_shortcut_and_stdin_json(self):
        payload = json.dumps(book_spec({'A1': {'value': 'runner'}}), ensure_ascii=False).encode('utf-8')
        shortcut = subprocess.run(
            [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'),
             '--ai-notice', '--create', 'shortcut.xlsx'],
            input=payload, capture_output=True,
        )
        self.assertEqual(shortcut.returncode, 0, shortcut.stderr)
        shortcut_result = json.loads(shortcut.stdout)
        self.assertEqual(shortcut_result['ai_notice']['sheet'], NOTICE_SHEET)
        self.assertEqual(Workbook.load('shortcut.xlsx').cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)

        request = {
            'arguments': ['create', '@spec', 'stdin.xlsx'],
            'configs': {'spec': book_spec({'A1': {'value': 'stdin'}})},
        }
        stdin_json = subprocess.run(
            [sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice'],
            input=json.dumps(request, ensure_ascii=False).encode('utf-8'), capture_output=True,
        )
        self.assertEqual(stdin_json.returncode, 0, stdin_json.stderr)
        stdin_result = json.loads(stdin_json.stdout)
        self.assertEqual(stdin_result['ai_notice']['sheet'], NOTICE_SHEET)
        self.assertEqual(Workbook.load('stdin.xlsx').cells[NOTICE_SHEET]['A1']['value'], NOTICE_TEXT)


if __name__ == '__main__':
    unittest.main()
