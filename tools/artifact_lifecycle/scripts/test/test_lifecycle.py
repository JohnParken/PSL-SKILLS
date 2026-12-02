"""Synthetic public lifecycle tests; never delete real task residuals."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import contextlib
import errno
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lifecycle
import archive_delivery
import controlled_cleanup as cleanup
from router_config import get_common_parameter, RouterConfigError


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.temp = tempfile.TemporaryDirectory(prefix='artifact-test-')
        os.chdir(self.temp.name)
        self.environment = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'case'}]}), 'DOCX_DEBUG_ROUTER_CONFIG': '0'}, clear=True)
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        os.chdir(self.previous)
        self.temp.cleanup()

    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = archive_delivery.main(args[1:]) if args and args[0] == 'archive' else lifecycle.main(args)
        return code, json.loads(output.getvalue())

    @staticmethod
    def publication_digest(data):
        return '--sha256', hashlib.sha256(data).hexdigest()

    def prepare(self):
        Path('user.json').write_text('original', encoding='utf-8')
        cleanup.plan_cleanup('manifest.json', files=['worker.py', 'spec.json'], protected=['user.json'], deliverables=['report.txt'])
        Path('worker.py').write_text('# owned', encoding='utf-8')
        Path('spec.json').write_text('{}', encoding='utf-8')
        Path('report.txt').write_text('验收结果', encoding='utf-8')

    def test_archive_requires_bare_final_names_and_keeps_nested_inputs(self):
        Path('inputs').mkdir()
        Path('inputs/source.txt').write_text('source')
        Path('result.txt').write_text('result')
        for name in ('./result.txt', 'inputs/source.txt', '../result.txt',
                     '/result.txt', 'C:\\result.txt'):
            with self.subTest(name=name):
                code, result = self.call('archive', name, *self.publication_digest(b'result'))
                self.assertNotEqual(code, 0)
                self.assertEqual(result['archive_status'], 'failed')
        code, result = self.call('archive', 'result.txt', '--protect-input', 'inputs/source.txt',
                                 *self.publication_digest(b'result'))
        self.assertEqual(code, 0)
        self.assertEqual(result['archive_status'], 'success')
        self.assertEqual(Path('output/case/result.txt').read_text(), 'result')
        self.assertEqual(Path('inputs/source.txt').read_text(), 'source')

    def test_check_only_removes_own_probe(self):
        Path('keep').write_text('x')
        code, result = self.call('check')
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'environment-ok')
        self.assertEqual(list(Path('.').iterdir()), [Path('keep')])

    def test_complete_cli_flow_keeps_input_and_final(self):
        self.prepare()
        code, archive = self.call('archive', 'report.txt', '--protect-input', 'user.json',
                                  *self.publication_digest('验收结果'.encode()))
        self.assertEqual((code, archive['archive_message']), (0, '归档完成'))
        self.assertNotIn('output/', archive['archive_message'])
        self.assertEqual(self.call('seal', 'manifest.json', '--outcome', 'success', '--verified', '--archive-status', archive['archive_status'])[0], 0)
        code, result = self.call('clean', 'manifest.json')
        self.assertEqual(code, 0)
        self.assertTrue(result['cleanup_complete'])
        self.assertTrue(result['manifest_removed'])
        self.assertFalse(Path('manifest.json').exists())
        self.assertEqual(self.call('clean', 'manifest.json')[0], 1)
        self.assertFalse(Path('worker.py').exists())
        self.assertFalse(Path('spec.json').exists())
        self.assertEqual(Path('user.json').read_text(), 'original')
        self.assertEqual(Path('report.txt').read_bytes(), Path('output/case/report.txt').read_bytes())

    def test_archive_trims_string_parameter_edges_before_selecting_destination(self):
        self.prepare()
        raw = json.dumps([{'name': 'commonParam', 'value': json.dumps([
            {'name': 'questionId', 'value': ' \tcase\n '}])}])
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': raw}):
            code, archived = self.call('archive', 'report.txt', '--protect-input', 'user.json',
                                       *self.publication_digest('验收结果'.encode()))
            self.assertEqual(os.environ['ROUTER_CONFIG_VARIABLES'], raw)
        self.assertEqual(code, 0)
        self.assertEqual(archived['archive_status'], 'success')
        self.assertEqual(Path('output/case/report.txt').read_bytes(), Path('report.txt').read_bytes())

    def test_retry_preserves_then_success_cleans(self):
        self.prepare()
        cleanup.seal_cleanup('manifest.json', outcome='retry')
        self.assertEqual(self.call('clean', 'manifest.json')[0], 3)
        self.assertTrue(Path('worker.py').exists())
        cleanup.seal_cleanup('manifest.json', outcome='success', verified=True, archive_status='not_required')
        self.assertEqual(self.call('clean', 'manifest.json')[0], 0)

    def test_plan_protected_dot_components_and_overlap(self):
        Path('inputs').mkdir()
        Path('inputs/user.txt').write_text('original', encoding='utf-8')
        code, result = self.call('plan', 'manifest.json', '--file', 'worker.py',
                                 '--protect', './inputs/./user.txt')
        self.assertEqual((code, result['status']), (0, 'planned'))
        manifest = json.loads(Path('manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['protected'][0]['path'], 'inputs/user.txt')
        Path('worker.py').write_text('owned', encoding='utf-8')
        self.assertEqual(self.call('seal', 'manifest.json', '--outcome', 'failed')[0], 0)
        self.assertEqual(self.call('clean', 'manifest.json')[0], 0)
        self.assertEqual(Path('inputs/user.txt').read_text(encoding='utf-8'), 'original')
        self.assertFalse(Path('worker.py').exists())
        self.assertEqual(self.call('plan', 'manifest.json', '--file', 'worker.py',
                                   '--protect', './worker.py')[0], 1)
        self.assertFalse(Path('manifest.json').exists())

    def test_protected_dot_path_blocks_hardlink_cleanup(self):
        Path('user.txt').write_text('original', encoding='utf-8')
        self.assertEqual(self.call('plan', 'manifest.json', '--file', 'worker.py',
                                   '--protect', './user.txt')[0], 0)
        os.link('user.txt', 'worker.py')
        self.assertEqual(self.call('seal', 'manifest.json', '--outcome', 'failed')[0], 0)
        code, report = self.call('clean', 'manifest.json')
        self.assertEqual(code, 3)
        self.assertFalse(report['cleanup_complete'])
        self.assertEqual(Path('user.txt').read_text(encoding='utf-8'), 'original')
        self.assertEqual(Path('worker.py').read_text(encoding='utf-8'), 'original')

    def test_process_cli_plan_accepts_relative_dot_protection(self):
        Path('user.txt').write_text('original', encoding='utf-8')
        cli = str(Path(__file__).parents[1] / 'lifecycle.py')
        result = subprocess.run([sys.executable, '-I', '-S', '-B', cli, 'plan', 'manifest.json',
                                 '--file', 'worker.py', '--protect', './user.txt'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'planned')
        manifest = json.loads(Path('manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['protected'][0]['path'], 'user.txt')

    def test_plan_protection_rejects_unsafe_raw_paths_and_links(self):
        Path('inputs').mkdir()
        Path('inputs/user.txt').write_text('original', encoding='utf-8')
        Path('alias').symlink_to('inputs', target_is_directory=True)
        Path('link.txt').symlink_to('inputs/user.txt')
        for raw in ('../user.txt', './inputs/../user.txt', '/inputs/user.txt',
                    'inputs//user.txt', 'inputs/user.txt/', 'inputs\\user.txt',
                    'C:/user.txt', '.', './', './alias/user.txt', './link.txt'):
            with self.subTest(raw=raw):
                code, _ = self.call('plan', 'manifest.json', '--file', 'worker.py', '--protect', raw)
                self.assertEqual(code, 1)
                self.assertFalse(Path('manifest.json').exists())
                self.assertEqual(Path('inputs/user.txt').read_text(encoding='utf-8'), 'original')
        for name in ('./manifest.json', '../manifest.json'):
            self.assertEqual(self.call('plan', name, '--file', 'worker.py')[0], 1)
        self.assertEqual(self.call('plan', 'manifest.json', '--file', './worker.py')[0], 1)
        self.assertEqual(self.call('plan', 'manifest.json', '--deliverable', './result.txt')[0], 1)

    def test_preexisting_file_cannot_be_adopted(self):
        Path('old.py').write_text('old')
        code, result = self.call('plan', 'manifest.json', '--file', 'old.py')
        self.assertEqual(code, 1)
        self.assertEqual(Path('old.py').read_text(), 'old')
        self.assertFalse(Path('manifest.json').exists())

    def test_changed_fingerprint_retained(self):
        self.prepare()
        cleanup.seal_cleanup('manifest.json', outcome='success', verified=True, archive_status='not_required')
        Path('spec.json').write_text('changed')
        code, report = self.call('clean', 'manifest.json')
        self.assertNotEqual(code, 0)
        self.assertFalse(report['cleanup_complete'])
        self.assertEqual(Path('spec.json').read_text(), 'changed')

    def test_symlink_and_hardlink_inputs_protected(self):
        Path('user.txt').write_text('original')
        Path('alias.txt').symlink_to('user.txt')
        self.assertEqual(self.call('archive', 'alias.txt', *self.publication_digest(b'original'))[0], 1)
        os.link('user.txt', 'hard.txt')
        self.assertEqual(self.call('archive', 'hard.txt', '--protect-input', 'user.txt',
                                   *self.publication_digest(b'original'))[0], 1)
        self.assertEqual(Path('user.txt').read_text(), 'original')

    def test_invalid_or_missing_config_skips_archive(self):
        Path('report.txt').write_text('x')
        for value in ('bad', ''):
            os.environ['ROUTER_CONFIG_VARIABLES'] = value
            code, result = self.call('archive', 'report.txt', *self.publication_digest(b'x'))
            self.assertEqual((code, result['archive_status']), (1, 'failed'))
            self.assertEqual(result['reason_code'], 'current_question_id_unavailable')
            self.assertNotEqual(result['archive_message'], '归档完成')
        self.assertFalse(Path('output').exists())

    def test_conflict_requires_explicit_replacement_and_preserves_inputs(self):
        Path('report.txt').write_bytes(b'first')
        self.assertEqual(self.call('archive', 'report.txt', *self.publication_digest(b'first'))[0], 0)
        Path('report.txt').write_bytes(b'second')
        code, result = self.call('archive', 'report.txt', *self.publication_digest(b'second'))
        self.assertEqual(code, 1)
        self.assertEqual(result['files'][0]['error_code'], 'archive_conflict')
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'first')
        with self.assertRaises(SystemExit) as rejected:
            self.call('archive', 'report.txt', '--replace-existing')
        self.assertEqual(rejected.exception.code, 2)
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'first')
        self.assertFalse(list(Path('.').glob('.docx-*.tmp')))

    def test_archive_failure_preserves_primary_and_allows_truthful_cleanup(self):
        self.prepare()
        Path('output').write_text('blocked')
        code, result = self.call('archive', 'report.txt', *self.publication_digest('验收结果'.encode()))
        self.assertEqual((code, result['archive_status']), (1, 'failed'))
        cleanup.seal_cleanup('manifest.json', outcome='success', verified=True, archive_status='failed')
        self.assertTrue(cleanup.cleanup_task('manifest.json')['cleanup_complete'])
        self.assertTrue(Path('report.txt').exists())

    def test_archive_batch_requires_one_original_digest_per_file(self):
        Path('first.txt').write_bytes(b'first publication')
        Path('second.txt').write_bytes(b'changed')
        first = self.publication_digest(b'first publication')
        second = self.publication_digest(b'second publication')
        names = ('archive', 'first.txt', 'second.txt')
        for missing in ((), first):
            code, refusal = self.call(*names, *missing)
            self.assertEqual((code, refusal['reason_code']), (1, 'archive_publication_digest_required'))
            self.assertFalse(Path('output').exists())
        code, result = self.call(*names, *first, *second)
        self.assertEqual((code, result['archive_status']), (3, 'partial'))
        self.assertEqual(result['final_deliverables'], list(names[1:]))
        self.assertEqual(result['files'][1]['reason_code'], 'archive_digest_mismatch')
        cause, = result['archive_diagnostics']
        self.assertEqual((cause['output'], cause['reason_code']), ('second.txt', 'archive_digest_mismatch'))
        self.assertIn('原始发布 SHA-256', cause['message'])
        self.assertEqual(result['files'][1]['published_sha256'], second[1])
        self.assertFalse(Path('output/case/second.txt').exists())
        Path('second.txt').write_bytes(b'second publication')
        code, result = self.call(*names, *first, *second)
        self.assertEqual((code, result['archive_status']), (0, 'success'))
        self.assertTrue(result['archive_verified'])
        self.assertEqual([item['archive_status'] for item in result['files']], ['already_archived', 'copied'])

    def test_default_receipt_explains_observed_io_failures_and_unknown_causes(self):
        name = 'report.txt'
        Path(name).write_bytes(b'publication')
        args = ('archive', name, *self.publication_digest(b'publication'))
        private = 'output/case/private-detail'
        failures = (
            (OSError(errno.ENOSPC, private), 'archive_storage_full', '空间不足'),
            (PermissionError(private), 'archive_permission_denied', '权限'),
            (RuntimeError(private), 'archive_copy_failed', '工具无法确认更具体的原因'),
        )
        for exc, reason, text in failures:
            with (self.subTest(reason=reason),
                  patch.object(archive_delivery, '_copy_main_to_archive', side_effect=exc)):
                code, result = self.call(*args)
                self.assertEqual((code, result['archive_status']), (1, 'failed'))
                cause, = result['archive_diagnostics']
                self.assertEqual((cause['output'], cause['reason_code']), (name, reason))
                self.assertIn(text, cause['message'])
                self.assertNotIn(private, json.dumps(cause, ensure_ascii=False))
                self.assertEqual(Path(name).read_bytes(), b'publication')

    def test_preflight_reports_the_observed_file_or_blocked_directory(self):
        args = ('archive', 'report.txt', *self.publication_digest(b'publication'))
        code, result = self.call(*args)
        self.assertEqual(code, 1)
        self.assertEqual(result['archive_diagnostics'][0]['reason_code'], 'archive_source_missing')
        Path('report.txt').write_bytes(b'publication')
        Path('output').write_bytes(b'blocked directory')
        code, result = self.call(*args)
        self.assertEqual(code, 1)
        self.assertEqual(result['archive_diagnostics'][0]['reason_code'], 'archive_directory_blocked')

    def test_inconsistent_success_receipt_reports_missing_verification(self):
        receipt = archive_delivery.archive_receipt({'archive_status': 'success', 'files': []}, ['report.txt'], attempted=True)
        self.assertEqual(receipt['archive_status'], 'unknown')
        cause, = receipt['archive_diagnostics']
        self.assertEqual(cause['reason_code'], 'archive_receipt_mismatch')
        self.assertIn('未确认', cause['message'])

    def test_verified_batch_precedes_cleanup_and_survives_unlink_failure(self):
        names = ['first.txt', 'second.txt']
        expected = [b'first final result', b'second final result']
        for name, data in zip(names, expected):
            Path(name).write_bytes(data)
        trace = []
        verify_pair = archive_delivery._verify_pair
        unlink = os.unlink

        def record_verification(source, target, snapshot):
            verify_pair(source, target, snapshot)
            trace.append(source.name)

        def deny_first_cleanup(path, *args, **kwargs):
            if Path(path).name.startswith('.archive-'):
                self.assertEqual(trace[:2], names)
                trace.append('cleanup')
                if trace.count('cleanup') == 1:
                    raise PermissionError('injected temporary unlink failure')
            return unlink(path, *args, **kwargs)

        args = [arg for data in expected for arg in self.publication_digest(data)]
        with (patch.object(archive_delivery, '_verify_pair', side_effect=record_verification),
              patch.object(os, 'unlink', side_effect=deny_first_cleanup)):
            code, receipt = self.call('archive', *names, *args)
        self.assertEqual(trace, [*names, 'cleanup', 'cleanup'])
        self.assertEqual((code, receipt['archive_status'], receipt['archive_verified']), (0, 'success', True))
        self.assertIs(receipt['cleanup_complete'], False)
        self.assertNotIn('archive_diagnostics', receipt)
        self.assertEqual(receipt['archive_message'], '归档完成')
        residual, = receipt['temporary_residuals']
        self.assertTrue(Path(residual).is_file())
        for name, data in zip(names, expected):
            self.assertEqual(Path(name).read_bytes(), data)
            self.assertEqual((Path('output/case') / name).read_bytes(), data)

    def test_duplicate_parameters_and_json_constants_rejected(self):
        for value in ('{"commonParam":[{"name":"x","value":1},{"name":"x","value":2}]}', '{"commonParam":NaN}'):
            with self.assertRaises(RouterConfigError):
                get_common_parameter(value, 'x')

    def test_parent_path_and_unverified_seal_do_not_delete(self):
        self.assertEqual(self.call('plan', 'manifest.json', '--file', '../foreign')[0], 1)
        self.prepare()
        self.assertEqual(self.call('seal', 'manifest.json', '--outcome', 'success', '--archive-status', 'success')[0], 1)
        self.assertTrue(Path('worker.py').exists())

    def test_missing_platform_capability_fails_without_deletion(self):
        self.prepare()
        with patch('controlled_cleanup.os.supports_dir_fd', set()):
            self.assertEqual(self.call('check')[0], 1)
        self.assertTrue(Path('worker.py').exists())

    def test_corrupt_manifest_never_deletes(self):
        Path('worker.py').write_text('keep')
        Path('manifest.json').write_text('[]')
        code, result = self.call('clean', 'manifest.json')
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(Path('worker.py').read_text(), 'keep')

    def test_changed_final_prevents_cleanup(self):
        self.prepare()
        cleanup.seal_cleanup('manifest.json', outcome='success', verified=True, archive_status='not_required')
        Path('report.txt').write_text('changed final')
        code, result = self.call('clean', 'manifest.json')
        self.assertNotEqual(code, 0)
        self.assertTrue(Path('worker.py').exists())
        self.assertFalse(result.get('cleanup_complete', False))

    def test_process_cli_stdout_is_single_json(self):
        result = subprocess.run([sys.executable, '-I', '-S', '-B', str((Path(__file__).parents[1] / 'lifecycle.py')), 'check'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'environment-ok')
