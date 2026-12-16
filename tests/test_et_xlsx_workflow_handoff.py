# SPDX-License-Identifier: MIT
"""Cross-skill handoff tests: et (--profile full --output) -> tll-xlsx workflow."""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ET_ROOT = ROOT / 'skills' / 'et'
XLSX_SCRIPTS = ROOT / 'skills' / 'tll-xlsx' / 'scripts'
sys.path[:0] = [str(ET_ROOT / 'scripts' / 'test'), str(XLSX_SCRIPTS)]

from stdlib_xlsx import Workbook
from xlsx_cli_protocol import PROTOCOL, dumps, loads
from test_wps_biff5 import formula, label, number, synthetic_cfb as biff5_cfb, workbook as biff5_workbook
from test_wps_biff8 import cell as biff8_cell, rec as biff8_rec, workbook as biff8_workbook
from test_wps_cfb import synthetic_cfb as biff8_cfb


class EtXlsxWorkflowHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        interpreter = os.environ.get('TLL_XLSX_TEST_PYTHON') or sys.executable
        if not Path(interpreter).is_absolute() or not os.access(interpreter, os.X_OK):
            raise unittest.SkipTest('A usable interpreter with the pinned TLL-XLSX dependencies is unavailable')
        probe = subprocess.run(
            [interpreter, '-I', '-B', '-c',
             'import json, openpyxl, pandas\n'
             'print(json.dumps('
             '{"openpyxl": openpyxl.__version__, "pandas": pandas.__version__}))'],
            capture_output=True, check=False, text=True, timeout=20,
        )
        if probe.returncode:
            raise unittest.SkipTest('The selected interpreter cannot import the pinned TLL-XLSX dependencies')
        dependencies = json.loads(probe.stdout)
        if dependencies != {'openpyxl': '3.0.7', 'pandas': '2.3.3'}:
            raise unittest.SkipTest('The selected interpreter does not provide openpyxl==3.0.7 and pandas==2.3.3')
        cls.tll_python = interpreter

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='et-xlsx-handoff-')
        self.previous = Path.cwd()
        os.chdir(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, self.previous)

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    @staticmethod
    def run_et(*args):
        return subprocess.run(
            [sys.executable, '-I', '-B', str(ET_ROOT / 'scripts' / 'et_cli.py'), *args],
            capture_output=True, text=True, timeout=60, check=False,
        )

    def run_tll_xlsx(self, script, *args, stdin=None, env=None):
        return subprocess.run(
            [self.tll_python, '-I', '-B', str(XLSX_SCRIPTS / script), *args],
            input=stdin, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    def _create_target(self):
        Workbook.create({'sheets': [{'name': 'Target', 'cells': {
            'A1': {'value': 'Key'}, 'B1': {'value': 'Amount'},
            'A2': {'value': '0001'},
        }}]}).save('target.xlsx')

    def test_et_full_json_ooxml_biff8_biff5_handoff_and_cleanup(self):
        self._create_target()

        # 1. BIFF5 synthetic .et -> et_cli.py run --profile full --output biff5.json
        biff5_cells = label(b'Key', 0, 0) + label(b'Amount', 0, 1) + label(b'0001', 1, 0) + number(12.5, 1, 1)
        Path('biff5.et').write_bytes(biff5_cfb({'Book': biff5_workbook(biff5_cells, codepages=(1252,))}))

        # Register temp intermediate JSON via xlsx_lifecycle.py before creating it.
        reg = self.run_tll_xlsx(
            'xlsx_lifecycle.py', 'plan', 'cleanup.json',
            '--file', 'biff5.json', '--protect', 'biff5.et', '--protect', 'target.xlsx',
            '--deliverable', 'filled.xlsx', '--deliverable', 'audit.json',
        )
        self.assertEqual(reg.returncode, 0, reg.stdout + reg.stderr)

        exp = self.run_et('run', 'biff5.et', '--profile', 'full', '--output', 'biff5.json')
        self.assertIn(exp.returncode, (0, 3), exp.stdout + exp.stderr)
        manifest = json.loads(exp.stdout)
        self.assertEqual(manifest['schema_version'], 'et_output_manifest_v1')
        self.assertEqual(manifest['source_schema_version'], 'biff5_readonly_v1')

        # Partial BIFF5 source must require accept_partial=True; once accepted, apply succeeds.
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'old': {
                'path': 'biff5.json',
                'sha256': self.digest('biff5.json'),
                'sheet': 'S',
                'range': 'A1:B2',
                'header_rows': '1',
                'keys': ['A'],
                'unit': '元',
                'period': '2026-12',
                'repeated_keys': 'reject',
                'accept_partial': True,
            }},
            'target': {
                'path': 'target.xlsx',
                'sha256': self.digest('target.xlsx'),
                'sheet': 'Target',
                'range': 'A1:B2',
                'header_rows': '1',
                'keys': ['A'],
                'columns': [{'column': 'B', 'metric': 'total', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'total', 'source': 'old', 'operation': 'sum', 'measure': 'B', 'basis': 'sum ET BIFF5'}],
        }

        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'et-handoff'}]})}
        apply_res = self.run_tll_xlsx(
            'run_xlsx_task.py', '--ai-notice-cell', 'Target', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            stdin=json.dumps(plan, ensure_ascii=False), env=env,
        )
        self.assertEqual(apply_res.returncode, 3, apply_res.stdout + apply_res.stderr)
        receipt = json.loads(apply_res.stdout)
        self.assertEqual(receipt['status'], 'partial')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertEqual(Workbook.load('filled.xlsx').cells['Target']['B2']['value'], Decimal('12.50'))

        # Seal and clean up the intermediate biff5.json.
        seal = self.run_tll_xlsx('xlsx_lifecycle.py', 'seal', 'cleanup.json', '--outcome', 'success', '--verified', '--archive-status', 'success')
        self.assertEqual(seal.returncode, 0, seal.stdout + seal.stderr)
        clean = self.run_tll_xlsx('xlsx_lifecycle.py', 'clean', 'cleanup.json')
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.assertFalse(Path('biff5.json').exists())
        self.assertTrue(Path('biff5.et').is_file())
        self.assertTrue(Path('filled.xlsx').is_file())

    def _verify_new_delivery(self):
        raw = Path('biff8.json').read_bytes()
        sheet = json.loads(raw)['sheets'][0]
        cells = sheet['cells']
        spec = {'sheets': [{'name': sheet['name'], 'cells': {
            'A2': {'value': cells['A2']['value']}, 'B2': {'value': Decimal(cells['B2']['value'])}}}]}
        name = '新建报表.xlsx'
        requests = [('extract', {'raw': raw}), ('create', {'spec': spec}), ('calculate', {'handle': 1}),
                    ('publish', {'handle': 1, 'output': name, 'ai_notice_cell': ['S', 'D1'],
                                 'protected_inputs': ['biff8.ett', 'biff8.json']})]
        frames = b''.join(dumps({'protocol': PROTOCOL, 'id': index, 'operation': op, 'parameters': params}) + b'\n'
                          for index, (op, params) in enumerate(requests))
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'created'}]})
        child = self.run_tll_xlsx('xlsx_cli.py', 'serve', stdin=frames.decode(),
                                  env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(child.returncode, 0, child.stderr)
        replies = [loads(line) for line in child.stdout.encode().splitlines()]
        self.assertEqual(len(replies), len(requests))
        self.assertTrue(all(reply['ok'] for reply in replies), replies[-1])
        receipt = replies[-1]['result']
        self.assertTrue(receipt['delivery_complete'])
        self.assertTrue(receipt['archive_verified'])
        self.assertFalse(receipt['delivery_required'])
        self.assertEqual(receipt['final_deliverables'], [name])
        archive = Path('output/created')
        self.assertEqual(list(archive.iterdir()), [archive / name])
        self.assertEqual(self.digest(name), receipt['sha256'])
        self.assertEqual(self.digest(archive / name), receipt['sha256'])
        self.assertEqual(Path('biff8.json').read_bytes(), raw)
        # This fixture amount (99.5) is exactly representable as a JSON number.
        spec['sheets'][0]['cells']['B2']['value'] = float(cells['B2']['value'])
        runner = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice', '--create', 'report.xlsx',
                                   stdin=json.dumps(spec), env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(runner.returncode, 0, runner.stdout + runner.stderr)
        self.assertTrue(json.loads(runner.stdout)['archive_verified'])
        self.assertEqual(self.digest('report.xlsx'), self.digest(archive / 'report.xlsx'))
        self.assertEqual(Workbook.load(archive / 'report.xlsx').cells['AI生成声明']['A1']['value'], '本内容由AI生成，仅供参考。')
        from openpyxl import load_workbook
        book = load_workbook(archive / name, read_only=True)
        try:
            self.assertEqual(book.sheetnames, ['S'])
            self.assertEqual(book['S']['A2'].value, '0001')
            self.assertEqual(book['S']['B2'].value, 99.5)
            self.assertEqual(book['S']['D1'].value, '本内容由AI生成，仅供参考。')
        finally:
            book.close()

    def test_et_biff8_and_content_page_rejection(self):
        self._create_target()
        records = b''.join([
            biff8_rec(0x00FD, biff8_cell(0, 0) + struct.pack('<I', 0)),
            biff8_rec(0x00FD, biff8_cell(0, 1) + struct.pack('<I', 1)),
            biff8_rec(0x00FD, biff8_cell(1, 0) + struct.pack('<I', 2)),
            biff8_rec(0x0203, biff8_cell(1, 1) + struct.pack('<d', 99.5)),
        ])
        Path('biff8.ett').write_bytes(biff8_cfb({'Workbook': biff8_workbook([records], strings=['Key', 'Amount', '0001'], names=['S'])}))

        # Full JSON export succeeds and is accepted by the sole XLSX workflow provider.
        original = self.digest('biff8.ett')
        exp = self.run_et('run', 'biff8.ett', '--profile', 'full', '--output', 'biff8.json')
        self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
        digest = json.loads(exp.stdout)['output']['sha256']
        args = ['--ai-notice-cell', 'S', 'D1', '--from-et', 'biff8.ett', 'direct.xlsx', '--expected-sha256']
        rejected = self.run_tll_xlsx('run_xlsx_task.py', *args, '0' * 64)
        self.assertEqual(rejected.returncode, 1)
        self.assertFalse(Path('direct.xlsx').exists())
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'direct'}]})
        direct = self.run_tll_xlsx('run_xlsx_task.py', *args, original, env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        receipt = json.loads(direct.stdout)
        self.assertTrue(receipt['business_content_verified'])
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['values'], 4)
        self.assertEqual(self.digest('direct.xlsx'), self.digest('output/direct/direct.xlsx'))
        copied = Workbook.load('output/direct/direct.xlsx').cells['S']
        self.assertEqual(copied['A2']['value'], '0001')
        self.assertEqual(copied['B2']['value'], Decimal('99.5'))
        self.assertEqual(self.digest('biff8.json'), digest)
        self._verify_new_delivery()
        self.assertEqual(self.digest('biff8.ett'), original)
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'b8': {
                'path': 'biff8.json', 'sha256': self.digest('biff8.json'),
                'sheet': 'S', 'range': 'A1:B2', 'header_rows': '1', 'keys': ['A'],
                'unit': '元', 'period': '2026-12', 'repeated_keys': 'reject',
            }},
            'target': {
                'path': 'target.xlsx', 'sha256': self.digest('target.xlsx'),
                'sheet': 'Target', 'range': 'A1:B2', 'header_rows': '1', 'keys': ['A'],
                'columns': [{'column': 'B', 'metric': 'total', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'total', 'source': 'b8', 'operation': 'sum', 'measure': 'B', 'basis': 'sum BIFF8'}],
        }
        plan_res = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(plan_res.returncode, 0, plan_res.stdout + plan_res.stderr)
        self.assertEqual(json.loads(plan_res.stdout)['write_count'], 1)

        # Paged content JSON (et_content_page_v1) must be rejected by the XLSX workflow.
        page_res = self.run_et('run', 'biff8.ett')
        self.assertEqual(page_res.returncode, 0)
        Path('paged.json').write_text(page_res.stdout, encoding='utf-8')
        plan['sources']['b8'].update(path='paged.json', sha256=self.digest('paged.json'))
        bad = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stdout)['status'], 'failed')

        # BIFF5 missing formula cache is still rejected even with accept_partial=True.
        b5_formula = label(b'Key', 0, 0) + label(b'Amount', 0, 1) + label(b'0001', 1, 0) + formula(b'\x00\x00\x00\x00\x00\x00\xff\xff', 1, 1)
        Path('b5f.et').write_bytes(biff5_cfb({'Book': biff5_workbook(b5_formula, codepages=(1252,))}))
        self.assertIn(self.run_et('run', 'b5f.et', '--profile', 'full', '--output', 'b5f.json').returncode, (0, 3))
        plan['sources']['b8'].update(path='b5f.json', sha256=self.digest('b5f.json'), accept_partial=True, formulas='cached')
        bad_cache = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(bad_cache.returncode, 1)


if __name__ == '__main__':
    unittest.main()
