"""End-to-end archive dispatch and compact receipt contract tests."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / 'tl_docx.py'
sys.path.insert(0, str(CLI.parent))
from tl_docx import compact_write_receipt

SPECIFICATION = {'blocks': [{'type': 'title', 'text': '归档回执测试'},
                            {'type': 'paragraph', 'text': '内容'}]}


class ArchiveReceiptTests(unittest.TestCase):
    """Verify real CLI receipts while keeping each archive isolated."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='tl-docx-archive-receipt-')
        self.addCleanup(temporary.cleanup)
        self.task = Path(temporary.name)
        self.base_environment = {key: value for key, value in os.environ.items()
                                 if key != 'ROUTER_CONFIG_VARIABLES'}
        self.base_environment['PATH'] = ''

    @staticmethod
    def router_environment(environment, question_id):
        configured = dict(environment)
        configured['ROUTER_CONFIG_VARIABLES'] = json.dumps({
            'commonParam': [{'name': 'questionId', 'value': question_id}]})
        return configured

    def test_compact_summary_requires_a_complete_file_list(self):
        """Summaries reject incomplete success lists and use bounded failure fields."""
        incomplete = compact_write_receipt({
            'status': 'verified', 'output': 'complete.docx', 'archive_status': 'success',
            'requested_count': 2,
            'files': [{'archive_status': 'copied', 'archive_verified': True}],
        })
        self.assertFalse(incomplete['archive_verified'])

        failure = compact_write_receipt({
            'status': 'verified', 'output': 'failed.docx', 'archive_status': 'failed',
            'requested_count': 1, 'files': [{'archive_status': 'failed', 'error_code': 'copy_error'}],
        })
        self.assertEqual([{'output': 'failed.docx', 'reason_code': 'copy_error'}],
                         failure['archive_failures'])

    def invoke(self, *arguments, environment=None, payload=None, status=0):
        """Run one isolated CLI operation and return decoded stdout JSON."""
        process = subprocess.run(
            [sys.executable, '-I', '-B', str(CLI), *arguments], cwd=self.task,
            env=self.base_environment if environment is None else environment,
            input=None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            capture_output=True, check=False, timeout=30)
        self.assertEqual(status, process.returncode, process.stderr.decode('utf-8'))
        return json.loads(process.stdout)

    def test_missing_router_returns_retryable_compact_receipt(self):
        """A missing host archive destination keeps the verified output and digest."""
        receipt = self.invoke('create', 'retry.docx', payload=SPECIFICATION)
        digest = sha256((self.task / 'retry.docx').read_bytes()).hexdigest()
        self.assertEqual('verified', receipt['status'])
        self.assertEqual(digest, receipt['sha256'])
        self.assertEqual('failed', receipt['archive_status'])
        self.assertFalse(receipt['archive_verified'])
        self.assertTrue(receipt['archive_attempted'])
        self.assertEqual(['retry.docx'], receipt['final_deliverables'])
        self.assertEqual('current_question_id_unavailable', receipt['reason_code'])
        self.assertTrue(receipt['fallback_reason'])
        self.assertEqual([{'output': 'retry.docx', 'reason_code': 'current_question_id_unavailable'}],
                         receipt['archive_failures'])
        self.assertNotIn('files', receipt)
        self.assertNotIn('archive_output', json.dumps(receipt))

    def test_successful_write_receipt_summarizes_complete_archive(self):
        """A complete verified archive is clear in the default compact receipt."""
        environment = self.router_environment(self.base_environment, 'verified-write')
        receipt = self.invoke('create', 'verified.docx', payload=SPECIFICATION, environment=environment)
        self.assertEqual('success', receipt['archive_status'])
        self.assertTrue(receipt['archive_verified'])
        self.assertEqual('归档完成', receipt['archive_message'])
        self.assertTrue(receipt['archive_attempted'])
        self.assertEqual(['verified.docx'], receipt['final_deliverables'])
        self.assertEqual(sha256((self.task / 'verified.docx').read_bytes()).hexdigest(), receipt['sha256'])
        self.assertNotIn('files', receipt)
        self.assertNotIn('archive_output', json.dumps(receipt))

    def test_exact_name_preserves_itemized_archive_conflict(self):
        """A different existing archive is reported without exposing its location."""
        question_id = 'exact-name-conflict'
        environment = self.router_environment(self.base_environment, question_id)
        conflict = self.task / 'output' / question_id / 'exact.docx'
        conflict.parent.mkdir(parents=True)
        conflict.write_bytes(b'an unrelated existing archive')
        receipt = self.invoke('create', 'exact.docx', '--exact-name', payload=SPECIFICATION,
                              environment=environment)
        self.assertEqual('verified', receipt['status'])
        self.assertEqual('failed', receipt['archive_status'])
        self.assertFalse(receipt['archive_verified'])
        self.assertEqual([{'output': 'exact.docx', 'reason_code': 'archive_conflict'}],
                         receipt['archive_failures'])
        self.assertNotIn(str(conflict), json.dumps(receipt))

    def test_archive_retry_accepts_original_publication_digest(self):
        """A later archive retry verifies the exact bytes from the failed attempt."""
        first = self.invoke('create', 'retry.docx', payload=SPECIFICATION)
        source = self.task / 'retry.docx'
        original_digest = sha256(source.read_bytes()).hexdigest()
        self.assertEqual(original_digest, first['sha256'])
        retried = self.invoke('archive', 'retry.docx', '--sha256', first['sha256'],
                              environment=self.router_environment(self.base_environment, 'retry-success'))
        self.assertEqual('success', retried['archive_status'])
        self.assertEqual('copied', retried['files'][0]['archive_status'])
        self.assertEqual(original_digest, retried['files'][0]['sha256'])
        self.assertEqual(source.read_bytes(),
                         (self.task / 'output' / 'retry-success' / 'retry.docx').read_bytes())

    def test_archive_retry_reports_changed_bytes_even_when_document_no_longer_parses(self):
        initial = self.invoke('create', 'retry.docx', payload=SPECIFICATION)
        source = self.task / 'retry.docx'
        source.write_bytes(b'replaced with bytes that are not a Word document')
        environment = self.router_environment(self.base_environment, 'retry-changed')
        receipt = self.invoke('archive', 'retry.docx', '--sha256', initial['sha256'], environment=environment, status=1)
        self.assertEqual(receipt['archive_status'], 'failed')
        self.assertIs(receipt['archive_attempted'], False)
        cause, = receipt['archive_diagnostics']
        self.assertEqual((cause['output'], cause['reason_code']), ('retry.docx', 'archive_digest_mismatch'))
        self.assertIn('原始发布 SHA-256', cause['message'])
        self.assertFalse((self.task / 'output').exists())
        self.assertEqual(source.read_bytes(), b'replaced with bytes that are not a Word document')

    def test_report_output_is_internal_unless_delivery_is_explicit(self):
        """Plain report exports remain internal; --delivery tracks one final file."""
        environment = self.router_environment(self.base_environment, 'report-delivery')
        self.invoke('create', 'source.docx', payload=SPECIFICATION, environment=environment)
        stdout_result = self.invoke('read', 'source.docx')
        plain = self.invoke('read', 'source.docx', '-o', 'internal.json')
        self.assertEqual('exported', plain['status'])
        self.assertEqual('not_required', plain['archive_status'])
        self.assertFalse(plain['archive_attempted'])
        self.assertEqual([], plain['final_deliverables'])
        self.assertFalse((self.task / 'output' / 'report-delivery' / 'internal.json').exists())
        self.assertEqual(stdout_result, json.loads((self.task / 'internal.json').read_bytes()))

        final = self.invoke('read', 'source.docx', '-o', 'final.json', '--delivery', environment=environment)
        self.assertEqual('exported', final['status'])
        self.assertEqual('success', final['archive_status'])
        self.assertTrue(final['archive_attempted'])
        self.assertEqual(['final.json'], final['final_deliverables'])
        self.assertEqual((self.task / 'final.json').read_bytes(),
                         (self.task / 'output' / 'report-delivery' / 'final.json').read_bytes())


if __name__ == '__main__':
    unittest.main()
