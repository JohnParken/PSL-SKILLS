"""End-to-end archive dispatch and compact receipt contract tests."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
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

    def invoke_with_archive_replacement_failure(self, archive_relative, *arguments, environment=None, payload=None):
        """Inject one failure at the OS archive replacement boundary in the CLI process."""
        hook = textwrap.dedent("""\
            import errno, os, pathlib, sys
            sys.path.insert(0, sys.argv.pop(1))
            target = pathlib.Path.cwd() / sys.argv.pop(1)
            import tl_docx
            original_replace = os.replace
            injected = []

            def fail_archive_replace(source, destination, *args, **kwargs):
                destination_path = pathlib.Path(destination)
                if not destination_path.is_absolute():
                    destination_path = pathlib.Path.cwd() / destination_path
                if destination_path == target:
                    injected.append(destination_path)
                    print('archive-replacement-failure-injected', file=sys.stderr)
                    raise OSError(errno.EIO, 'test-only archive replacement failure')
                return original_replace(source, destination, *args, **kwargs)

            os.replace = fail_archive_replace
            try:
                status = tl_docx.main()
            finally:
                os.replace = original_replace
            if len(injected) != 1:
                print('archive replacement injection did not trigger exactly once', file=sys.stderr)
                sys.exit(97)
            sys.exit(status)
            """)
        process = subprocess.run(
            [sys.executable, '-I', '-B', '-c', hook, str(CLI.parent), archive_relative, *arguments],
            cwd=self.task,
            env=self.base_environment if environment is None else environment,
            input=None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            capture_output=True, check=False, timeout=30)
        self.assertEqual(0, process.returncode, process.stderr.decode('utf-8'))
        self.assertIn(b'archive-replacement-failure-injected', process.stderr)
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
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertTrue(receipt['cleanup_complete'])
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

    def test_two_editors_reading_same_revision_cannot_lose_the_first_update(self):
        """Pause after the old Word package was read; commit a second writer before resuming."""
        environment = self.router_environment(self.base_environment, 'concurrent')
        self.invoke('create', 'report.docx', payload={'blocks': [{'type': 'paragraph', 'text': 'first'}]},
                    environment=environment)
        def operation(text):
            return {'operations': [{'type': 'replace_run_text', 'paragraph_index': 0, 'run_index': 0,
                                    'expected_text': 'first', 'expected_run_text': 'first', 'text': text}]}
        hook = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import tl_docx as cli; "
                "original = cli.write_document; "
                "cli.write_document = lambda *args: (print('snapshot-ready', flush=True), original(*args))[1]; "
                "sys.exit(cli.main())")
        with subprocess.Popen([sys.executable, '-I', '-B', '-c', hook, str(CLI.parent),
                               'edit', 'report.docx'], cwd=self.task, env=environment, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as paused:
            try:
                import selectors
                with selectors.DefaultSelector() as poll:
                    poll.register(paused.stdout, selectors.EVENT_READ)
                    self.assertTrue(poll.select(timeout=20))
                self.assertEqual(paused.stdout.readline().strip(), b'snapshot-ready')
                self.invoke('edit', 'report.docx', payload=operation('winner'), environment=environment)
                saved = (self.task / 'report.docx').read_bytes()
                output, errors = paused.communicate(json.dumps(operation('stale')).encode(), timeout=20)
                self.assertNotEqual(paused.returncode, 0)
                self.assertIn(b'conflict', (output + errors).lower())
                self.assertEqual((self.task / 'report.docx').read_bytes(), saved)
                self.assertEqual((self.task / 'output/concurrent/report.docx').read_bytes(), saved)
                self.assertEqual([p.name for p in self.task.glob('*.docx')], ['report.docx'])
            finally:
                if paused.poll() is None:
                    paused.kill()

    def test_host_handoff_copies_only_previous_primary_to_fresh_task(self):
        first = self.task
        self.invoke('create', 'report.docx', payload=SPECIFICATION,
                    environment=self.router_environment(self.base_environment, 'q1'))
        original = (first / 'report.docx').read_bytes()
        with tempfile.TemporaryDirectory(prefix='tl-docx-handoff-') as fresh:
            self.task = Path(fresh)
            (self.task / 'report.docx').write_bytes(original)
            receipt = self.invoke('replace', 'report.docx', payload={
                'replacements': [{'old': '内容', 'new': '第二轮正文'}]},
                environment=self.router_environment(self.base_environment, 'q2'))
            self.assertEqual(receipt['output'], 'report_第2版.docx')
            self.assertTrue(receipt['archive_verified'])
            self.assertEqual((self.task / 'report.docx').read_bytes(), original)
            changed = (self.task / receipt['output']).read_bytes()
            self.assertNotEqual(changed, original)
            self.assertEqual((self.task / 'output/q2' / receipt['output']).read_bytes(), changed)
            self.assertEqual((first / 'output/q1/report.docx').read_bytes(), original)
            self.task = first

    def test_repeated_same_name_create_versions_without_overwriting(self):
        """Independent creates sharing a requested name retain both primary and archived files."""
        environment = self.router_environment(self.base_environment, 'create-name-versions')
        first_spec = {'blocks': [{'type': 'paragraph', 'text': '第一份独立创建'}]}
        second_spec = {'blocks': [{'type': 'paragraph', 'text': '第二份独立创建'}]}
        first = self.invoke('create', '同名.docx', payload=first_spec, environment=environment)
        first_path = self.task / '同名.docx'
        first_bytes = first_path.read_bytes()

        second = self.invoke('create', '同名.docx', payload=second_spec, environment=environment)
        self.assertEqual('同名_第2版.docx', second['output'])
        self.assertEqual(first_bytes, first_path.read_bytes())
        second_path = self.task / '同名_第2版.docx'
        second_bytes = second_path.read_bytes()

        archive = self.task / 'output' / 'create-name-versions'
        self.assertEqual(['同名.docx', '同名_第2版.docx'], sorted(path.name for path in archive.iterdir()))
        self.assertEqual(first_bytes, (archive / '同名.docx').read_bytes())
        self.assertEqual(second_bytes, (archive / '同名_第2版.docx').read_bytes())
        self.assertEqual('success', first['archive_status'])
        self.assertTrue(first['archive_verified'])
        self.assertEqual('success', second['archive_status'])
        self.assertTrue(second['archive_verified'])

    def test_continuous_edits_update_owned_file_and_version_across_question_ids(self):
        """Two edits accumulate in each turn; a later turn versions the prior file."""
        q1_env = self.router_environment(self.base_environment, 'docx-q1')
        initial = {'blocks': [{'type': 'paragraph', 'text': '版本化正文'}]}
        created = self.invoke('create', '报告.docx', payload=initial, environment=q1_env)
        self.assertEqual('报告.docx', created['output'])

        first_text = '版本化正文 第一轮修改'
        first_edit = self.invoke('edit', '报告.docx', '报告.docx', payload={'operations': [
            {'type': 'replace_run_text', 'paragraph_index': 0, 'expected_text': '版本化正文',
             'run_index': 0, 'expected_run_text': '版本化正文', 'text': first_text},
        ]}, environment=q1_env)
        self.assertEqual('报告.docx', first_edit['output'])

        q1_final_text = first_text + ' 第二轮修改'
        q1_final = self.invoke('edit', '报告.docx', payload={'operations': [
            {'type': 'replace_run_text', 'paragraph_index': 0, 'expected_text': first_text,
             'run_index': 0, 'expected_run_text': first_text, 'text': q1_final_text},
        ]}, environment=q1_env)
        self.assertEqual('报告.docx', q1_final['output'])
        q1_path = self.task / '报告.docx'
        q1_bytes = q1_path.read_bytes()
        q1_archive = self.task / 'output' / 'docx-q1' / '报告.docx'
        self.assertEqual(q1_bytes, q1_archive.read_bytes())
        self.assertEqual('success', q1_final['archive_status'])
        self.assertTrue(q1_final['archive_verified'])
        self.assertIn(q1_final_text, json.dumps(self.invoke('read', '报告.docx'), ensure_ascii=False))

        q2_env = self.router_environment(self.base_environment, 'docx-q2')
        third_text = q1_final_text + ' 第三轮修改'
        first_q2_edit = self.invoke('edit', '报告.docx', '报告.docx', payload={'operations': [
            {'type': 'replace_run_text', 'paragraph_index': 0, 'expected_text': q1_final_text,
             'run_index': 0, 'expected_run_text': q1_final_text, 'text': third_text},
        ]}, environment=q2_env)
        self.assertEqual('报告_第2版.docx', first_q2_edit['output'])
        q2_path = self.task / first_q2_edit['output']

        q2_final_text = third_text + ' 第四轮修改'
        q2_final = self.invoke('edit', first_q2_edit['output'], payload={'operations': [
            {'type': 'replace_run_text', 'paragraph_index': 0, 'expected_text': third_text,
             'run_index': 0, 'expected_run_text': third_text, 'text': q2_final_text},
        ]}, environment=q2_env)
        self.assertEqual(first_q2_edit['output'], q2_final['output'])
        q2_bytes = q2_path.read_bytes()
        q2_archive = self.task / 'output' / 'docx-q2' / first_q2_edit['output']
        self.assertEqual(q2_bytes, q2_archive.read_bytes())
        self.assertEqual('success', q2_final['archive_status'])
        self.assertTrue(q2_final['archive_verified'])
        self.assertIn(q2_final_text, json.dumps(self.invoke('read', first_q2_edit['output']), ensure_ascii=False))

        self.assertEqual(q1_bytes, q1_path.read_bytes())
        self.assertEqual(q1_bytes, q1_archive.read_bytes())

    def test_sequential_edit_archive_failure_retries_latest_digest_in_new_question(self):
        """A failed same-turn archive keeps its prior copy; Q2 can archive the latest publication."""
        q1_env = self.router_environment(self.base_environment, 'receipt-business-q1')
        initial_date = '会议日期：待定'
        initial_place = '会议地点：待定'
        initial_contact = '联系人：待定'
        created = self.invoke('create', 'report.docx', payload={'blocks': [
            {'type': 'paragraph', 'text': initial_date},
            {'type': 'paragraph', 'text': initial_place},
            {'type': 'paragraph', 'text': initial_contact},
        ]}, environment=q1_env)
        self.assertEqual('success', created['archive_status'])
        self.assertTrue(created['archive_verified'])

        def replacement(index, previous, updated):
            return {'operations': [{
                'type': 'replace_run_text', 'paragraph_index': index,
                'expected_text': previous, 'run_index': 0, 'expected_run_text': previous,
                'text': updated,
            }]}

        final_date = '会议日期：2026年12月4日'
        date_edit = self.invoke('edit', 'report.docx', '--expected-input-sha256', created['sha256'], 'report.docx',
                                payload=replacement(0, initial_date, final_date), environment=q1_env)
        self.assertEqual('report.docx', date_edit['output'])
        self.assertEqual('success', date_edit['archive_status'])

        final_place = '会议地点：北京'
        place_edit = self.invoke('edit', 'report.docx', '--expected-input-sha256', date_edit['sha256'],
                                 payload=replacement(1, initial_place, final_place), environment=q1_env)
        self.assertEqual('report.docx', place_edit['output'])
        self.assertEqual('success', place_edit['archive_status'])

        main = self.task / 'report.docx'
        q1_archive = self.task / 'output' / 'receipt-business-q1' / 'report.docx'
        previous_bytes = main.read_bytes()
        previous_digest = sha256(previous_bytes).hexdigest()
        self.assertEqual(previous_digest, place_edit['sha256'])
        self.assertEqual(previous_bytes, q1_archive.read_bytes())
        previous_content = json.dumps(self.invoke('read', 'report.docx'), ensure_ascii=False)
        for text in (final_date, final_place, initial_contact):
            self.assertIn(text, previous_content)

        stale = self.invoke('edit', 'report.docx', '--expected-input-sha256', created['sha256'],
                            payload=replacement(2, initial_contact, '联系人：李四'),
                            environment=q1_env, status=1)
        self.assertEqual('error', stale['status'])
        self.assertEqual(previous_bytes, main.read_bytes())
        self.assertEqual(previous_bytes, q1_archive.read_bytes())

        final_contact = '联系人：张三'
        latest = self.invoke_with_archive_replacement_failure(
            'output/receipt-business-q1/report.docx', 'edit', 'report.docx',
            '--expected-input-sha256', place_edit['sha256'],
            payload=replacement(2, initial_contact, final_contact), environment=q1_env)
        latest_bytes = main.read_bytes()
        latest_digest = sha256(latest_bytes).hexdigest()
        self.assertEqual('report.docx', latest['output'])
        self.assertEqual(latest_digest, latest['sha256'])
        self.assertFalse(latest['archive_verified'])
        self.assertNotEqual(previous_digest, latest_digest)
        self.assertEqual(previous_bytes, q1_archive.read_bytes())
        self.assertEqual(previous_digest, sha256(q1_archive.read_bytes()).hexdigest())

        latest_content = json.dumps(self.invoke('read', 'report.docx'), ensure_ascii=False)
        for text in (final_date, final_place, final_contact):
            self.assertIn(text, latest_content)
        self.assertNotIn(initial_contact, latest_content)
        self.assertNotIn(final_contact, previous_content)

        q2_env = self.router_environment(self.base_environment, 'receipt-business-q2')
        master_before_retry = main.read_bytes()
        retried = self.invoke('archive', 'report.docx', '--sha256', latest['sha256'], environment=q2_env)
        q2_archive = self.task / 'output' / 'receipt-business-q2' / 'report.docx'
        self.assertEqual('success', retried['archive_status'])
        self.assertEqual(master_before_retry, main.read_bytes())
        self.assertEqual(master_before_retry, q2_archive.read_bytes())
        self.assertEqual(previous_bytes, q1_archive.read_bytes())
        self.assertEqual(['report.docx'], sorted(path.name for path in self.task.glob('*.docx')))


if __name__ == '__main__':
    unittest.main()
