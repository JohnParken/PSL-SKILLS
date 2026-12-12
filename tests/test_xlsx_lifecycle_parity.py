"""Repository guard for the explicit XLSX vendoring transformation."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class XlsxParityTests(unittest.TestCase):
    """Compare the TLL-XLSX copy with the upstream lifecycle baseline."""

    def test_public_runtime_matches_pinned_xlsx_copy(self):
        """Verify exact vendored bytes and both sides of the hash record."""
        skill = 'tll-xlsx'
        records = json.loads((ROOT / 'skills' / skill / 'references/lifecycle-upstream.json').read_text())
        for item in records['files']:
            with self.subTest(skill=skill, file=item['file']):
                source = (ROOT / 'tools/artifact_lifecycle/scripts' / item['file']).read_text()
                docstring, body = source.split('\n', 1)
                expected = docstring + '\nfrom __future__ import annotations\n' + body
                if item['file'] in {'archive_delivery.py', 'cleanup_task.py'}:
                    expected = expected.replace('argparse.ArgumentParser(description=__doc__)', 'argparse.ArgumentParser()', 1)
                for module in ('router_config', 'output_location', 'artifact_files', 'controlled_cleanup', 'archive_diagnostics'):
                    expected = expected.replace('from ' + module + ' import ', 'from .' + module + ' import ')
                actual = (ROOT / 'skills' / skill / 'scripts/_artifact_runtime' / item['file']).read_bytes()
                self.assertNotIn('local_diff_sha256', item)
                self.assertEqual(actual, expected.encode())
                self.assertEqual(hashlib.sha256(source.encode()).hexdigest(), item['source_sha256'])
                self.assertEqual(hashlib.sha256(actual).hexdigest(), item['installed_sha256'])
