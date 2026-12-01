"""Filename-only publication contracts, using an independent task cwd."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from task_directory import TaskDirectory
from stdlib_xlsx import Workbook
from xlsx_tabular import export_table
from xlsx_cli import Session
from run_xlsx_task import run_task

SCRIPTS = Path(__file__).resolve().parents[1]
SPEC = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 7}}}]}

class OutputFilenameTests(unittest.TestCase):
    def setUp(self):
        self.task = TaskDirectory()
        self.addCleanup(self.task.cleanup)
        Path('nested').mkdir()
        Workbook.create(SPEC).save('source.xlsx')

    def invalid_names(self, suffix='xlsx'):
        name = 'result.' + suffix
        return ('./' + name, 'nested/' + name, 'nested/../' + name,
                '../' + name, str(Path(name).resolve()), 'C:\\' + name,
                'C:' + name, '\\\\server\\share\\' + name)

    def test_workbook_api_rejects_raw_paths_and_keeps_inputs(self):
        before = Path('source.xlsx').read_bytes()
        for name in self.invalid_names():
            with self.subTest(name=name), self.assertRaises(ValueError):
                Workbook.create(SPEC).save(name)
        for alias in ('symbolic.xlsx', 'hard.xlsx'):
            if alias.startswith('symbolic'):
                Path(alias).symlink_to('source.xlsx')
            else:
                os.link('source.xlsx', alias)
            with self.assertRaises(ValueError):
                Workbook.load('source.xlsx').save(alias)
        self.assertEqual(Path('source.xlsx').read_bytes(), before)
        self.assertFalse(Path('result.xlsx').exists())
        self.assertEqual(list(Path('nested').iterdir()), [])

    def test_csv_public_api_rejects_paths(self):
        for name in self.invalid_names('csv'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                export_table('source.xlsx', name, 'Data')
        export_table('source.xlsx', '表 格.csv', 'Data')
        self.assertTrue(Path('表 格.csv').is_file())

    def test_runner_rejects_declared_and_command_paths_before_configs(self):
        for name in self.invalid_names():
            for declared, argument in ((name, name), ('result.xlsx', name), (name, 'result.xlsx')):
                with self.subTest(declared=declared, argument=argument), self.assertRaises(ValueError):
                    run_task({'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', argument],
                              'output': declared, 'configs': {'spec': SPEC}})
        self.assertFalse(any(Path('.').glob('xlsx-task-*')))
        self.assertFalse(Path('result.xlsx').exists())

    def test_stdlib_create_edit_and_calculate_allow_short_envelopes(self):
        create_code, create = run_task({
            'arguments': ['create', '@spec', 'created.xlsx'],
            'configs': {'spec': SPEC},
        })
        self.assertEqual(create_code, 0, create)
        self.assertEqual(create['output'], 'created.xlsx')
        self.assertEqual(Workbook.load('created.xlsx').cells['Data']['A1']['value'], 7)

        edit_code, edit = run_task({
            'arguments': ['edit', 'source.xlsx', '@patch', 'edited.xlsx'],
            'configs': {'patch': {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 9}}}]}},
        })
        self.assertEqual(edit_code, 0, edit)
        self.assertEqual(edit['output'], 'edited.xlsx')
        self.assertEqual(Workbook.load('edited.xlsx').cells['Data']['A1']['value'], 9)
        self.assertEqual(Workbook.load('source.xlsx').cells['Data']['A1']['value'], 7)

        calculate_code, calculate = run_task({
            'script': 'stdlib_xlsx.py',
            'arguments': ['calculate', 'source.xlsx', 'calculated.xlsx'],
        })
        self.assertEqual(calculate_code, 0, calculate)
        self.assertEqual(calculate['output'], 'calculated.xlsx')
        self.assertEqual(Workbook.load('calculated.xlsx').cells['Data']['A1']['value'], 7)
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))

    def test_optional_envelope_fields_do_not_weaken_output_validation(self):
        requests = (
            {'arguments': ['read', 'source.xlsx']},
            {'arguments': ['create', '@spec', 'created.xlsx'], 'configs': {'spec': SPEC},
             'output': './created.xlsx'},
            {'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'created.xlsx'],
             'configs': {'spec': SPEC}, 'output': 'different.xlsx'},
            {'arguments': ['create', '@spec', '../created.xlsx'], 'configs': {'spec': SPEC}},
            {'script': 'xlsx_tabular.py', 'arguments': ['import', 'source.xlsx', 'tabular.xlsx']},
            {'script': None, 'arguments': ['create', '@spec', 'created.xlsx'], 'configs': {'spec': SPEC}},
            {'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'created.xlsx'],
             'configs': {'spec': SPEC}, 'output': None},
        )
        for request in requests:
            with self.subTest(request=request), self.assertRaises(ValueError):
                run_task(request)
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))
        self.assertFalse(Path('created.xlsx').exists())
        self.assertFalse(Path('different.xlsx').exists())
        self.assertFalse(Path('../created.xlsx').exists())

    def test_json_cli_publish_rejects_paths(self):
        from xlsx_cli_protocol import PROTOCOL, dumps, loads
        for name in self.invalid_names():
            requests = [('create', {'spec': SPEC}), ('publish', {'handle': 0, 'output': name})]
            raw = b''.join(dumps({'protocol': PROTOCOL, 'id': i, 'operation': op, 'parameters': p}) + b'\n'
                           for i, (op, p) in enumerate(requests))
            child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'serve'],
                                   input=raw, capture_output=True)
            replies = [loads(line) for line in child.stdout.splitlines()]
            self.assertTrue(replies[0]['ok'])
            self.assertFalse(replies[1]['ok'])
        self.assertFalse(Path('result.xlsx').exists())
