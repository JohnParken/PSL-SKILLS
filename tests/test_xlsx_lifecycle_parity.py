"""Repository guard for the explicit XLSX vendoring transformation."""
import hashlib
from difflib import unified_diff
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class XlsxParityTests(unittest.TestCase):
    def test_public_runtime_matches_pinned_xlsx_copy(self):
        for skill in ('xlsx', 'tl-xlsx'):
            records = json.loads((ROOT / 'skills' / skill / 'references/lifecycle-upstream.json').read_text())
            local_files = {item['file'] for item in records['files'] if 'local_diff_sha256' in item}
            self.assertEqual(local_files, {'artifact_files.py', 'archive_delivery.py'} if skill == 'tl-xlsx' else set())
            for item in records['files']:
                with self.subTest(skill=skill, file=item['file']):
                    source = (ROOT / 'tools/artifact_lifecycle/scripts' / item['file']).read_text()
                    expected = 'from __future__ import annotations\n' + source
                    for module in ('router_config', 'output_location', 'artifact_files', 'controlled_cleanup'):
                        expected = expected.replace('from ' + module + ' import ', 'from .' + module + ' import ')
                    actual = (ROOT / 'skills' / skill / 'scripts/_artifact_runtime' / item['file']).read_bytes()
                    if 'local_diff_sha256' in item:
                        delta = ''.join(unified_diff(expected.splitlines(keepends=True),
                                                     actual.decode().splitlines(keepends=True)))
                        self.assertTrue(delta)
                        self.assertEqual(hashlib.sha256(delta.encode()).hexdigest(), item['local_diff_sha256'])
                    else:
                        self.assertEqual(actual, expected.encode())
                    self.assertEqual(hashlib.sha256(source.encode()).hexdigest(), item['source_sha256'])
                    self.assertEqual(hashlib.sha256(actual).hexdigest(), item['installed_sha256'])
