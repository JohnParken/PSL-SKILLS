"""Verify that scoped XLSX edits preserve formula caches and unrelated package parts."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1]


def read_parts(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


class PreserveCachesTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix='xlsx-preserve-caches-')
        self.addCleanup(self.workspace.cleanup)
        self.task = Path(self.workspace.name)
        self.env = os.environ | {'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [
            {'name': 'questionId', 'value': 'test-preserve-caches'}]})}
        code, result = self.call('run_xlsx_task.py', '--ai-notice', '--create', 'source.xlsx', data={'sheets': [
            {'name': 'Sheet1', 'cells': {'A1': {'value': 'Before'}, 'A2': {'value': 2},
                                        'B2': {'formula': 'A2*3'}}},
            {'name': 'Sheet2', 'cells': {'A1': {'formula': 'Sheet1!B2+1'}}},
        ]})
        self.assertEqual(code, 0, result)
        self.source = self.task / 'source.xlsx'

    def call(self, script, *args, data=None):
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / script), *args],
                                cwd=self.task, env=self.env, capture_output=True, timeout=25,
                                input=json.dumps(data).encode() if data is not None else None)
        return result.returncode, json.loads(result.stdout)

    def request(self, cell, entry, output, *options):
        return {'arguments': ['edit', 'source.xlsx', '@patch', output, *options], 'configs': {
            'patch': {'sheets': [{'name': 'Sheet1', 'cells': {cell: entry}}]}}}

    def test_preserve_caches_uses_normal_archive_and_keeps_all_other_parts(self):
        original = self.source.read_bytes()
        rc, result = self.call('run_xlsx_task.py', '--ai-notice', data=self.request(
            'A1', {'value': 'After'}, 'edited.xlsx', '--preserve-caches'))
        self.assertEqual(rc, 0, result)
        self.assertEqual(result['status'], 'edited')
        self.assertEqual(result['calculation_status'], 'not_run')
        self.assertEqual(result['retained_unverified_formula_cache_count'], 2)
        self.assertIs(result['output_written'], True)
        self.assertIs(result['archive_verified'], True)
        self.assertIs(result['cleanup_complete'], True)
        output = self.task / 'edited.xlsx'
        self.assertEqual(result['sha256'], hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(output.read_bytes(), (self.task / 'output/test-preserve-caches/edited.xlsx').read_bytes())
        self.assertEqual(original, self.source.read_bytes())

        before, after = read_parts(self.source), read_parts(output)
        sheet_name = 'xl/worksheets/sheet1.xml'
        self.assertEqual({k: v for k, v in before.items() if k != sheet_name},
                         {k: v for k, v in after.items() if k != sheet_name})
        s1, s2 = ET.fromstring(before[sheet_name]), ET.fromstring(after[sheet_name])
        target = s2.find('.//{*}c[@r="A1"]/{*}is/{*}t')
        self.assertEqual(target.text, 'After')
        self.assertEqual(ET.tostring(s1.find('.//{*}c[@r="B2"]')),
                         ET.tostring(s2.find('.//{*}c[@r="B2"]')))

    def test_formula_targets_are_rejected_and_default_edit_recalculates(self):
        for ref, item in [('A1', {'formula': '2+2'}), ('B2', {'value': 3})]:
            with self.subTest(ref=ref):
                code, receipt = self.call('run_xlsx_task.py', '--ai-notice', data=self.request(
                    ref, item, 'rejected.xlsx', '--preserve-caches'))
                self.assertEqual(code, 1, receipt)
                self.assertIn('only edits ordinary cells', receipt['message'])
                self.assertFalse((self.task / 'rejected.xlsx').exists())

        code, output = self.call('run_xlsx_task.py', '--ai-notice', data=self.request('A2', {'value': 4}, 'recalculated.xlsx'))
        self.assertEqual(code, 0, output)
        self.assertEqual(output['status'], 'calculated_subset')
        parts = read_parts(self.task / 'recalculated.xlsx')
        first = ET.fromstring(parts['xl/worksheets/sheet1.xml'])
        second = ET.fromstring(parts['xl/worksheets/sheet2.xml'])
        self.assertEqual(first.find('.//{*}c[@r="B2"]/{*}v').text, '12')
        self.assertEqual(second.find('.//{*}c[@r="A1"]/{*}v').text, '13')
