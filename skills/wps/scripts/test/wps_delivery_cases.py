"""Test-only delivery lifecycle cases for the WPS test suite."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

from _wps_artifact_runtime import archive_delivery
from _wps_artifact_runtime.controlled_cleanup import finalize_cleanup, finalize_failed_cleanup
from run_wps_job import run_job
from run_wps_task import create_document, main as create_cli
from test_wps_ooxml import package
from wps_delivery import finish_delivery

SCRIPTS = Path(__file__).resolve().parents[1]
SPEC = {'blocks': [{'type': 'paragraph', 'text': 'Reliable text'}]}
NOTICE = '本内容由AI生成，仅供参考。'


class DeliveryCasesMixin:
    def test_published_output_with_an_extra_hard_link_is_archived(self):
        candidate_names = []
        def link_before_delivery(result, output, protected_inputs):
            self.assertFalse(result['cleanup_complete'])
            self.assertEqual(Path(output).stat().st_nlink, 2)
            candidates = list(Path('.').glob('.tmp_wps_*.rtf'))
            self.assertEqual(len(candidates), 1)
            candidate_names.append(candidates[0])
            os.link(output, 'alias.wps')
            self.assertEqual(Path(output).stat().st_nlink, 3)
            return finish_delivery(result, output, protected_inputs)

        capture = io.StringIO()
        with (self.working(), patch('wps_delivery.finish_delivery', side_effect=link_before_delivery),
              patch.object(sys, 'stdin', io.StringIO(json.dumps(SPEC))), contextlib.redirect_stdout(capture)):
            code = create_cli(['create', 'main.wps', '--verbose'])
        self.assertEqual(code, 0)
        self.archived(json.loads(capture.getvalue()), 'main.wps')
        self.assertTrue((self.root / 'main.wps').samefile(self.root / 'alias.wps'))
        self.assertEqual((self.root / 'main.wps').stat().st_nlink, 2)
        self.assertEqual(len(candidate_names), 1)
        self.assertFalse((self.root / candidate_names[0]).exists())
        read = self.cli('read_wps.py', 'alias.wps')
        self.assertEqual(read.returncode, 1)
        self.assertEqual(json.loads(read.stdout)['status'], 'unsupported')

    def test_hard_link_added_after_copy_passes_final_verification(self):
        def link_after_copy(outputs, protected_inputs, *, expected_sha256=None):
            delivery = archive_delivery.archive_delivery(
                outputs, protected_inputs, expected_sha256=expected_sha256,
            )
            self.assertEqual(delivery['archive_status'], 'success', delivery)
            os.link(outputs[0], 'alias.wps')
            return delivery

        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            with patch('wps_delivery.archive_delivery', side_effect=link_after_copy):
                finish_delivery(result, 'main.wps')
            self.archived(result, 'main.wps')
            self.assertEqual(Path('main.wps').stat().st_nlink, 2)

    def test_replaced_file_and_symlink_cannot_reuse_publication_evidence(self):
        with self.working():
            for name, symlink in (('replacement.wps', False), ('symlink.wps', True)):
                with self.subTest(name=name):
                    path = Path(name)
                    result = create_document(SPEC, path)
                    original = path.rename(path.with_suffix('.original'))
                    if symlink:
                        path.symlink_to(original)
                    else:
                        path.write_bytes(original.read_bytes())
                    with patch('wps_delivery.archive_delivery') as archive:
                        finish_delivery(result, name)
                    archive.assert_not_called()
                    self.assertEqual(result['delivery']['archive_status'], 'failed')

    def test_published_hardlink_cannot_alias_protected_input(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            os.link('main.wps', 'protected.wps')
            finish_delivery(result, 'main.wps', ['protected.wps'])
            self.assertEqual(result['delivery']['archive_status'], 'failed')
            self.assertIn('must not alias a protected input', result['delivery']['warnings'][0])
            self.assertFalse(Path('output').exists())

    def test_hardlink_alias_cannot_reuse_the_publication_filename(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            os.link('main.wps', 'alias.wps')
            with patch('wps_delivery.archive_delivery') as archive:
                finish_delivery(result, 'alias.wps')
            archive.assert_not_called()
            self.assertEqual(result['delivery']['archive_status'], 'failed')
            self.assertIn('Delivery filename differs', result['delivery']['warnings'][0])

    def test_archive_digest_must_match_published_bytes(self):
        def copy_replacement(outputs, protected_inputs, *, expected_sha256=None):
            path = outputs[0]
            original = path.rename('original.wps')
            path.write_bytes(b'replacement')
            try:
                return archive_delivery.archive_delivery(
                    outputs, protected_inputs, expected_sha256=expected_sha256,
                )
            finally:
                original.replace(path)

        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            original_bytes = Path('main.wps').read_bytes()
            with patch('wps_delivery.archive_delivery', side_effect=copy_replacement):
                finish_delivery(result, 'main.wps')
            delivery = result['delivery']
            self.assertEqual(delivery['archive_status'], 'failed')
            self.assertIsNot(delivery['files'][0].get('archive_verified'), True)
            self.assertEqual(delivery['files'][0]['reason_code'], 'archive_digest_mismatch')
            self.assertFalse((self.root / 'output').exists())
            self.assertEqual(Path('main.wps').read_bytes(), original_bytes)

    def test_invalid_generation_cleans_configs_but_not_user_or_unknown_files(self):
        (self.root / 'user.json').write_bytes(b'user input')
        (self.root / 'unknown.py').write_bytes(b'user helper')
        with self.working():
            code, result = self.job(spec={'blocks': 'invalid'})
        self.assertEqual(code, 1)
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.assertFalse((self.root / 'job.wps').exists())
        self.assertFalse((self.root / 'output').exists())
        self.assertEqual((self.root / 'user.json').read_bytes(), b'user input')
        self.assertEqual((self.root / 'unknown.py').read_bytes(), b'user helper')
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_owned_cleanup_failure_is_reported_and_original_manifest_can_finish(self):
        with self.working(), patch('run_wps_job.finalize_cleanup', side_effect=PermissionError('injected cleanup failure')):
            code, result = self.job()
        self.assertEqual(code, 1)
        self.archived(result, 'job.wps')
        self.assertFalse(result['job_cleanup']['cleanup_complete'])
        self.assertEqual(result['job_status'], 'cleanup_incomplete')
        original = (self.root / 'job.wps').read_bytes()
        with self.working():
            report = finalize_cleanup(result['task_manifest'])
            self.assertTrue(report['cleanup_complete'])
        self.assertEqual((self.root / 'job.wps').read_bytes(), original)
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_job_cleans_planned_configs_with_archive_temporary_residual(self):
        residual = '.archive-owned-residual.tmp'

        def child(_entry, _arguments):
            (self.root / 'job.wps').write_bytes(b'published bytes')
            (self.root / residual).write_bytes(b'archive temporary')
            result = {
                'status': 'success', 'output_written': True,
                'publication_verification': 'identity_and_bytes_verified',
                'business_cleanup_complete': True, 'cleanup_complete': False,
                'delivery': {'archive_status': 'success', 'archive_verified': True,
                             'cleanup_complete': False, 'temporary_residuals': [residual]},
            }
            return 0, json.dumps(result), ''

        with self.working(), patch('run_wps_job.invoke_task_entry', side_effect=child):
            code, result = self.job()
        self.assertEqual(code, 1)
        self.assertEqual(result['delivery']['archive_status'], 'success')
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.assertFalse(result['cleanup_complete'])
        self.assertEqual(result['job_status'], 'cleanup_incomplete')
        self.assertFalse(list(self.root.glob('wps-job-*')))
        self.assertTrue((self.root / residual).is_file())
        self.assertEqual((self.root / 'job.wps').read_bytes(), b'published bytes')

    def test_interruption_keeps_original_manifest_for_explicit_recovery(self):
        with self.working(), patch('run_wps_job.invoke_task_entry', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.job()
        manifest, = self.root.glob('wps-job-*.cleanup.json')
        with self.working():
            self.assertTrue(finalize_failed_cleanup(manifest.name)['cleanup_complete'])

    def test_no_configs_job_has_no_unnecessary_manifest(self):
        (self.root / 'user.json').write_text(json.dumps(SPEC), encoding='utf-8')
        with self.working():
            code, result = run_job({'script': 'run_wps_task.py', 'arguments': ['create', 'plain.wps', '--spec', 'user.json'],
                                    'output': 'plain.wps'})
        self.assertEqual(code, 0)
        self.assertEqual(result['job_cleanup']['cleanup_scope'], 'no_job_intermediates')
        self.assertTrue((self.root / 'user.json').exists())
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_job_rejects_output_alias_that_would_redirect_child_output(self):
        (self.root / 'input.docx').write_bytes(package('<w:p><w:r><w:t>X</w:t></w:r></w:p>'))
        with self.working(), self.assertRaisesRegex(ValueError, 'unabbreviated'):
            run_job({'script': 'export_wps.py', 'arguments': ['convert', 'input.docx', '--output', 'declared.wps', '--o', 'other.wps'],
                     'output': 'declared.wps'})
        self.assertFalse((self.root / 'declared.wps').exists())
        self.assertFalse((self.root / 'other.wps').exists())

    def test_file_appearing_after_plan_is_not_claimed_or_deleted(self):
        original_open = os.open
        unexpected = []
        def raced(name, flags, *args, **kwargs):
            if str(name).startswith('wps-job-') and str(name).endswith('.spec.json') and flags & os.O_EXCL:
                descriptor = original_open(name, flags, *args, **kwargs)
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(b'unknown concurrent file')
                unexpected.append(str(name))
                raise FileExistsError('injected concurrent creation')
            return original_open(name, flags, *args, **kwargs)
        with self.working(), patch.object(os, 'open', raced), patch.object(os, 'supports_dir_fd', os.supports_dir_fd | {raced}):
            code, result = self.job()
        self.assertEqual(code, 1)
        self.assertFalse(result['job_cleanup']['cleanup_complete'])
        self.assertEqual((self.root / unexpected[0]).read_bytes(), b'unknown concurrent file')
        self.assertFalse((self.root / 'job.wps').exists())

    def test_config_changed_after_worker_is_retained(self):
        from wps_task_paths import invoke_task_entry
        changed = []
        def worker(entry, arguments):
            result = invoke_task_entry(entry, arguments)
            path = Path(arguments[arguments.index('--spec') + 1])
            path.write_bytes(b'changed after worker')
            changed.append(path)
            return result
        with self.working(), patch('run_wps_job.invoke_task_entry', side_effect=worker):
            code, result = self.job()
        self.assertEqual(code, 1)
        self.assertEqual(result['job_status'], 'cleanup_incomplete')
        self.assertEqual((self.root / changed[0]).read_bytes(), b'changed after worker')
        self.assertTrue((self.root / 'job.wps').exists())

    def test_readonly_standalone_install_needs_no_neighbor_skill(self):
        installed = self.root / 'installed'
        shutil.copytree(SCRIPTS.parent, installed, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        hashes = {p.relative_to(installed): hashlib.sha256(p.read_bytes()).hexdigest() for p in installed.rglob('*') if p.is_file()}
        for path in installed.rglob('*'):
            path.chmod(0o555 if path.is_dir() else 0o444)
        installed.chmod(0o555)
        try:
            check = self.cli('run_wps_job.py', '--check', scripts=installed / 'scripts')
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertEqual(json.loads(check.stdout)['status'], 'environment-ok')
            process = self.cli('run_wps_task.py', 'create', 'standalone.wps', stdin=json.dumps(SPEC), scripts=installed / 'scripts')
            self.assertEqual(process.returncode, 0, process.stderr)
            self.archived(json.loads(process.stdout), 'standalone.wps')
            (self.root / 'input.docx').write_bytes(package('<w:p><w:r><w:t>Standalone</w:t></w:r></w:p>'))
            process = self.cli('export_wps.py', 'convert', 'input.docx', '--backend', 'rtf', '--output', 'standalone-export.wps', scripts=installed / 'scripts')
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.archived(json.loads(process.stdout), 'standalone-export.wps')
            process = self.cli('run_wps_edit.py', 'text', 'standalone.wps', 'standalone-edit.wps', '--find', 'Reliable', '--replace', 'New', scripts=installed / 'scripts')
            self.assertEqual(process.returncode, 0, process.stderr)
            self.archived(json.loads(process.stdout), 'standalone-edit.wps')
            job = {'script': 'run_wps_task.py', 'arguments': ['create', 'standalone-job.wps', '--spec', '@spec'],
                   'output': 'standalone-job.wps', 'configs': {'spec': SPEC}}
            process = self.cli('run_wps_job.py', stdin=json.dumps(job), scripts=installed / 'scripts')
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertTrue(json.loads(process.stdout)['job_cleanup']['cleanup_complete'])
            self.archived(json.loads(process.stdout), 'standalone-job.wps')
            self.assertEqual(hashes, {p.relative_to(installed): hashlib.sha256(p.read_bytes()).hexdigest() for p in installed.rglob('*') if p.is_file()})
        finally:
            installed.chmod(0o700)
            for path in installed.rglob('*'):
                path.chmod(0o700 if path.is_dir() else 0o600)

    def test_same_turn_safe_replacement_and_cross_turn_protection(self):
        previous_env = os.environ.get('ROUTER_CONFIG_VARIABLES')
        try:
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wps-q1'}]})
            spec = {**SPEC, 'footer_text': 'Service note', 'page_numbering': True}
            create = self.cli('run_wps_task.py', 'create', 'report.wps', '--ai-notice', stdin=json.dumps(spec))
            self.assertEqual(create.returncode, 0, create.stderr)
            latest = json.loads(create.stdout)
            self.assertTrue(latest['same_turn_edit_ready'])
            for old, new in [('Reliable', 'Updated'), ('Updated', 'Final')]:
                previous = latest['sha256']
                process = self.cli('run_wps_edit.py', 'text', 'report.wps', 'report.wps',
                                   '--find', old, '--replace', new, '--expected-input-sha256', previous, '--ai-notice')
                self.assertEqual(process.returncode, 0, process.stderr)
                latest = json.loads(process.stdout)
                self.assertTrue(latest['archive_verified'])
                self.assertTrue(latest['same_turn_edit_ready'])
            before = (self.root / 'report.wps').read_bytes()
            stale = self.cli('run_wps_edit.py', 'text', 'report.wps', 'report.wps',
                             '--find', 'Final', '--replace', 'Stale', '--expected-input-sha256', previous)
            self.assertNotEqual(stale.returncode, 0)
            self.assertEqual(before, (self.root / 'report.wps').read_bytes())
            self.assertEqual(before, (self.root / 'output/wps-q1/report.wps').read_bytes())
            from read_wps import read_bytes
            self.assertIn('Final text', str(read_bytes((self.root / 'report.wps').read_bytes())))
            repeat = self.cli('run_wps_task.py', 'create', 'report.wps', stdin=json.dumps(SPEC))
            self.assertNotEqual(repeat.returncode, 0)
            main_bytes = (self.root / 'report.wps').read_bytes()
            arch_bytes = (self.root / 'output/wps-q1/report.wps').read_bytes()
            self.assertEqual(main_bytes, arch_bytes)
            self.assertEqual([p.name for p in (self.root / 'output/wps-q1').iterdir()], ['report.wps'])

            # Mid-edit failure preserves v3
            bad = self.cli('run_wps_task.py', 'create', 'report.wps', stdin='{bad json')
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual((self.root / 'report.wps').read_bytes(), main_bytes)
            self.assertEqual((self.root / 'output/wps-q1/report.wps').read_bytes(), arch_bytes)

            # Cross-turn switch to q2 refuses overwrite via run_wps_job.py
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wps-q2'}]})
            job = {'script': 'run_wps_task.py', 'arguments': ['create', 'report.wps', '--spec', '@spec'],
                   'output': 'report.wps', 'configs': {'spec': SPEC}}
            cross = self.cli('run_wps_job.py', stdin=json.dumps(job))
            self.assertNotEqual(cross.returncode, 0)
            self.assertEqual((self.root / 'report.wps').read_bytes(), main_bytes)
            revision = self.cli('run_wps_edit.py', 'text', 'report.wps', 'report.wps',
                                '--find', 'Final', '--replace', 'Cross turn', '--ai-notice')
            self.assertEqual(revision.returncode, 0, revision.stdout + revision.stderr)
            latest = json.loads(revision.stdout)
            revised = (self.root / latest['output']).read_bytes()
            self.assertEqual(latest['output'], 'report_第2版.wps')
            self.assertTrue(latest['same_turn_edit_ready'])
            self.assertEqual((self.root / 'report.wps').read_bytes(), main_bytes)
            self.assertEqual((self.root / 'output/wps-q1/report.wps').read_bytes(), arch_bytes)
            self.assertEqual((self.root / 'output/wps-q2' / latest['output']).read_bytes(), revised)
            self.assertEqual(revised.count(br'\fldinst PAGE'), 1)
            payload = read_bytes(revised, reading_mode='standard', include_related=True)
            self.assertEqual(payload['text'], 'Cross turn text')
            footer, = [item for item in payload['related_stories'] if item['type'] == 'footer']
            self.assertIn('Service note', footer['paragraphs'])
            self.assertEqual(footer['paragraphs'].count(NOTICE), 1)
        finally:
            if previous_env is None:
                os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            else:
                os.environ['ROUTER_CONFIG_VARIABLES'] = previous_env
