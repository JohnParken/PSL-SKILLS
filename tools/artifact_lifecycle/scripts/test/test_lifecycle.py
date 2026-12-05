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
        Path('output/case').mkdir(parents=True)
        Path('output/case/report.txt').write_bytes(b'first')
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
            verified = verify_pair(source, target, snapshot)
            trace.append(source.name)
            return verified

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

    def test_revision_conflict_and_digest_bound_archive_retry(self):
        path = Path('report.txt')
        path.write_bytes(b'v1')
        self.assertEqual(self.call('archive', str(path), *self.publication_digest(b'v1'))[0], 0)
        base = archive_delivery.edit_base(str(path))
        stage = Path('stage.tmp')
        stage.write_bytes(b'v2')
        info = stage.stat()
        digest = hashlib.sha256(b'v2').hexdigest()
        archive_delivery.authorize_stage(base, (info.st_dev, info.st_ino), digest)
        # An idempotent retry of the old receipt must preserve the pending revision.
        self.assertEqual(self.call('archive', str(path), *self.publication_digest(b'v1'))[0], 0)
        stage.replace(path)
        with self.assertRaisesRegex(ValueError, 'conflict'):
            archive_delivery.verify_edit(base)
        with patch.object(archive_delivery, '_replace_main_to_archive', side_effect=OSError('injected')):
            self.assertEqual(self.call('archive', str(path), '--sha256', digest)[0], 1)
        self.assertEqual(path.read_bytes(), b'v2')
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v1')
        record = archive_delivery._record_archive_ledger
        def interrupt_completion(*args, **fields):
            if fields.get('staged_archive') is None:
                raise OSError('simulated ledger write failure after archive replacement')
            return record(*args, **fields)
        with patch.object(archive_delivery, '_record_archive_ledger', side_effect=interrupt_completion):
            code, receipt = self.call('archive', str(path), '--sha256', digest)
        self.assertEqual(code, 0)
        self.assertTrue(receipt['warnings'])
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v2')
        self.assertEqual(self.call('archive', str(path), '--sha256', digest)[0], 0)
        self.assertIsNotNone(archive_delivery.edit_base(str(path)))
        self.assertEqual(self.call('archive', str(path), '--sha256', digest)[1]['files'][0]['archive_status'], 'already_archived')
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v2')
        with self.assertRaisesRegex(ValueError, 'conflict'):
            archive_delivery.verify_edit(base)
        path.write_bytes(b'unrelated')
        self.assertEqual(self.call('archive', str(path), *self.publication_digest(b'unrelated'))[0], 1)
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v2')

    def test_new_receipt_separates_verified_bytes_from_edit_ownership(self):
        name = 'first.txt'
        Path(name).write_bytes(b'first')
        args = ('archive', name, *self.publication_digest(b'first'))
        with patch.object(archive_delivery, '_record_archive_ledger', side_effect=OSError('ledger offline')):
            code, first = self.call(*args)
        code_retry, retry = self.call(*args)
        for rc, report in ((code, first), (code_retry, retry)):
            self.assertEqual(rc, 0)
            self.assertTrue(report['archive_verified'])
            self.assertFalse(report['same_turn_edit_ready'])
            self.assertTrue(report['cleanup_complete'])
        self.assertEqual(retry['files'][0]['archive_status'], 'already_archived')
        self.assertIsNone(archive_delivery.edit_base(name))

    def test_ledger_cleanup_residual_is_not_clean_success(self):
        Path('notice.txt').write_bytes(b'content')
        original = Path.unlink
        def refuse(path, *args, **kwargs):
            if path.name.startswith('.psl-archive-ledger-') and path.suffix == '.tmp':
                raise PermissionError('ledger temporary file busy')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'unlink', refuse):
            code, receipt = self.call('archive', 'notice.txt', *self.publication_digest(b'content'))
        self.assertEqual(code, 0)
        self.assertTrue(receipt['archive_verified'])
        self.assertFalse(receipt['cleanup_complete'])
        self.assertFalse(receipt['same_turn_edit_ready'])
        self.assertEqual(len(receipt['temporary_residuals']), 1)
        self.assertTrue(Path(receipt['temporary_residuals'][0]).is_file())
        self.assertEqual(Path('output/case/notice.txt').read_bytes(), b'content')

    def test_expected_working_digest_rejects_stale_edit_before_body(self):
        path = Path('report.txt')
        path.write_bytes(b'latest')
        _, receipt = self.call('archive', str(path), *self.publication_digest(b'latest'))
        self.assertTrue(receipt['same_turn_edit_ready'])
        for name in (str(path), 'separate.txt'):
            with self.assertRaisesRegex(ValueError, 'input changed'):
                with archive_delivery.editing(str(path), name, hashlib.sha256(b'old').hexdigest()):
                    self.fail('stale candidate reached business editing')
            with archive_delivery.editing(str(path), name, receipt['sha256']):
                self.assertEqual(path.read_bytes(), b'latest')

    def test_parallel_archives_preserve_both_entries(self):
        script = Path(archive_delivery.__file__)
        processes = []
        for name in ('a.txt', 'b.txt'):
            Path(name).write_bytes(name.encode())
            processes.append(subprocess.Popen([sys.executable, '-I', '-S', '-B', str(script),
                name, *self.publication_digest(name.encode())], stdout=subprocess.PIPE))
        for process in processes:
            output, _ = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, output)
        for name in ('a.txt', 'b.txt'):
            self.assertIsNotNone(archive_delivery.edit_base(name))

    def test_unrecognized_ledger_survives_first_archive(self):
        from artifact_files import _ledger_path
        path = _ledger_path(Path.cwd(), 'case')
        path.parent.mkdir(exist_ok=True)
        path.write_text('user file')
        Path('report.txt').write_bytes(b'v1')
        code, receipt = self.call('archive', 'report.txt', *self.publication_digest(b'v1'))
        self.assertEqual(code, 0)
        self.assertTrue(receipt['warnings'])
        self.assertEqual(path.read_text(), 'user file')
        self.assertIsNone(archive_delivery.edit_base('report.txt'))

    def test_tampered_archive_corrupt_ledger_and_symlinks_fail_closed(self):
        Path('report.txt').write_bytes(b'v1')
        self.assertEqual(self.call('archive', 'report.txt', *self.publication_digest(b'v1'))[0], 0)

        # Tamper archive file externally -> must fail closed with archive_conflict
        Path('output/case/report.txt').write_bytes(b'external tamper')
        Path('report.txt').write_bytes(b'v2')
        code, tampered = self.call('archive', 'report.txt', *self.publication_digest(b'v2'))
        self.assertEqual((code, tampered['files'][0]['error_code']), (1, 'archive_conflict'))
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'external tamper')

        from artifact_files import _ledger_path
        # Corrupt ledger -> must fail closed and refuse replacement
        Path('output/case/report.txt').unlink()
        Path('report.txt').write_bytes(b'v1')
        self.assertEqual(self.call('archive', 'report.txt', *self.publication_digest(b'v1'))[0], 0)
        _ledger_path(Path.cwd(), 'case').write_text('{corrupt', encoding='utf-8')
        self.assertIsNone(archive_delivery.same_turn_owned_main_identity('report.txt'))
        Path('report.txt').write_bytes(b'v2')
        code, corrupt = self.call('archive', 'report.txt', *self.publication_digest(b'v2'))
        self.assertEqual((code, corrupt['files'][0]['error_code']), (1, 'archive_conflict'))
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v1')

        # Symlink at ledger or target -> fail closed
        _ledger_path(Path.cwd(), 'case').unlink()
        Path('evil.json').write_text('{}', encoding='utf-8')
        _ledger_path(Path.cwd(), 'case').symlink_to('evil.json')
        self.assertIsNone(archive_delivery.same_turn_owned_main_identity('report.txt'))
        code, sym_ledger = self.call('archive', 'report.txt', *self.publication_digest(b'v2'))
        self.assertEqual((code, sym_ledger['files'][0]['error_code']), (1, 'archive_conflict'))
        self.assertEqual(Path('output/case/report.txt').read_bytes(), b'v1')
