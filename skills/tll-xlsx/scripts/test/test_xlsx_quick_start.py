"""Execute the documented quick path in an isolated read-only Skill copy.

Synthetic maintenance fixtures, not live Deep Agents, Excel or business acceptance.
The copied production package contains no tests and no neighboring Skill.
"""
from xml.etree import ElementTree as ET
import zipfile
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from openpyxl import Workbook, load_workbook
sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlsx_quick_cases

ROOT = Path(__file__).resolve().parents[2]


def fingerprints(root):
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob('*') if path.is_file()
    }


class QuickStartTests(xlsx_quick_cases.QuickCasesMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.install = tempfile.TemporaryDirectory(prefix='xlsx-independent-')
        cls.skill = Path(cls.install.name) / 'xlsx'
        shutil.copytree(ROOT, cls.skill, ignore=shutil.ignore_patterns('test', '__pycache__', '*.pyc'))
        cls.before = fingerprints(cls.skill)
        for path in cls.skill.rglob('*'):
            path.chmod(0o555 if path.is_dir() else 0o444)
        cls.skill.chmod(0o555)
        entry = (cls.skill / 'SKILL.md').read_text(encoding='utf-8')
        calls = re.findall(r'(?m)^\s*(execute\(command=.*\))\s*$', entry)
        commands = [ast.literal_eval(ast.parse(call, mode='eval').body.keywords[0].value) for call in calls]
        command = next((item for item in commands if 'run_xlsx_task.py' in item and '--create' in item and "<<'JSON'" in item), '')
        match = re.search(r"<<'JSON'\n(.*?)\nJSON", command, re.S)
        if match is None:
            raise AssertionError('The entry must contain the runnable stdin example')
        cls.spec_text = match.group(1)
        argv = shlex.split(command.partition('\n')[0])
        cls.output_name = argv[argv.index('--create') + 1]

    @classmethod
    def tearDownClass(cls):
        try:
            if fingerprints(cls.skill) != cls.before:
                raise AssertionError('Read-only installation contents changed')
        finally:
            cls.skill.chmod(0o755)
            for path in cls.skill.rglob('*'):
                path.chmod(0o755 if path.is_dir() else 0o644)
            cls.install.cleanup()

    def setUp(self):
        self.task = tempfile.TemporaryDirectory(prefix='xlsx-quick-task-')
        self.addCleanup(self.task.cleanup)
        self.cwd = Path(self.task.name)
        self.env = dict(os.environ, ROUTER_CONFIG_VARIABLES='', DOCX_DEBUG_ROUTER_CONFIG='0')

    def command(self, script, *arguments, stdin=None):
        return subprocess.run(
            [sys.executable, '-I', '-B', str(self.skill / 'scripts' / script), *arguments],
            cwd=self.cwd, env=self.env, input=stdin, capture_output=True, text=True, timeout=120,
        )

    def create(self, spec=None, *, verbose=True, output=None):
        args = ['--legacy-exit', '--ai-notice', '--create', output or self.output_name]
        if verbose:
            args.append('--verbose')
        child = self.command('run_xlsx_task.py', *args, stdin=self.spec_text if spec is None else json.dumps(spec, ensure_ascii=False))
        self.assertEqual(child.stderr, '')
        result = json.loads(child.stdout)
        if verbose:
            self.assertEqual(result['child_execution']['state'], 'exited')
            self.assertEqual(result['child_execution']['exit_code'], child.returncode)
        else:
            # Keep the original budget for delivery metadata and bound the required notice separately.
            base = dict(result)
            self.assertEqual(base.pop('ai_notice'), {'status': 'applied', 'sheet': 'AI生成声明', 'cell': 'A1'})
            self.assertLess(len(json.dumps(base, ensure_ascii=False, separators=(',', ':'))), 650)
            self.assertLess(len(child.stdout.strip()), 712)
        return child.returncode, result

    def create_archived(self, spec, question_id):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': question_id}]}
        )
        code, result = self.create(spec)
        self.assertEqual(code, 0)
        self.assertEqual(result['delivery']['archive_status'], 'success')
        self.assertTrue(result['delivery']['files'][0]['archive_verified'])
        main = self.cwd / result['output']
        archived = self.cwd / 'output' / question_id / Path(result['output']).name
        self.assertEqual(archived.read_bytes(), main.read_bytes())
        self.assert_clean(result)
        return result

    def assert_default_body_style(self, sheet, ref):
        cell = sheet[ref]
        self.assertEqual(cell.font.sz, 11)
        self.assertFalse(cell.font.bold)
        self.assertEqual(cell.fill.fill_type, 'solid')
        self.assertEqual(cell.fill.fgColor.rgb, 'FFFFFFFF')
        for side_name in ('left', 'right', 'top', 'bottom'):
            side = getattr(cell.border, side_name)
            self.assertEqual(side.style, 'thin')
            self.assertEqual(side.color.type, 'rgb')
            self.assertEqual(side.color.rgb, 'FF000000')

    def assert_header_style(self, sheet, ref):
        cell = sheet[ref]
        self.assertTrue(cell.font.bold)
        self.assertEqual(cell.fill.fill_type, 'solid')
        self.assertEqual(cell.fill.fgColor.rgb, 'FFDCEAF7')
        for side_name in ('left', 'right', 'top', 'bottom'):
            side = getattr(cell.border, side_name)
            self.assertEqual(side.style, 'thin')
            self.assertEqual(side.color.type, 'rgb')
            self.assertEqual(side.color.rgb, 'FF000000')

    def test_malformed_stdin_reports_location_without_echoing_payload_or_writing(self):
        bad_spec = '{\n  "sheets": [{"name": "private_fixture" "rows": [[1]]}]\n}\n'
        for args in ((), ('--create', self.output_name)):
            with self.subTest(args=args):
                child = self.command('run_xlsx_task.py', *args, stdin=bad_spec)
                self.assertEqual(child.returncode, 1, child.stderr)
                result = json.loads(child.stdout)
                self.assertEqual(result['reason_code'], 'invalid_json')
                self.assertEqual((result['line'], result['column']), (2, 41))
                self.assertEqual(result['next_action'], 'correct_stdin_json')
                self.assertNotIn('private_fixture', child.stdout + child.stderr)
                self.assertEqual(list(self.cwd.iterdir()), [])

    def test_short_envelope_returns_the_legacy_write_receipt_contract(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'kept'}}}]}
        requests = (
            {'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'legacy.xlsx'],
             'output': 'legacy.xlsx', 'configs': {'spec': spec}},
            {'arguments': ['create', '@spec', 'short.xlsx'], 'configs': {'spec': spec}},
        )
        receipts = []
        for request in requests:
            child = self.command('run_xlsx_task.py', '--legacy-exit', '--ai-notice', stdin=json.dumps(request, ensure_ascii=False))
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            receipt = json.loads(child.stdout)
            self.assertEqual(receipt['status'], 'calculated_subset')
            self.assertEqual(receipt['sha256'], hashlib.sha256(
                (self.cwd / receipt['output']).read_bytes()).hexdigest())
            self.assertEqual(load_workbook(self.cwd / receipt['output'], data_only=True)['Data']['A1'].value, 'kept')
            receipts.append(receipt)

        def stable_receipt(receipt):
            normalized = dict(receipt)
            normalized.pop('sha256')
            normalized['output'] = '<output>'
            if 'final_deliverables' in normalized:
                normalized['final_deliverables'] = ['<output>']
            if 'archive_failures' in normalized:
                normalized['archive_failures'] = [
                    {**failure, 'output': '<output>'} for failure in normalized['archive_failures']
                ]
            return normalized

        self.assertEqual(stable_receipt(receipts[0]), stable_receipt(receipts[1]))

    def test_create_shortcut_accepts_optional_appearance_and_runs_normal_cleanup(self):
        payload = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': 'Group'}, 'A2': {'value': 'Name'}, 'B2': {'value': 'Amount'},
            'A3': {'value': '001'}, 'B3': {'value': 9.5, 'number_format': '0.00'},
        }}], 'appearance': {'preset': 'readable', 'sheets': {
            'Data': {'header_rows': '1:2', 'merges': ['A1:B1']},
        }}}
        child = self.command('run_xlsx_task.py', '--legacy-exit', '--ai-notice', '--create', 'appearance.xlsx', stdin=json.dumps(payload))
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        receipt = json.loads(child.stdout)
        self.assertTrue(receipt['cleanup_complete'])
        workbook = load_workbook(self.cwd / receipt['output'])
        self.addCleanup(workbook.close)
        sheet = workbook['Data']
        self.assertEqual([str(area) for area in sheet.merged_cells.ranges], ['A1:B1'])
        self.assertEqual((sheet['A3'].value, sheet['B3'].number_format), ('001', '0.00'))
        self.assertEqual(sheet['A3'].border.bottom.style, 'thin')
        self.assertIsNone(sheet['A3'].border.left.style)
        self.assertFalse(list(self.cwd.glob('tll-xlsx-task-*')))

    def test_automatic_layout_keeps_multiplication_triangle_and_singleton_data_unclassified(self):
        triangle = {}
        expected_rows = []
        for row in range(1, 10):
            expected = []
            for column in range(1, row + 1):
                equation = f'{column}×{row}={column * row}'
                triangle[f'{chr(64 + column)}{row}'] = {'value': equation}
                expected.append(equation)
            expected_rows.append(expected)

        ordinary = {
            'A1': {'value': 'North'},
            'A2': {'value': 'Code'}, 'B2': {'value': 'Value'},
            'A3': {'value': 'N-01'}, 'B3': {'value': '001'},
        }
        result = self.create_archived({'sheets': [
            {'name': 'Triangle', 'cells': triangle},
            {'name': 'Ordinary', 'cells': ordinary},
        ]}, 'automatic-rows')
        workbook = load_workbook(self.cwd / result['output'], data_only=False)
        self.addCleanup(workbook.close)

        triangle_sheet = workbook['Triangle']
        self.assertEqual(list(triangle_sheet.merged_cells.ranges), [])
        actual_rows = [
            [triangle_sheet.cell(row=row, column=column).value for column in range(1, row + 1)]
            for row in range(1, 10)
        ]
        self.assertEqual(actual_rows, expected_rows)
        self.assertEqual(sum(len(row) for row in actual_rows), 45)
        for row, values in enumerate(expected_rows, start=1):
            for column in range(1, len(values) + 1):
                self.assert_default_body_style(triangle_sheet, f'{chr(64 + column)}{row}')

        ordinary_sheet = workbook['Ordinary']
        self.assertEqual(list(ordinary_sheet.merged_cells.ranges), [])
        for ref, value in ordinary.items():
            self.assertEqual(ordinary_sheet[ref].value, value['value'])
            self.assert_default_body_style(ordinary_sheet, ref)

    def test_per_sheet_appearance_can_disable_headers_or_start_them_at_row_three(self):
        payload = {
            'sheets': [
                {'name': 'NoHeader', 'cells': {
                    'A1': {'value': 'Item'}, 'B1': {'value': 'Amount'},
                    'A2': {'value': 'Tea'}, 'B2': {'value': '001'},
                }},
                {'name': 'LaterHeader', 'cells': {
                    'A1': {'value': 'North'}, 'A2': {'value': 'Source note'},
                    'A3': {'value': 'Region'}, 'B3': {'value': 'Count'},
                    'A4': {'value': 'North'}, 'B4': {'value': '007'},
                }},
            ],
            'appearance': {'preset': 'default', 'sheets': {
                'NoHeader': {'header_rows': None},
                'LaterHeader': {'header_rows': '3'},
            }},
        }
        result = self.create_archived(payload, 'manual-headers')
        workbook = load_workbook(self.cwd / result['output'], data_only=False)
        self.addCleanup(workbook.close)

        no_header = workbook['NoHeader']
        self.assertEqual(list(no_header.merged_cells.ranges), [])
        self.assertEqual(
            [[no_header.cell(row=row, column=column).value for column in range(1, 3)]
             for row in range(1, 3)],
            [['Item', 'Amount'], ['Tea', '001']],
        )
        for ref in ('A1', 'B1', 'A2', 'B2'):
            self.assert_default_body_style(no_header, ref)

        later = workbook['LaterHeader']
        self.assertEqual(list(later.merged_cells.ranges), [])
        self.assertEqual(
            [[later.cell(row=row, column=column).value for column in range(1, 3)]
             for row in range(1, 5)],
            [['North', None], ['Source note', None], ['Region', 'Count'], ['North', '007']],
        )
        for ref in ('A1', 'A2', 'A4', 'B4'):
            self.assert_default_body_style(later, ref)
        for ref in ('A3', 'B3'):
            self.assert_header_style(later, ref)

    def test_manual_title_row_is_explicit_and_does_not_merge_or_reorder_cells(self):
        payload = {
            'sheets': [{'name': 'Manual', 'cells': {
                'A1': {'value': 'Quarterly Report'},
                'A2': {'value': 'Prepared for internal use'},
                'A3': {'value': 'Metric'}, 'B3': {'value': 'Value'},
                'A4': {'value': 'Revenue'}, 'B4': {'value': '0012'},
            }}],
            'appearance': {'preset': 'default', 'sheets': {'Manual': {
                'title_row': 1, 'header_rows': '3',
                'column_widths': {'A': 18, 'B': 24},
            }}},
        }
        result = self.create_archived(payload, 'manual-title')
        workbook = load_workbook(self.cwd / result['output'], data_only=False)
        self.addCleanup(workbook.close)
        sheet = workbook['Manual']

        self.assertEqual(list(sheet.merged_cells.ranges), [])
        self.assertEqual(
            [[sheet.cell(row=row, column=column).value for column in range(1, 3)]
             for row in range(1, 5)],
            [['Quarterly Report', None], ['Prepared for internal use', None],
             ['Metric', 'Value'], ['Revenue', '0012']],
        )
        title = sheet['A1']
        self.assertEqual(title.font.sz, 14)
        self.assertTrue(title.font.bold)
        self.assertEqual(title.fill.fgColor.rgb, 'FFFFFFFF')
        for side_name in ('left', 'right', 'top', 'bottom'):
            side = getattr(title.border, side_name)
            self.assertIsNone(side.style)
        self.assert_default_body_style(sheet, 'A2')
        for ref in ('A3', 'B3'):
            self.assert_header_style(sheet, ref)
        for ref in ('A4', 'B4'):
            self.assert_default_body_style(sheet, ref)
        self.assertEqual(sheet.column_dimensions['A'].width, 18)
        self.assertEqual(sheet.column_dimensions['B'].width, 24)
        self.assertEqual(sheet.page_setup.paperSize, 9)
        self.assertEqual(sheet.page_setup.orientation, 'landscape')

    def test_invalid_manual_header_and_title_roles_reject_before_publication(self):
        cells = {
            'A1': {'value': 'Report'}, 'A2': {'value': 'Note'},
            'A3': {'value': 'Metric'}, 'B3': {'value': 'Value'},
            'A4': {'value': 'Revenue'}, 'B4': {'value': '0012'},
        }
        cases = (
            ('reversed-header.xlsx', {'header_rows': '3:2'}),
            ('title-overlaps-header.xlsx', {'title_row': 1, 'header_rows': '1'}),
        )
        for output_name, sheet_settings in cases:
            with self.subTest(output=output_name):
                payload = {
                    'sheets': [{'name': 'Manual', 'cells': cells}],
                    'appearance': {'preset': 'default', 'sheets': {'Manual': sheet_settings}},
                }
                child = self.command(
                    'run_xlsx_task.py', '--ai-notice', '--create', output_name,
                    stdin=json.dumps(payload, ensure_ascii=False),
                )
                self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
                result = json.loads(child.stdout)
                self.assertFalse(result['output_written'])
                self.assertFalse((self.cwd / output_name).exists())
                self.assert_clean(result)

    def test_sheet_layout_keys_outside_appearance_have_a_specific_diagnostic(self):
        payload = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Title'}},
                               'merges': ['A1:B1'], 'orientation': 'landscape'}]}
        child = self.command('run_xlsx_task.py', '--ai-notice', '--create', 'invalid-layout.xlsx', stdin=json.dumps(payload))
        self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
        result = json.loads(child.stdout)
        self.assertIn('merges/orientation are not supported inside sheets[]', result['message'])
        self.assertIn('sheets[0].merges', result['message'])
        self.assertIn('supported fields: cells, charts, name, rows, start_cell', result['message'])
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_create_sheet_errors_report_indexed_paths_and_allowed_fields_without_values(self):
        first_sheet = {'name': 'Data', 'cells': {'A1': {'value': 'safe'}}}
        cases = (
            ([first_sheet, []], 'invalid object at sheets[1]'),
            ([first_sheet, {'name': 'Summary', 'cells': {}, 'unknown': 'DO_NOT_ECHO_VALUE'}],
             'unknown field path: sheets[1].unknown'),
        )
        for sheets, path_message in cases:
            with self.subTest(path_message=path_message):
                child = self.command(
                    'run_xlsx_task.py', '--ai-notice', '--create', 'invalid-sheets.xlsx',
                    stdin=json.dumps({'sheets': sheets}, ensure_ascii=False),
                )
                self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
                result = json.loads(child.stdout)
                self.assertIn('Invalid sheets[] object; supported fields:', result['message'])
                self.assertIn(path_message, result['message'])
                self.assertIn('cells, charts, name, rows, start_cell', result['message'])
                self.assertNotIn('DO_NOT_ECHO_VALUE', child.stdout + child.stderr)
                self.assertFalse((self.cwd / 'invalid-sheets.xlsx').exists())
                self.assert_clean(result)

    def assert_clean(self, result):
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertIsNone(result['manifest'])
        self.assertEqual(list(self.cwd.glob('tll-xlsx-task-*')), [])

    def test_documented_static_example_self_check_and_readback(self):
        check = self.command('xlsx_cli.py', 'run', 'check')
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(json.loads(check.stdout)['status'], 'ready')
        code, compact = self.create(verbose=False)
        self.assertEqual(code, 0)
        self.assertEqual(compact['status'], 'calculated_subset')
        self.assertEqual(compact['archive_status'], 'failed')
        self.assertIs(compact['archive_verified'], False)
        self.assertIs(compact['cleanup_complete'], True)
        self.assertIn('archive_user_notice', compact)
        self.assertFalse(compact['archive_verified'])
        self.assertTrue(compact['archive_attempted'])
        self.assertEqual(compact['final_deliverables'], [compact['output']])
        self.assertEqual(compact['reason_code'], 'current_question_id_unavailable')
        self.assertEqual(compact['fallback_reason'], 'missing_router_config')
        self.assertEqual(compact['archive_diagnostics'], [
            {'reason_code': 'missing_router_config', 'message': '缺少宿主归档配置'}])
        self.assertNotIn('warnings', compact)
        self.assertEqual(compact['archive_failures'], [
            {'output': compact['output'], 'reason_code': 'current_question_id_unavailable'}])
        main = self.cwd / compact['output']
        self.assertEqual(compact['sha256'], hashlib.sha256(main.read_bytes()).hexdigest())
        code, result = self.create(output='双表清单-详细回执.xlsx')
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'calculated_subset')
        self.assertEqual(result['formula_count'], 1)
        self.assertEqual(result['issues'], [])
        self.assertTrue(result['output_written'])
        self.assertEqual(result['task_status'], 'completed')
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertIn('Current host questionId is unavailable or invalid; archive not performed',
                      result['delivery']['warnings'])
        self.assert_clean(result)
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'retry'}]})
        retry = self.command('archive_delivery.py', compact['output'], '--sha256', compact['sha256'])
        self.assertEqual(retry.returncode, 0, retry.stdout)
        self.assertEqual(json.loads(retry.stdout)['archive_status'], 'success')
        self.assertEqual((self.cwd / 'output/retry' / main.name).read_bytes(), main.read_bytes())
        read = self.command('xlsx_cli.py', 'run', 'read', result['output'], '--sheet', '清单')
        self.assertEqual(read.returncode, 0, read.stderr)
        data = json.loads(read.stdout)
        self.assertEqual(data['schema_version'], 'tl_xlsx_content_page_v1')
        self.assertEqual(data['projection_revision'], 10)
        self.assertEqual(data['scope']['cell_layout'], 'rows')
        self.assertEqual(data['sheets'][0]['name'], '清单')
        rows = {item['row']: item['cells'] for item in data['items'] if item['kind'] == 'row'}
        self.assertEqual(rows[1]['A'], '编号')
        self.assertEqual(rows[1]['B'], '数量')
        self.assertEqual(rows[2]['A'], '001')
        self.assertEqual(rows[2]['B'], {'t': 'n', 'v': '12', 'fmt': '0'})
        self.assertEqual(sum(len(cols) for cols in rows.values()), 4)
        formulas_book = load_workbook(main, data_only=False)
        self.addCleanup(formulas_book.close)
        self.assertEqual(formulas_book['汇总']['B1'].value, "='清单'!B2*2")
        cached_book = load_workbook(main, data_only=True)
        self.addCleanup(cached_book.close)
        self.assertEqual(cached_book['汇总']['B1'].value, 24)
        summary = self.command('xlsx_cli.py', 'run', 'read', result['output'], '--summary')
        self.assertEqual(summary.returncode, 0, summary.stderr)
        self.assertEqual([sheet['name'] for sheet in json.loads(summary.stdout)['sheets']], ['清单', '汇总', 'AI生成声明'])
        cell_mode = self.command('xlsx_cli.py', 'run', 'read', result['output'], '--sheet', '清单', '--cell-items')
        self.assertEqual(cell_mode.returncode, 0, cell_mode.stderr)
        cell_data = json.loads(cell_mode.stdout)
        cells = {item['cell']: item['data'] for item in cell_data['items'] if item['kind'] == 'cell'}
        self.assertEqual(cells['A2']['value'], '001')
        self.assertEqual(cells['A2']['type'], 'inlineStr')
        self.assertEqual(cells['B2']['value'], '12')
        self.assertEqual(cells['B2']['type'], 'n')
        self.assertEqual(len(cells), 4)

    def workbook_style(self, output, ref):
        namespace = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        with zipfile.ZipFile(self.cwd / output) as package:
            styles = ET.fromstring(package.read('xl/styles.xml'))
            sheet = ET.fromstring(package.read('xl/worksheets/sheet1.xml'))
        cell = sheet.find('.//' + namespace + "c[@r='" + ref + "']")
        style = styles.find(namespace + 'cellXfs')[int(cell.get('s', '0'))]
        return namespace, styles, sheet, style

    def test_documented_example_default_header_style(self):
        code, compact = self.create(verbose=False)
        self.assertEqual(code, 0)
        self.assertEqual(compact['status'], 'calculated_subset')
        self.assertEqual(compact['archive_status'], 'failed')
        self.assertIn('archive_user_notice', compact)
        for ref in ('A1', 'B1'):
            ns, styles, sheet, style = self.workbook_style(compact['output'], ref)
            fill = styles.find(ns + 'fills')[int(style.get('fillId'))]
            self.assertEqual(fill.find(ns + 'patternFill/' + ns + 'fgColor').get('rgb'), 'FFDCEAF7')
            font = styles.find(ns + 'fonts')[int(style.get('fontId'))]
            self.assertIsNotNone(font.find(ns + 'b'))
            self.assertEqual(font.find(ns + 'name').get('val'), '宋体')
            self.assertEqual(font.find(ns + 'color').get('rgb'), 'FF000000')
            border = styles.find(ns + 'borders')[int(style.get('borderId'))]
            self.assertEqual(border.find(ns + 'bottom').get('style'), 'thin')
            self.assertEqual(style.find(ns + 'alignment').get('horizontal'), 'center')
            self.assertIsNotNone(sheet.find(ns + 'cols'))
        self.assertTrue(compact['cleanup_complete'])

    def test_documented_entry_keeps_explicit_style_override(self):
        spec = json.loads(self.spec_text)
        cells = spec['sheets'][0]['cells']
        cells['A1']['style'] = 4
        cells['B1']['style'] = 0
        code, result = self.create(spec)
        self.assertEqual(code, 0)
        for ref, index in (('A1', 4), ('B1', 0)):
            ns, styles, _, style = self.workbook_style(result['output'], ref)
            self.assertEqual(ET.tostring(style), ET.tostring(styles.find(ns + 'cellXfs')[index]))
            self.assertEqual(style.get('fillId'), '0')
            self.assertEqual(style.get('borderId'), '0')
        self.assert_clean(result)

    def test_archived_and_repeated_tasks_keep_previous_file(self):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'quick'}]})
        code, first = self.create()
        self.assertEqual(code, 0)
        self.assertTrue(first['archive_verified'])
        self.assertTrue(first['same_turn_edit_ready'])
        self.assert_clean(first)
        original = (self.cwd / first['output']).read_bytes()
        for question_id in ('quick', 'quick-q2'):
            self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': question_id}]})
            collision = self.command('run_xlsx_task.py', '--ai-notice', '--create', self.output_name, stdin=self.spec_text)
            self.assertEqual(collision.returncode, 1, collision.stdout)
            self.assertIn('already exists', json.loads(collision.stdout)['message'])
        self.assertEqual((self.cwd / first['output']).read_bytes(), original)
        archived = self.cwd / 'output' / 'quick' / self.output_name
        self.assertEqual(archived.read_bytes(), original)
        self.assertEqual(list(archived.parent.iterdir()), [archived])
        self.assertFalse((self.cwd / 'output' / 'quick-q2').exists())
        self.assertEqual(list(self.cwd.glob('*.xlsx')), [self.cwd / self.output_name])

    def test_compact_success_with_external_spec_reports_no_intermediates(self):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'external'}]})
        spec_file = self.cwd / 'spec.json'
        spec_file.write_text(self.spec_text, encoding='utf-8')
        request = {'arguments': ['create', 'spec.json', 'report.xlsx']}
        child = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(request))
        self.assertEqual(child.returncode, 0, child.stderr or child.stdout)
        receipt = json.loads(child.stdout)
        self.assertIs(receipt['archive_verified'], True)
        self.assertIs(receipt['cleanup_complete'], True)
        self.assertEqual(spec_file.read_text(encoding='utf-8'), self.spec_text)
        self.assertEqual(set(path.name for path in self.cwd.iterdir()),
                         {'output', 'report.xlsx', 'spec.json'})

    def test_compact_standalone_conflict_preserves_per_file_reason(self):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'conflict'}]})
        target = self.cwd / 'output/conflict/report.xlsx'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'prior archive')
        spec = json.loads(self.spec_text)
        (self.cwd / 'spec.json').write_text(json.dumps(spec), encoding='utf-8')
        child = self.command('stdlib_xlsx.py', 'create', 'spec.json', 'report.xlsx')
        self.assertEqual(child.returncode, 0, child.stderr)
        result = json.loads(child.stdout)
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertIs(result['cleanup_complete'], True)
        self.assertEqual(result['archive_message'], '归档未完成')
        self.assertEqual(result['archive_failures'], [{'output': 'report.xlsx', 'reason_code': 'archive_conflict'}])
        self.assertEqual(result['sha256'], hashlib.sha256((self.cwd / 'report.xlsx').read_bytes()).hexdigest())
        self.assertEqual(target.read_bytes(), b'prior archive')

    def test_summary_reports_overview_not_values(self):
        _, result = self.create()
        child = self.command('stdlib_xlsx.py', 'read', result['output'], '--summary')
        self.assertEqual(child.returncode, 0, child.stderr)
        data = json.loads(child.stdout)
        self.assertEqual(data['coverage'], 'overview_only_no_cell_values')
        # Source fingerprints can contain the same digits as cell text.
        # Check the parsed worksheet projection, not arbitrary JSON substrings.
        self.assertEqual([sheet['name'] for sheet in data['sheets']], ['清单', '汇总', 'AI生成声明'])
        self.assertEqual(data['sheets'][0]['name'], '清单')
        self.assertEqual(data['sheets'][0]['stored_cells'], 4)
        for sheet in data['sheets']:
            self.assertNotIn('cells', sheet)
            self.assertNotIn('value', sheet)
            self.assertNotIn('001', json.dumps(sheet, ensure_ascii=False))

    def test_formula_partial_keeps_diagnostics_and_cleans(self):
        spec = json.loads(self.spec_text)
        spec['sheets'][0]['cells']['C2'] = {'formula': 'UNSUPPORTED(A2)'}
        code, result = self.create(spec)
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'incomplete')
        self.assertTrue(result['issues'])
        self.assertTrue(result['output_written'])
        self.assertEqual(result['task_status'], 'completed')
        self.assert_clean(result)

if __name__ == '__main__':
    unittest.main()
