"""Public entry publication failures must not erase verified deliverables."""
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tl_guard import ContractError
from tl_pptx import run_artifact
from tl_workspace import private_workspace


class ArtifactRunnerTests(unittest.TestCase):
    """Verify prepublication refusal and truthful postpublication failure."""

    def setUp(self):
        self.original = Path.cwd()
        self.workspace = tempfile.TemporaryDirectory()
        os.chdir(self.workspace.name)

    def tearDown(self):
        os.chdir(self.original)
        self.workspace.cleanup()

    def test_existing_output_stops_before_producer(self):
        Path('existing.json').write_bytes(b'original')
        producer = Mock()
        with self.assertRaises(ContractError):
            run_artifact('existing.json', '.json', [], producer)
        producer.assert_not_called()
        self.assertEqual(Path('existing.json').read_bytes(), b'original')

    def test_archive_failure_keeps_verified_bytes(self):
        with patch('archive_delivery.archive_delivery', side_effect=KeyError('fixture')):
            result, code = run_artifact('analysis.json', '.json', ['source.pptx'],
                                        lambda: (b'{"slide_count":1}', {'structural_validation': 'passed'}))
        self.assertEqual(code, 3)
        self.assertEqual(result['status'], 'verified')
        self.assertTrue(result['publication']['published'])
        self.assertEqual(result['archive']['archive_status'], 'failed')
        self.assertTrue(result['archive_attempted'])
        self.assertEqual(result['final_deliverables'], ['analysis.json'])
        self.assertFalse(result['archive_verified'])
        self.assertTrue(result['cleanup_complete'])
        self.assertEqual(Path('analysis.json').read_bytes(), b'{"slide_count":1}')

    def test_archive_receives_original_input_protection_and_output_digest(self):
        staged_input = None

        def produce():
            nonlocal staged_input
            with private_workspace(prefix='tl-test-') as workspace:
                staged_input = workspace / 'owned.txt'
                staged_input.write_bytes(b'staged input')
            return b'fixture bytes', {'validation': 'fixture'}

        def success(outputs, *, protected_inputs, expected_sha256):
            self.assertEqual(staged_input.read_bytes(), b'staged input')
            return {
                'archive_contract': 'archive-delivery-v2', 'archive_status': 'success',
                'requested_count': len(outputs), 'completed_count': len(outputs), 'failed_count': 0,
                'files': [{'output': name, 'archive_status': 'copied', 'archive_verified': True,
                           'sha256': expected_sha256} for name in outputs],
            }

        with patch(
            'archive_delivery.archive_delivery',
            side_effect=success,
        ) as archive:
            result, code = run_artifact('bundle.zip', '.zip', ['source.pptx'], produce)
        self.assertEqual(code, 0)
        self.assertEqual(result['publication']['file'], 'bundle.zip')
        self.assertTrue(result['archive_verified'])
        self.assertTrue(result['archive_attempted'])
        self.assertEqual(result['final_deliverables'], ['bundle.zip'])
        self.assertEqual(result['sha256'], sha256(b'fixture bytes').hexdigest())
        self.assertTrue(result['cleanup_complete'])
        self.assertFalse(staged_input.parent.exists())
        archive.assert_called_once_with(['bundle.zip'], protected_inputs=['source.pptx'],
                                        expected_sha256=sha256(b'fixture bytes').hexdigest())


if __name__ == '__main__':
    unittest.main()
