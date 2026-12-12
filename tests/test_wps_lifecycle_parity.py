"""Keep the WPS distribution's adaptations to the frozen runtime traceable."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WpsLifecycleParityTests(unittest.TestCase):
    """Compare every WPS lifecycle helper with its recorded source transform."""

    def test_pinned_public_copy(self):
        """Verify exact vendored bytes, source hashes and packaged hashes."""
        metadata = json.loads((ROOT / 'skills/wps/references/lifecycle-upstream.json').read_text(encoding='utf-8'))
        self.assertEqual({item['file'] for item in metadata['files']},
                         {'router_config.py', 'output_location.py', 'artifact_files.py', 'controlled_cleanup.py',
                          'cleanup_task.py', 'archive_delivery.py', 'archive_diagnostics.py'})
        for item in metadata['files']:
            with self.subTest(file=item['file']):
                source = (ROOT / 'tools/artifact_lifecycle/scripts' / item['file']).read_bytes()
                docstring, body = source.decode('utf-8').split('\n', 1)
                expected = docstring + '\nfrom __future__ import annotations\n' + body
                if item['file'] in {'archive_delivery.py', 'cleanup_task.py'}:
                    expected = expected.replace('argparse.ArgumentParser(description=__doc__)', 'argparse.ArgumentParser()', 1)
                for module in ('router_config', 'output_location', 'artifact_files', 'controlled_cleanup', 'archive_diagnostics'):
                    expected = expected.replace('from ' + module + ' import ', 'from .' + module + ' import ')
                installed = (ROOT / 'skills/wps/scripts/_wps_artifact_runtime' / item['file']).read_bytes()
                self.assertNotIn('local_diff_sha256', item)
                self.assertEqual(installed, expected.encode('utf-8'))
                self.assertEqual(hashlib.sha256(source).hexdigest(), item['source_sha256'])
                self.assertEqual(hashlib.sha256(installed).hexdigest(), item['installed_sha256'])
