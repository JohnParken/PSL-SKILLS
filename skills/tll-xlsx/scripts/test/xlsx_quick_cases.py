"""Quick-start regression cases split from the documented-path fixture."""
import hashlib
import json
from pathlib import Path
import unittest
from openpyxl import Workbook
from task_directory import read_fixture


class QuickCasesMixin(unittest.TestCase):
    def test_incomplete_formula_receipts_are_compact_only_after_clean_write(self):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'receipt'}]}
        )
        source = self.cwd / 'input.xlsx'
        book = Workbook()
        sheet = book.active
        sheet.title = 'Data'
        sheet['A1'] = 'original'
        other_sheet = book.create_sheet('Other')
        other_sheet['A1'] = 'other'
        for row in range(2, 415):
            sheet.cell(row=row, column=1, value='=UNSUPPORTED(1)')
            other_sheet.cell(row=row, column=1, value='=UNSUPPORTED(1)')
        book.save(source)
        source_bytes = source.read_bytes()
        patch = {'sheets': [{'name': 'Data', 'cells': {
            'B1': {'value': 'patched'}, 'C1': {'value': '=KEEP_AS_TEXT()'},
        }}]}
        patch_file = self.cwd / 'patch.json'
        patch_file.write_text(json.dumps(patch), encoding='utf-8')

        def assert_incomplete_receipt(result, output, *, compact, archive_status='success'):
            self.assertEqual(result['status'], 'incomplete')
            self.assertEqual(result['input_warnings'], [{
                'code': 'formula_like_literal',
                'message': "This value starts with '=' and will be stored as text; use the 'formula' field if you want it calculated.",
                'count': 1,
                'cells': [{'sheet': 'Data', 'cell': 'C1'}],
            }])
            self.assertEqual(result['output'], output)
            self.assertTrue(result['output_written'])
            self.assertEqual(result['engine'], 'python_decimal_subset')
            self.assertEqual(result['formula_count'], 826)
            self.assertEqual(result['calculated_count'], 0)
            self.assertFalse(result['excel_equivalence_verified'])
            if compact:
                self.assertNotIn('issues', result)
                self.assertEqual(result['issues_summary'], [
                    {'code': 'unsupported', 'count': 826}
                ])
                self.assertEqual(result['omitted_count'], 826)
            else:
                self.assertEqual(len(result['issues']), 826)
                self.assertNotIn('issues_summary', result)
                self.assertNotIn('omitted_count', result)
            if compact:
                archive = result
                self.assertEqual(result['archive_status'], archive_status)
                self.assertEqual(result['archive_verified'], archive_status == 'success')
            else:
                archive = result['delivery']
                self.assertEqual(archive['archive_status'], archive_status)
                self.assertEqual(any(item['archive_verified'] for item in archive['files']), archive_status == 'success')
            self.assertTrue(result['archive_attempted'])
            self.assertEqual(result['final_deliverables'], [output])
            digest = hashlib.sha256((self.cwd / output).read_bytes()).hexdigest()
            self.assertEqual(result['sha256'], digest)
            if archive_status == 'success':
                archived = self.cwd / 'output' / 'receipt' / Path(output).name
                self.assertEqual(archived.read_bytes(), (self.cwd / output).read_bytes())
                self.assertEqual(hashlib.sha256(archived.read_bytes()).hexdigest(), digest)
            output_book = read_fixture(self, self.cwd / output, data_only=False, read_only=True)
            try:
                formulas = [
                    cell for output_sheet in output_book.worksheets
                    for row in output_sheet.iter_rows() for cell in row if cell.data_type == 'f'
                ]
                self.assertEqual(len(formulas), 826)
            finally:
                output_book.close()
            if compact:
                self.assertNotIn('child_execution', result)
            else:
                self.assertIn('issues', result)

        direct = self.command('stdlib_xlsx.py', 'edit', 'input.xlsx', 'patch.json', 'direct.xlsx')
        self.assertEqual(direct.returncode, 2, direct.stderr)
        self.assertLessEqual(len(direct.stdout.encode('utf-8')), 1500)
        direct_result = json.loads(direct.stdout)
        assert_incomplete_receipt(direct_result, 'direct.xlsx', compact=True)
        self.assertEqual(source.read_bytes(), source_bytes)

        task_spec = {
            'script': 'stdlib_xlsx.py',
            'arguments': ['edit', 'input.xlsx', '@patch', 'task.xlsx'],
            'output': 'task.xlsx',
            'configs': {'patch': patch},
        }
        task = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_spec))
        self.assertEqual(task.returncode, 2, task.stderr)
        self.assertLessEqual(len(task.stdout.encode('utf-8')), 1500)
        task_result = json.loads(task.stdout)
        assert_incomplete_receipt(task_result, 'task.xlsx', compact=True)
        self.assertEqual(task_result['task_status'], 'completed')
        self.assertTrue(task_result['cleanup_complete'])
        self.assertNotIn('cleanup', task_result)
        self.assertNotIn('manifest', task_result)
        self.assertNotIn('next_action', task_result)
        self.assertEqual(list(self.cwd.glob('xlsx-task-*')), [])
        self.assertEqual(source.read_bytes(), source_bytes)

        no_config_spec = {
            'script': 'stdlib_xlsx.py',
            'arguments': ['edit', 'input.xlsx', 'patch.json', 'no-config.xlsx'],
            'output': 'no-config.xlsx',
        }
        no_config = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(no_config_spec))
        self.assertEqual(no_config.returncode, 2, no_config.stderr)
        self.assertLessEqual(len(no_config.stdout.encode('utf-8')), 1500)
        no_config_result = json.loads(no_config.stdout)
        assert_incomplete_receipt(no_config_result, 'no-config.xlsx', compact=True)
        self.assertEqual(no_config_result['task_status'], 'no_intermediates')
        self.assertTrue(no_config_result['cleanup_complete'])
        self.assertNotIn('cleanup', no_config_result)
        self.assertNotIn('next_action', no_config_result)

        self.env['ROUTER_CONFIG_VARIABLES'] = ''
        missing_id_spec = dict(task_spec, output='missing-id.xlsx')
        missing_id_spec['arguments'] = ['edit', 'input.xlsx', '@patch', 'missing-id.xlsx']
        missing_id = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(missing_id_spec))
        self.assertEqual(missing_id.returncode, 2, missing_id.stderr)
        self.assertLessEqual(len(missing_id.stdout.encode('utf-8')), 1500)
        missing_id_result = json.loads(missing_id.stdout)
        assert_incomplete_receipt(
            missing_id_result, 'missing-id.xlsx', compact=True, archive_status='failed'
        )
        self.assertEqual(missing_id_result['task_status'], 'completed')
        self.assertTrue(missing_id_result['cleanup_complete'])
        self.assertEqual(missing_id_result['archive_status'], 'failed')
        self.assertFalse(missing_id_result['archive_verified'])
        self.assertEqual(missing_id_result['reason_code'], 'current_question_id_unavailable')
        self.assertEqual(missing_id_result['fallback_reason'], 'missing_router_config')
        self.assertEqual(missing_id_result['archive_failures'], [
            {'output': 'missing-id.xlsx', 'reason_code': 'current_question_id_unavailable'}
        ])
        self.assertNotIn('next_action', missing_id_result)
        self.assertNotIn('cleanup', missing_id_result)
        self.assertNotIn('manifest', missing_id_result)
        self.assertEqual(list(self.cwd.glob('xlsx-task-*')), [])
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'retry-incomplete'}]}
        )
        retry = self.command(
            'archive_delivery.py', missing_id_result['output'], '--sha256', missing_id_result['sha256']
        )
        self.assertEqual(retry.returncode, 0, retry.stdout)
        self.assertEqual(json.loads(retry.stdout)['archive_status'], 'success')
        archived = self.cwd / 'output' / 'retry-incomplete' / missing_id_result['output']
        self.assertEqual(archived.read_bytes(), (self.cwd / missing_id_result['output']).read_bytes())
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'receipt'}]}
        )

        direct_verbose = self.command(
            'stdlib_xlsx.py', 'edit', 'input.xlsx', 'patch.json', 'direct-verbose.xlsx', '--verbose'
        )
        self.assertEqual(direct_verbose.returncode, 2, direct_verbose.stderr)
        direct_verbose_result = json.loads(direct_verbose.stdout)
        assert_incomplete_receipt(direct_verbose_result, 'direct-verbose.xlsx', compact=False)
        self.assertEqual(source.read_bytes(), source_bytes)

        task_cli_verbose_spec = dict(task_spec, output='task-cli-verbose.xlsx')
        task_cli_verbose_spec['arguments'] = ['edit', 'input.xlsx', '@patch', 'task-cli-verbose.xlsx']
        task_cli_verbose = self.command(
            'run_xlsx_task.py', '--ai-notice', '--verbose', stdin=json.dumps(task_cli_verbose_spec)
        )
        self.assertEqual(task_cli_verbose.returncode, 2, task_cli_verbose.stderr)
        task_cli_verbose_result = json.loads(task_cli_verbose.stdout)
        assert_incomplete_receipt(task_cli_verbose_result, 'task-cli-verbose.xlsx', compact=False)
        self.assertEqual(task_cli_verbose_result['task_status'], 'completed')
        self.assert_clean(task_cli_verbose_result)

        task_spec_verbose = dict(task_spec, output='task-spec-verbose.xlsx', verbose=True)
        task_spec_verbose['arguments'] = ['edit', 'input.xlsx', '@patch', 'task-spec-verbose.xlsx']
        task_spec_verbose_result = self.command(
            'run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_spec_verbose)
        )
        self.assertEqual(task_spec_verbose_result.returncode, 2, task_spec_verbose_result.stderr)
        full_task_result = json.loads(task_spec_verbose_result.stdout)
        assert_incomplete_receipt(full_task_result, 'task-spec-verbose.xlsx', compact=False)
        self.assertEqual(full_task_result['task_status'], 'completed')
        self.assert_clean(full_task_result)
        self.assertEqual(source.read_bytes(), source_bytes)
    def test_failed_spec_cleans_without_overwriting_input(self):
        original = self.cwd / 'original.txt'
        original.write_text('protected', encoding='utf-8')
        spec = {
            'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', self.output_name],
            'output': self.output_name, 'inputs': ['original.txt'],
            'configs': {'spec': {**json.loads(self.spec_text), 'unknown': True}},
        }
        child = self.command('run_xlsx_task.py', '--ai-notice', '--verbose', stdin=json.dumps(spec))
        result = json.loads(child.stdout)
        self.assertEqual(child.returncode, 1, child.stderr)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse((self.cwd / spec['output']).exists())
        self.assertEqual(original.read_text(encoding='utf-8'), 'protected')
        self.assert_clean(result)
        self.assertEqual(result['next_action'], 'correct_request_and_start_new_task')
    def test_literal_formula_and_text_identifier_stay_data(self):
        spec = json.loads(self.spec_text)
        cells = spec['sheets'][0]['cells']
        cells['C2'] = {'value': '=SUM(B2:B2)'}
        cells['D2'] = {'value': True}
        code, result = self.create(spec)
        self.assertEqual(code, 0)
        self.assertEqual(result['formula_count'], 1)
        self.assertEqual(result['input_warnings'], [{
            'code': 'formula_like_literal',
            'message': "This value starts with '=' and will be stored as text; use the 'formula' field if you want it calculated.",
            'count': 1,
            'cells': [{'sheet': '清单', 'cell': 'C2'}],
        }])
        self.assert_clean(result)
        read = self.command('xlsx_cli.py', 'run', 'read', result['output'], '--sheet', '清单')
        self.assertEqual(read.returncode, 0)
        data = json.loads(read.stdout)
        rows = {item['row']: item['cells'] for item in data['items'] if item['kind'] == 'row'}
        self.assertEqual(rows[2]['C'], '=SUM(B2:B2)')
        self.assertIs(rows[2]['D'], True)
    def test_formula_like_literal_warnings_are_bounded_and_preserved(self):
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'literal'}]})
        literal_values = [f'=LITERAL_{index}_MUST_NOT_LEAK' for index in range(6)]
        spec = {'sheets': [{
            'name': 'Data',
            'cells': {
                **{f'{chr(65 + index)}1': {'value': value}
                   for index, value in enumerate(literal_values)},
                'G1': {'formula': '=1+1'},
                'H1': {'value': None},
                'I1': {'value': True},
                'J1': {'value': 7},
            },
            'start_cell': 'K1',
            'rows': [[{'value': '=ROW_LITERAL_MUST_NOT_LEAK'}]],
        }]}
        original_spec = json.dumps(spec, ensure_ascii=False)
        expected_warning = [{
            'code': 'formula_like_literal',
            'message': "This value starts with '=' and will be stored as text; use the 'formula' field if you want it calculated.",
            'count': 7,
            'cells': [
                {'sheet': 'Data', 'cell': 'A1'}, {'sheet': 'Data', 'cell': 'B1'},
                {'sheet': 'Data', 'cell': 'C1'}, {'sheet': 'Data', 'cell': 'D1'},
                {'sheet': 'Data', 'cell': 'E1'},
            ],
        }]
        spec_file = self.cwd / 'spec.json'
        spec_file.write_text(original_spec, encoding='utf-8')

        def check_warning(result):
            self.assertEqual(result['input_warnings'], expected_warning)
            self.assertNotIn('LITERAL_0_MUST_NOT_LEAK', json.dumps(result['input_warnings']))
            self.assertNotIn('ROW_LITERAL_MUST_NOT_LEAK', json.dumps(result['input_warnings']))

        direct_create = self.command('stdlib_xlsx.py', 'create', 'spec.json', 'direct-create.xlsx')
        self.assertEqual(direct_create.returncode, 0, direct_create.stderr)
        direct_create_result = json.loads(direct_create.stdout)
        check_warning(direct_create_result)
        self.assertEqual(json.dumps(spec, ensure_ascii=False), original_spec)

        task_create_spec = {
            'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'task-create.xlsx'],
            'output': 'task-create.xlsx', 'configs': {'spec': spec},
        }
        task_create = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_create_spec, ensure_ascii=False))
        self.assertEqual(task_create.returncode, 0, task_create.stderr)
        task_create_result = json.loads(task_create.stdout)
        check_warning(task_create_result)

        direct_verbose = self.command(
            'stdlib_xlsx.py', 'create', 'spec.json', 'direct-verbose-create.xlsx', '--verbose'
        )
        self.assertEqual(direct_verbose.returncode, 0, direct_verbose.stderr)
        check_warning(json.loads(direct_verbose.stdout))
        task_verbose_spec = dict(task_create_spec, output='task-verbose-create.xlsx', verbose=True)
        task_verbose_spec['arguments'] = ['create', '@spec', 'task-verbose-create.xlsx']
        task_verbose = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_verbose_spec, ensure_ascii=False))
        self.assertEqual(task_verbose.returncode, 0, task_verbose.stderr)
        check_warning(json.loads(task_verbose.stdout))

        created = read_fixture(self, self.cwd / direct_create_result['output'], data_only=False)
        try:
            sheet = created['Data']
            for index, value in enumerate(literal_values, 1):
                self.assertEqual(sheet.cell(row=1, column=index).value, value)
                self.assertEqual(sheet.cell(row=1, column=index).data_type, 's')
            self.assertEqual(sheet['G1'].value, '=1+1')
            self.assertEqual(sheet['G1'].data_type, 'f')
            self.assertIsNone(sheet['H1'].value)
            self.assertIs(sheet['I1'].value, True)
            self.assertEqual(sheet['J1'].value, 7)
            self.assertEqual(sheet['K1'].value, '=ROW_LITERAL_MUST_NOT_LEAK')
            self.assertEqual(sheet['K1'].data_type, 's')
        finally:
            created.close()

        calculate = self.command(
            'stdlib_xlsx.py', 'calculate', 'direct-create.xlsx', 'calculate-only.xlsx'
        )
        self.assertEqual(calculate.returncode, 0, calculate.stderr)
        self.assertNotIn('input_warnings', json.loads(calculate.stdout))

        patch = {'sheets': [{'name': 'Data', 'cells': {
            'L1': {'value': '=EDIT_LITERAL_MUST_NOT_LEAK'},
            'M1': {'formula': '=G1+1'},
        }}]}
        patch_file = self.cwd / 'patch.json'
        patch_file.write_text(json.dumps(patch), encoding='utf-8')
        edit_warning = [{
            'code': 'formula_like_literal',
            'message': "This value starts with '=' and will be stored as text; use the 'formula' field if you want it calculated.",
            'count': 1,
            'cells': [{'sheet': 'Data', 'cell': 'L1'}],
        }]
        direct_edit = self.command(
            'stdlib_xlsx.py', 'edit', 'direct-create.xlsx', 'patch.json', 'direct-edit.xlsx'
        )
        self.assertEqual(direct_edit.returncode, 0, direct_edit.stderr)
        self.assertEqual(json.loads(direct_edit.stdout)['input_warnings'], edit_warning)

        task_edit_spec = {
            'script': 'stdlib_xlsx.py',
            'arguments': ['edit', 'task-create.xlsx', '@patch', 'task-edit.xlsx'],
            'output': 'task-edit.xlsx', 'configs': {'patch': patch},
        }
        task_edit = self.command('run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_edit_spec, ensure_ascii=False))
        self.assertEqual(task_edit.returncode, 0, task_edit.stderr)
        self.assertEqual(json.loads(task_edit.stdout)['input_warnings'], edit_warning)

        direct_verbose_edit = self.command(
            'stdlib_xlsx.py', 'edit', 'direct-create.xlsx', 'patch.json', 'direct-verbose-edit.xlsx', '--verbose'
        )
        self.assertEqual(direct_verbose_edit.returncode, 0, direct_verbose_edit.stderr)
        self.assertEqual(json.loads(direct_verbose_edit.stdout)['input_warnings'], edit_warning)
        task_verbose_edit_spec = dict(task_edit_spec, output='task-verbose-edit.xlsx', verbose=True)
        task_verbose_edit_spec['arguments'] = [
            'edit', 'task-create.xlsx', '@patch', 'task-verbose-edit.xlsx'
        ]
        task_verbose_edit = self.command(
            'run_xlsx_task.py', '--ai-notice', stdin=json.dumps(task_verbose_edit_spec, ensure_ascii=False)
        )
        self.assertEqual(task_verbose_edit.returncode, 0, task_verbose_edit.stderr)
        self.assertEqual(json.loads(task_verbose_edit.stdout)['input_warnings'], edit_warning)

        edited = read_fixture(self, self.cwd / 'direct-edit.xlsx', data_only=False)
        try:
            self.assertEqual(edited['Data']['A1'].value, literal_values[0])
            self.assertEqual(edited['Data']['L1'].value, '=EDIT_LITERAL_MUST_NOT_LEAK')
            self.assertEqual(edited['Data']['L1'].data_type, 's')
            self.assertEqual(edited['Data']['M1'].value, '=G1+1')
            self.assertEqual(edited['Data']['M1'].data_type, 'f')
        finally:
            edited.close()
    def test_rows_bare_formula_like_string_still_requires_explicit_value_or_formula(self):
        spec = {'sheets': [{'name': 'Data', 'rows': [['=1+1']]}]}
        (self.cwd / 'bare-row.json').write_text(json.dumps(spec), encoding='utf-8')
        child = self.command('stdlib_xlsx.py', 'create', 'bare-row.json', 'rejected.xlsx')
        self.assertEqual(child.returncode, 1)
        result = json.loads(child.stdout)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Ambiguous formula-like string at Data!A1', result['message'])
        self.assertNotIn('input_warnings', result)
        self.assertFalse((self.cwd / 'rejected.xlsx').exists())
