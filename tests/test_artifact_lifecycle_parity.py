"""Repository-only guard for frozen runtime sources and tracked local changes."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / 'tools/artifact_lifecycle'
DIGEST_BOUND_FILES = {'archive_delivery.py', 'archive_diagnostics.py', 'artifact_files.py'}


class ParityTests(unittest.TestCase):
    """Verify traced lifecycle code before the independent Skill packages are built."""
    def test_tl_docx_uses_tracked_delivery_copy(self):
        """Compare TL-DOCX archive modules and source hashes with the public runtime."""
        source = BASELINE / 'scripts'
        target = ROOT / 'skills/tl-docx'
        manifest = json.loads((target / 'references/lifecycle-upstream.json').read_text(encoding='utf-8'))
        self.assertEqual({item['file'] for item in manifest['files']},
                         {'archive_delivery.py', 'archive_diagnostics.py', 'artifact_files.py', 'output_location.py', 'router_config.py'})
        for item in manifest['files']:
            with self.subTest(file=item['file']):
                original = (source / item['file']).read_bytes()
                installed = (target / 'scripts' / item['file']).read_bytes()
                self.assertNotIn('local_diff_sha256', item)
                self.assertEqual(original, installed)
                self.assertEqual(hashlib.sha256(installed).hexdigest(), item['installed_sha256'])
                self.assertEqual(hashlib.sha256(original).hexdigest(), item['sha256'])

    def test_recorded_upstream_hashes_match_public_lifecycle_baseline(self):
        """Check the public lifecycle manifest hashes against its current script bytes."""
        metadata = json.loads((BASELINE / 'upstream.json').read_text(encoding='utf-8'))
        self.assertEqual({item['file'] for item in metadata['files']},
                         {'router_config.py', 'output_location.py', 'artifact_files.py',
                          'controlled_cleanup.py', 'cleanup_task.py', 'archive_delivery.py', 'archive_diagnostics.py'})
        for item in metadata['files']:
            with self.subTest(file=item['file']):
                source = (BASELINE / 'scripts' / item['file']).read_bytes()
                self.assertEqual(hashlib.sha256(source).hexdigest(), item['sha256'])

    def test_flat_independent_delivery_copies_and_records_agree(self):
        """Check ET and PPTX archive modules are exact copies with matching provenance."""
        for skill in ('et', 'pptx'):
            metadata = json.loads((ROOT / 'skills' / skill / 'references/lifecycle-upstream.json').read_text())
            self.assertEqual({item['file'] for item in metadata['files']},
                             {'archive_delivery.py', 'archive_diagnostics.py', 'artifact_files.py', 'output_location.py', 'router_config.py'})
            for item in metadata['files']:
                with self.subTest(skill=skill, file=item['file']):
                    source = (BASELINE / 'scripts' / item['file']).read_bytes()
                    installed = (ROOT / 'skills' / skill / 'scripts' / item['file']).read_bytes()
                    self.assertNotIn('local_diff_sha256', item)
                    self.assertEqual(source, installed)
                    self.assertEqual(hashlib.sha256(source).hexdigest(), item['source_sha256'])
                    self.assertEqual(hashlib.sha256(installed).hexdigest(), item['installed_sha256'])

    def test_tl_pptx_tracks_the_shared_archive_runtime(self):
        """Check TL-PPTX uses the same source and installation bytes for archive digest checks."""
        root = ROOT / 'skills/tl-pptx'
        records = json.loads((root / 'references/upstream.json').read_text())['files']
        for name in sorted(DIGEST_BOUND_FILES):
            with self.subTest(file=name):
                relative = 'scripts/' + name
                entry, = [item for item in records if item['target'] == relative]
                original = (BASELINE / relative).read_bytes()
                installed = (root / relative).read_bytes()
                self.assertEqual(installed, (ROOT / 'skills/pptx' / relative).read_bytes())
                self.assertNotIn('local_diff_sha256', entry)
                self.assertEqual(original, installed)
                self.assertEqual(hashlib.sha256(original).hexdigest(), entry['origin']['sha256'])
                self.assertEqual(hashlib.sha256(installed).hexdigest(), entry['sha256'])

    def test_cleanup_copies_are_exact_and_packaged(self):
        """Require TL-PPTX cleanup copies and provenance in the runtime inventory."""
        for name in ('tl-pptx',):
            root = ROOT / 'skills' / name
            relative = 'references/cleanup-upstream.json'
            metadata = json.loads((root / relative).read_text())
            self.assertEqual({item['file'] for item in metadata['files']},
                             {'cleanup_task.py', 'controlled_cleanup.py', 'lifecycle.py'})
            manifest = json.loads((ROOT / 'packaging/runtime-manifests' / f'{name}.json').read_text())
            self.assertIn(relative, manifest['files'])
            for item in metadata['files']:
                with self.subTest(skill=name, file=item['file']):
                    script = 'scripts/' + item['file']
                    source = (BASELINE / script).read_bytes()
                    self.assertIn(script, manifest['files'])
                    self.assertEqual(source, (root / script).read_bytes())
                    self.assertEqual(hashlib.sha256(source).hexdigest(), item['sha256'])
