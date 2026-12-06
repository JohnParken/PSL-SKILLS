"""Verify the installed compute command with the openpyxl 3.0.7 profile."""
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import openpyxl

ROOT = Path(__file__).resolve().parents[4]


class TestLegacyCompute(unittest.TestCase):
    """Build and run the actual legacy distribution."""

    def test_legacy_runtime_compute(self):
        self.assertEqual(openpyxl.__version__, '3.0.7')
        with tempfile.TemporaryDirectory() as directory:
            task = Path(directory)
            loader = spec_from_file_location('legacy_compute_packager', ROOT / 'tools/package_skills.py')
            packager = module_from_spec(loader)
            loader.loader.exec_module(packager)
            archive = task / 'skill.zip'
            packager.build_package(ROOT / 'skills/tll-xlsx', archive)
            with ZipFile(archive) as package:
                package.extractall(task / 'install')
            book = openpyxl.Workbook()
            book.active.append(['代码', '余额'])
            book.active.append(['001', 0.1])
            book.active.append(['001', 0.2])
            book.save(task / 'test.xlsx')
            query = {'schema_version': 'tabular_compute_v1', 'from': 'detail',
                     'sources': {'detail': {'file': 'test.xlsx', 'sheet': 'Sheet', 'range': 'A1:B3', 'header_rows': 1}},
                     'group_by': ['代码'], 'aggregates': {'余额': {'op': 'sum', 'column': '余额'}},
                     'output': {'layout': 'keyed', 'key_by': ['代码']}}
            entry = task / 'install/tll-xlsx/scripts/run_xlsx_task.py'
            run = subprocess.run([sys.executable, '-I', '-B', str(entry), 'compute'], cwd=task, input=json.dumps(query),
                                 capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(json.loads(run.stdout)['by_key']['["001"]']['values']['余额']['raw'], '0.3')


if __name__ == '__main__':
    unittest.main()
