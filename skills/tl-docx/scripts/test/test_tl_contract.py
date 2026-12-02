"""Synthetic stable-error and complete-continuation public contract tests."""

import errno
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.oxml import OxmlElement

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tl_docx
from tl_contract import ContractError, failure, read_continuation
from tl_package import Package


def replay(flags, source):
    """Use the public argument vector verbatim, protecting the original source."""
    return ['read', *flags, '--', source]


def package_data(long=False):
    """Create nonprivate DOCX input from an independently known text sequence."""
    document = Document()
    document.add_heading("--Section 'quoted' ; $(not-a-command) 中文", level=1)
    for index in range(60):
        document.add_paragraph(f'Paragraph {index}: ' + '测试 α " \u005c' * (1500 if long and index == 0 else 12))
    raw = io.BytesIO()
    document.save(raw)
    return raw.getvalue()


class ContinuationTests(unittest.TestCase):
    """Exercise the real isolated CLI and reconstruct each next request."""

    def setUp(self):
        task = tempfile.TemporaryDirectory(prefix='tl-contract-')
        self.addCleanup(task.cleanup)
        self.task = Path(task.name)
        self.source = "-report 'quoted' ; $(not-a-command) 中文.docx"
        self.data = package_data()
        (self.task / self.source).write_bytes(self.data)

    def invoke(self, argv, status=0):
        """Capture actual process bytes and check that stdout is one JSON value."""
        result = subprocess.run([sys.executable, '-I', '-B', str(Path(tl_docx.__file__)), *argv],
                                cwd=self.task, capture_output=True, check=False, timeout=30)
        self.assertEqual(status, result.returncode, result.stderr.decode())
        return json.loads(result.stdout), result

    def first(self, options=None, budget=3500):
        return self.invoke(['read', '--max-output-bytes=' + str(budget), *(options or []), '--', self.source])

    def test_recommended_budget_preserves_unbounded_default_and_replays(self):
        """The skill recipe is bounded without changing existing API defaults."""
        expected, process = self.invoke(['read', '--', self.source])
        self.assertGreater(len(process.stdout), 12000)
        self.assertFalse(expected['has_more'])
        page, process = self.first(budget=12000)
        self.assertTrue(page['has_more'])
        collected = []
        next_start = 0
        while True:
            self.assertEqual(page['start'], next_start)
            self.assertLessEqual(len(process.stdout), 12000)
            collected.extend(page['records'])
            next_start = page['end']
            if not page['has_more']:
                break
            self.assertIn('--max-output-bytes=12000', page['next_arguments'])
            page, process = self.invoke(replay(page['next_arguments'], self.source))
        self.assertEqual(collected, expected['records'])
        self.assertEqual(next_start, expected['total'])

    def test_all_pages_replay_special_source_and_preserve_content(self):
        expected, _ = self.invoke(['read', '--', self.source])
        page, process = self.first()
        records = []
        while True:
            self.assertLessEqual(len(process.stdout), 3500)
            records.extend(page['records'])
            self.assertNotIn('continuation', page)
            self.assertNotIn('next_cursor', page)
            if not page['has_more']:
                self.assertIsNone(page['next_arguments'])
                break
            request = page['next_arguments']
            self.assertEqual(request[-2], '--cursor')
            self.assertNotIn(self.source, request)
            self.assertNotIn(str(self.task), json.dumps(request))
            page, process = self.invoke(replay(request, self.source))
        self.assertEqual(records, expected['records'])
        self.assertEqual((self.task / self.source).read_bytes(), self.data)
        self.assertEqual([self.source], [item.name for item in self.task.iterdir()])

    def test_full_and_selected_section_roundtrip(self):
        for options in (['--full'], ['--body-only', '--revisions=all',
                         "--section=--Section 'quoted' ; $(not-a-command) 中文", '--section-occurrence=1']):
            with self.subTest(options=options):
                expected, _ = self.invoke(['read', *options, '--', self.source])
                page, _ = self.first(options, budget=6500)
                records = list(page['records'])
                self.assertTrue(page['has_more'])
                while page['has_more']:
                    page, process = self.invoke(replay(page['next_arguments'], self.source))
                    self.assertLessEqual(len(process.stdout), 6500)
                    records.extend(page['records'])
                self.assertEqual(expected['records'], records)

    def test_cache_missing_rebuild_current_token_and_terminal_release(self):
        page, _ = self.first(['--cache'])
        first_token = page['cache']['token']
        self.assertIn('--cache-token=' + first_token, page['next_arguments'])
        # Remove only the explicitly registered test cache via the public API.
        self.invoke(['release-cache', first_token])
        page, _ = self.invoke(replay(page['next_arguments'], self.source))
        self.assertEqual(page['cache']['status'], 'rebuilt_missing')
        self.assertNotEqual(page['cache']['token'], first_token)
        self.assertIn('--cache-token=' + page['cache']['token'], page['next_arguments'])
        request = [flag for flag in page['next_arguments'] if not flag.startswith('--max-output-bytes=')]
        terminal, _ = self.invoke(replay(['--max-output-bytes=32768', *request], self.source))
        self.assertFalse(terminal['has_more'])
        self.assertIsNone(terminal['next_arguments'])
        self.assertEqual(terminal['cache']['status'], 'released')
        self.assertEqual([self.source], [item.name for item in self.task.iterdir()])

    def test_default_read_applies_32k_budget_and_export_returns_full(self):
        """Default stdout is bounded and explicit export retains all records."""
        long_doc = Document()
        for index in range(180):
            long_doc.add_paragraph(f'Paragraph {index}: ' + '合同条款内容测试文本_' * 10)
        buf = io.BytesIO()
        long_doc.save(buf)
        (self.task / self.source).write_bytes(buf.getvalue())

        failure, full_proc = self.invoke(['read', '--all-content', '--', self.source], status=1)
        self.assertEqual(failure['error_code'], 'output_budget_exceeded')
        self.assertLessEqual(len(full_proc.stdout), 32768)
        exported, _ = self.invoke(['read', '-o', 'full.json', '--', self.source])
        self.assertEqual(exported['status'], 'exported')
        export = self.task / 'full.json'
        self.assertGreater(export.stat().st_size, 32768)
        expected = json.loads(export.read_bytes())
        self.assertFalse(expected['has_more'])
        export.unlink()

        page, process = self.invoke(['read', '--', self.source])
        self.assertLessEqual(len(process.stdout), 32768)
        self.assertTrue(page['has_more'])
        self.assertNotIn('next_cursor', page)
        self.assertNotIn('continuation', page)
        self.assertIn('--max-output-bytes=32768', page['next_arguments'])
        resume = [arg for arg in page['next_arguments'] if not arg.startswith('--max-output-bytes=')]
        receipt, _ = self.invoke(['read', *resume, '-o', 'next.json', '--', self.source])
        self.assertEqual('exported', receipt['status'])
        exported_page = self.task / 'next.json'
        self.assertGreater(exported_page.stat().st_size, 12000)
        self.assertLessEqual(exported_page.stat().st_size, 32768)
        resumed = json.loads(exported_page.read_bytes())
        self.assertEqual(page['end'], resumed['start'])
        self.assertEqual(expected['records'][resumed['start']:resumed['end']], resumed['records'])

        collected = list(page['records'])
        while page['has_more']:
            page, process = self.invoke(replay(page['next_arguments'], self.source))
            self.assertLessEqual(len(process.stdout), 32768)
            collected.extend(page['records'])
        self.assertEqual(collected, expected['records'])

        exported, _ = self.invoke(['read', '-o', 'full.json', '--', self.source])
        self.assertEqual(exported['status'], 'exported')
        exported_payload = json.loads((self.task / 'full.json').read_text(encoding='utf-8'))
        self.assertFalse(exported_payload['has_more'])
        self.assertEqual(exported_payload['records'], expected['records'])
        (self.task / 'full.json').unlink()

        for bad in (['read', '--all-content', '--max-output-bytes=12000', '--', self.source],
                    ['read', '--all-content', '--full', '--', self.source],
                    ['read', '--all-content', '-o', 'bad.json', '--', self.source]):
            self.invoke(bad, status=2)

    def test_summary_stdout_is_capped_and_preserves_all_headings(self):
        headings = [f'标题 {index}: ' + '合同条款测试文本' * 18 for index in range(110)]
        document = Document()
        for title in headings:
            document.add_heading(title, level=1)
        body = document.add_paragraph('Body outside the summary')
        body.add_run()._r.append(OxmlElement('w:object'))
        document.save(self.task / self.source)

        exported, _ = self.invoke(['read', '--summary', '-o', 'summary.json', '--', self.source])
        self.assertEqual(exported['status'], 'exported')
        summary_file = self.task / 'summary.json'
        self.assertGreater(summary_file.stat().st_size, 32768)
        expected = json.loads(summary_file.read_bytes())
        self.assertEqual([item['text'] for item in expected['records']], headings)
        self.assertEqual(expected['status'], 'partial')
        self.assertIn('embedded_object_not_decoded', {issue['code'] for issue in expected['issues']})

        invalid, process = self.invoke(replay(['--summary', '--max-output-bytes=65536'], self.source), status=2)
        self.assertEqual(invalid['error_code'], 'invalid_arguments')
        self.assertLessEqual(len(process.stdout), 32768)
        for flags, budget in ((['--cache'], 32768), (['--max-output-bytes=12000'], 12000)):
            with self.subTest(flags=flags):
                page, process = self.invoke(replay(['--summary', *flags], self.source))
                self.assertTrue(page['has_more'])
                records = []
                while True:
                    self.assertLessEqual(len(process.stdout), budget)
                    self.assertEqual(page['start'], len(records))
                    self.assertGreater(page['end'], page['start'])
                    self.assertEqual(page['total'], len(headings))
                    for field in ('status', 'sha256', 'issues', 'coverage', 'summary'):
                        self.assertEqual(page[field], expected[field], field)
                    records.extend(page['records'])
                    self.assertEqual(page['end'], len(records))
                    if not page['has_more']:
                        self.assertIsNone(page['next_arguments'])
                        if '--cache' in flags:
                            self.assertEqual(page['cache']['status'], 'released')
                        break
                    self.assertIn(f'--max-output-bytes={budget}', page['next_arguments'])
                    self.assertIn('--summary', page['next_arguments'])
                    page, process = self.invoke(replay(page['next_arguments'], self.source))
                self.assertEqual(records, expected['records'])
        self.assertCountEqual([item.name for item in self.task.iterdir()], [self.source, 'summary.json'])

    def test_summary_oversized_record_can_be_fragmented_at_effective_budget(self):
        title = '超长标题' * 4000
        document = Document()
        document.add_heading(title, level=1)
        document.save(self.task / self.source)
        page, process = self.invoke(replay(['--summary'], self.source))
        self.assertTrue(page['has_more'])
        fragments = []
        while True:
            self.assertLessEqual(len(process.stdout), 32768)
            self.assertEqual(page['source_record_total'], 1)
            fragments.extend(page['records'])
            if not page['has_more']:
                self.assertIsNone(page['next_arguments'])
                break
            self.assertIn('--max-output-bytes=32768', page['next_arguments'])
            page, process = self.invoke(replay(page['next_arguments'], self.source))
        self.assertTrue(all(item['type'] == 'record_fragment' for item in fragments))
        self.assertTrue(fragments[-1]['final_fragment'])
        record = ''.join(item['json_fragment'] for item in fragments)
        self.assertEqual(sha256(record.encode('utf-8')).hexdigest(), fragments[-1]['source_sha256'])
        self.assertEqual(json.loads(record)['text'], title)

    def test_summary_oversized_diagnostics_return_a_bounded_error(self):
        document = Document()
        for _ in range(400):
            document.add_paragraph().add_run()._r.append(OxmlElement('w:object'))
        document.save(self.task / self.source)

        for flags in ([], ['--fragment-records', '--max-output-bytes=32768']):
            with self.subTest(flags=flags):
                failure, process = self.invoke(replay(['--summary', *flags], self.source), status=1)
                self.assertLessEqual(len(process.stdout), 32768)
                self.assertEqual(failure['error_code'], 'output_budget_exceeded')
                self.assertNotIn('next_arguments', failure)

    def test_long_record_fragments_lossless_with_cache_rebuild(self):
        (self.task / self.source).write_bytes(package_data(long=True))
        exported, _ = self.invoke(['read', '-o', 'fragment-reference.json', '--', self.source])
        self.assertEqual(exported['status'], 'exported')
        export = self.task / 'fragment-reference.json'
        expected = json.loads(export.read_bytes())
        export.unlink()
        page, process = self.first(['--fragment-records', '--cache'], budget=6500)
        self.assertTrue(page['has_more'])
        self.invoke(['release-cache', page['cache']['token']])
        pieces, pages = [], 0
        while True:
            self.assertLessEqual(len(process.stdout), 6500)
            pieces.extend(page['records'])
            if not page['has_more']:
                break
            request = list(page['next_arguments'])
            # Rebuild missing cache, then switch to stateless parsing and back.
            cache_flag = next((flag for flag in request if flag.startswith('--cache-token=')), None)
            if pages == 1 and cache_flag:
                self.invoke(['release-cache', cache_flag.split('=', 1)[1]])
                request.remove(cache_flag)
            if pages == 2:
                request.append('--cache')
            page, process = self.invoke(replay(request, self.source))
            pages += 1
        self.assertGreater(pages, 3)
        rebuilt, pending = [], ''
        for record in pieces:
            if record['type'] != 'record_fragment':
                self.assertEqual(pending, '')
                rebuilt.append(record)
                continue
            self.assertEqual(len(pending), record['character_start'])
            pending += record['json_fragment']
            if record['final_fragment']:
                self.assertEqual(sha256(pending.encode()).hexdigest(), record['source_sha256'])
                rebuilt.append(json.loads(pending))
                pending = ''
        self.assertEqual(pending, '')
        self.assertEqual(rebuilt, expected['records'])
        self.assertEqual([self.source], [item.name for item in self.task.iterdir()])

    def test_source_and_option_mismatch_remain_rejected(self):
        page, _ = self.first()
        request = page['next_arguments']
        result, _ = self.invoke(replay(['--details', *request], self.source), status=1)
        self.assertEqual(result['error_code'], 'cursor_mismatch')
        self.assertFalse(result['retryable'])
        document = Document()
        document.add_paragraph('Different source')
        document.save(self.task / self.source)
        result, _ = self.invoke(replay(request, self.source), status=1)
        self.assertEqual(result['error_code'], 'cursor_mismatch')

    def test_tiny_budget_returns_bounded_actionable_error(self):
        result, process = self.invoke(['read', '--max-output-bytes=512', '--cache', '--', self.source], status=1)
        self.assertLessEqual(len(process.stdout), 512)
        self.assertEqual(result['error_code'], 'output_budget_exceeded')
        self.assertTrue(result['retryable'])
        self.assertEqual(result['next_action']['action'], 'increase_budget_or_fragment')
        self.assertEqual([self.source], [item.name for item in self.task.iterdir()])

    def test_huge_parameter_metadata_fails_without_truncated_json(self):
        heading = '界' * 4000
        document = Document()
        document.add_heading(heading, level=1)
        for _ in range(10):
            document.add_paragraph('Body')
        document.save(self.task / self.source)
        result, process = self.invoke(['read', '--section=' + heading, '--max-output-bytes=512', '--', self.source], status=1)
        self.assertLessEqual(len(process.stdout), 512)
        self.assertEqual(result['error_code'], 'output_budget_exceeded')
        self.assertNotIn('continuation', result)

    def test_usage_errors_are_safe_json_exit_two(self):
        for args in ([], ['read', '--unknown=/private/not-public'], ['read', '--max-output-bytes=no', '--', self.source]):
            with self.subTest(args=args):
                result, process = self.invoke(args, status=2)
                self.assertEqual(result['error_code'], 'invalid_arguments')
                self.assertNotIn(b'/private/not-public', process.stdout + process.stderr)
                self.assertFalse(result['retryable'])

    def test_details_view_conflict_explains_how_to_select_edit_locations(self):
        for view in ('--headings', '--full'):
            with self.subTest(view=view):
                result, _ = self.invoke(['read', view, '--details', '--', self.source], status=2)
                self.assertEqual(result['error_code'], 'invalid_arguments')
                self.assertEqual(result['next_action']['action'], 'choose_read_view')
                self.assertIn('--paragraph-range START:END --details', result['error'])
                self.assertIn('Remove --details', result['error'])

    def test_missing_file_does_not_expose_path(self):
        result, process = self.invoke(['read', 'missing/input.docx'], status=1)
        self.assertEqual(result['error_code'], 'input_unavailable')
        self.assertNotIn(b'missing/input', process.stdout + process.stderr)


class ContractUnitTests(unittest.TestCase):
    """Check all selectors and frame boundaries independent of file parsing."""

    def test_options_replay_without_shell_or_loss(self):
        variants = [
            ['--details', '--body-only', '--revisions=all', '--paragraph-range=1:3'],
            ['--report', '--table-header=1:2', '--include-related'],
            ['--compact-json', '--tables=rows', '--table-header=1:2'],
            ['--format=structure', '--xml-part=word/document.xml', '--xml-part=word/header1.xml'],
            ['--summary'], ['--headings'], ['--full'],
            ['--fragment-records', '--max-output-bytes=6500'],
        ]
        for options in variants:
            args = tl_docx.arguments(['read', *options, '--', "-a ' ; $.docx"])
            request = read_continuation(args, args.max_output_bytes or 12000)
            restored = tl_docx.arguments(replay([*request, '--cursor', 'cursor-value'], args.source))
            for key, value in vars(args).items():
                if key not in ('cursor', 'max_output_bytes'):
                    self.assertEqual(value, getattr(restored, key), (key, options))

    def test_every_page_counts_continuation_and_terminal_omits_it(self):
        request = ['--max-output-bytes=512']
        records = [{'text': str(i) * 60} for i in range(20)]
        result = tl_docx.page({'status': 'ok'}, records, 512, None, 'bind', request)
        self.assertLessEqual(len(tl_docx.encode(result)), 512)
        self.assertGreater(result['end'], result['start'])
        terminal = tl_docx.page({'status': 'ok'}, records, 100000, result['next_arguments'][-1], 'bind', request)
        self.assertIsNone(terminal['next_arguments'])
        self.assertEqual(result['records'] + terminal['records'], records)
        exact = len(tl_docx.encode(terminal))
        self.assertEqual(terminal, tl_docx.page({'status': 'ok'}, records, exact, result['next_arguments'][-1], 'bind', request))

    def test_partial_is_usable_not_a_failure(self):
        package = Package(package_data())
        args = tl_docx.arguments(['read', 'synthetic.docx', '--full'])
        report = ([{'type': 'paragraph', 'text': 'Known content'}], [{'code': 'unsupported_shape'}], {})
        with patch('tl_read.report', return_value=report):
            result = tl_docx.read_result(package, args)
        self.assertEqual(result['status'], 'partial')
        self.assertNotIn('error_code', result)
        self.assertNotIn('retryable', result)
        self.assertEqual(result['records'][0]['text'], 'Known content')

    def test_error_classification_uses_types_not_message_words(self):
        value = failure(ValueError('permission denied cache missing cursor error'), 'read')
        self.assertEqual(value['error_code'], 'invalid_input')
        self.assertFalse(value['retryable'])
        transient = OSError(errno.EAGAIN, 'private details', '/private/path')
        self.assertTrue(failure(transient, 'read')['retryable'])
        self.assertFalse(failure(transient, 'create')['retryable'])
        self.assertNotIn('/private/path', json.dumps(failure(transient, 'read')))
        self.assertEqual(failure(RuntimeError('unknown'), 'read')['error_code'], 'operation_failed')

    def test_oversized_diagnostics_remain_valid_and_explicit(self):
        result = failure(ValueError('界\n\x00' * 10000), 'read')
        self.assertLessEqual(len(tl_docx.encode(result)), 512)
        self.assertTrue(result['error_truncated'])
        self.assertEqual(result['error_code'], 'invalid_input')

    def test_edit_guard_metadata_remains_within_failure_budget(self):
        error = ContractError('invalid_input', 'safe message ' * 1000, {'action': 'review_input'}, details={
            'operation_index': 999, 'operation_type': 'replace_run_text', 'failed_field': 'expected_run_text',
        })
        result = failure(error, 'edit')
        self.assertLessEqual(len(tl_docx.encode(result)), 512)
        self.assertTrue(result['error_truncated'])
        self.assertEqual((999, 'replace_run_text', 'expected_run_text'),
                         (result['operation_index'], result['operation_type'], result['failed_field']))

    def test_old_fragment_cursor_explicitly_rejected(self):
        package = Package(package_data(long=True))
        args = tl_docx.arguments(['read', 'a.docx', '--fragment-records', '--max-output-bytes=6500'])
        bindings = []
        encoder = tl_docx.encode

        def capture(value):
            if isinstance(value, list) and len(value) > 1 and value[1] == 'read-view-v7':
                bindings.append(value)
            return encoder(value)

        with patch.object(tl_docx, 'encode', capture):
            current = tl_docx.read_result(package, args)
        self.assertTrue(current['has_more'])
        old_fields = bindings[-1][:-2]
        self.assertEqual(old_fields[-2:], ['json-record-v1', 6500])
        for legacy in (old_fields, [*old_fields, 'continuation-v1', args.source]):
            old_binding = sha256(encoder(legacy)).hexdigest()
            args.cursor = tl_docx.base64.urlsafe_b64encode(encoder([old_binding, 1])).decode('ascii')
            with self.assertRaises(ValueError) as rejected:
                tl_docx.read_result(package, args)
            self.assertEqual(failure(rejected.exception, 'read')['error_code'], 'cursor_mismatch')

    def test_unpaired_surrogate_diagnostics_are_safe_utf8(self):
        result = failure(ValueError('Invalid \ud800 request'), 'read')
        self.assertTrue(result['error_encoding_replaced'])
        self.assertEqual(json.loads(tl_docx.encode(result))['error_code'], 'invalid_input')

    def test_usage_and_success_share_flush_boundary(self):
        from test_tl_cache_delivery import OutputSink  # pylint: disable=import-outside-toplevel
        for mode in (None, 'write', 'short', 'flush'):
            sink, errors = OutputSink(mode), io.StringIO()
            with patch.object(tl_docx.sys, 'stdout', sink), patch.object(tl_docx.sys, 'stderr', errors):
                self.assertEqual(tl_docx.main([]), 2)
            if mode is None:
                self.assertEqual(sink.flushes, 1)
                self.assertEqual(json.loads(sink.data)['error_code'], 'invalid_arguments')
            else:
                self.assertIn('output_delivery_failed', errors.getvalue())

    def test_failed_receipt_preserves_existing_facts(self):
        from test_tl_cache_delivery import OutputSink  # pylint: disable=import-outside-toplevel
        original = {'status': 'error', 'error': 'Specific verification failure', 'publication': {'published': False}}
        sink = OutputSink()
        with patch.object(tl_docx, 'execute', return_value=(original, 1)), patch.object(tl_docx.sys, 'stdout', sink):
            self.assertEqual(tl_docx.main(['read', 'a.docx']), 1)
        result = json.loads(sink.data)
        self.assertEqual(result['error'], original['error'])
        self.assertEqual(result['publication'], original['publication'])
        self.assertFalse(result['retryable'])

    def test_bad_and_out_of_range_cursors_are_distinct(self):
        with self.assertRaises(ValueError) as bad:
            tl_docx.page({}, [], 512, 'x' * 513, 'binding')
        self.assertEqual(failure(bad.exception, 'read')['error_code'], 'invalid_cursor')
        first = tl_docx.page({}, [{'a': 'x' * 80}] * 10, 512, None, 'binding')
        with self.assertRaises(ValueError) as outside:
            tl_docx.page({}, [], 512, first['next_arguments'][-1], 'binding')
        self.assertEqual(failure(outside.exception, 'read')['error_code'], 'cursor_out_of_range')


if __name__ == '__main__':
    unittest.main()
