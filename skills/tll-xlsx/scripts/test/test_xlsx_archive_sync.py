"""Public archive contract in the bundled copy; synthetic isolated files only."""
import errno
import hashlib
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from _artifact_runtime import archive_delivery as archive
from xlsx_delivery import finish_delivery, publish_output_bytes


class ArchiveSyncTests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.directory = tempfile.TemporaryDirectory(prefix='xlsx-archive-sync-')
        os.chdir(self.directory.name)
        self.environment = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'test'}]})})
        self.environment.start()
        self.publication = publish_output_bytes('report.csv', b'original')

    def tearDown(self):
        self.environment.stop()
        os.chdir(self.previous)
        self.directory.cleanup()

    def test_success_preserves_old_fields_and_adds_verified_notice(self):
        digest = hashlib.sha256(Path('report.csv').read_bytes()).hexdigest()
        result = archive.archive_delivery([Path('report.csv')], [], expected_sha256=digest)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['archive_status'], 'success')
        self.assertEqual(result['archive_message'], '归档完成')
        self.assertTrue(result['files'][0]['archive_verified'])
        self.assertEqual(Path('report.csv').read_bytes(), Path('output/test/report.csv').read_bytes())
        self.assertIn('云空间', result['archive_user_notice'])
        self.assertNotIn('output/test', result['archive_user_notice'])

    def test_changed_source_or_corrupt_archive_is_failed_without_rollback(self):
        real_copy = archive._copy_main_to_archive
        for kind in ('source', 'archive'):
            with self.subTest(kind=kind):
                name = kind + '.csv'
                publication = publish_output_bytes(name, b'original')
                def change_after_copy(*args, changed_path=name if kind == 'source' else None, **kwargs):
                    target = real_copy(*args, **kwargs)
                    Path(changed_path if changed_path is not None else target).write_bytes(b'changed')
                    return target
                with patch.object(archive, '_copy_main_to_archive', side_effect=change_after_copy):
                    result = finish_delivery({'status': 'exported', 'sentinel': 42, **publication}, name)
                self.assertEqual(result['status'], 'exported')
                self.assertEqual(result['sentinel'], 42)
                delivery = result['delivery']
                self.assertEqual(delivery['archive_status'], 'failed')
                self.assertEqual(delivery['files'][0]['error_code'],
                                 'archive_conflict' if kind == 'archive' else 'archive_copy_or_verification_failed')
                self.assertIs(delivery['files'][0]['archive_verified'], False)
                self.assertEqual(Path(name).read_bytes(), b'changed' if kind == 'source' else b'original')

    def test_os_errors_are_classified_without_claiming_archive_success(self):
        for code, expected in [(errno.EXDEV, 'archive_cross_device'), (errno.EACCES, 'archive_permission_denied'),
                               (errno.EPERM, 'archive_permission_denied'), (errno.ENOSPC, 'archive_storage_full')]:
            with self.subTest(code=code), patch.object(archive, '_copy_main_to_archive', side_effect=OSError(code, 'injected')):
                digest = hashlib.sha256(Path('report.csv').read_bytes()).hexdigest()
                result = archive.archive_delivery([Path('report.csv')], [], expected_sha256=digest)
                self.assertEqual(result['files'][0]['error_code'], expected)
                self.assertEqual(result['archive_status'], 'failed')
                self.assertIs(result['files'][0]['archive_verified'], False)
                self.assertEqual(Path('report.csv').read_bytes(), b'original')

    def test_wrapper_exception_and_skip_keep_business_result_and_notice(self):
        with patch('xlsx_delivery.archive_delivery', side_effect=RuntimeError('injected')):
            result = finish_delivery({'status': 'success', **self.publication}, 'report.csv')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertEqual(result['delivery']['archive_message'], '归档未完成')
        self.assertIn('archive_user_notice', result['delivery'])
        self.assertTrue(result['cleanup_complete'])
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': 'invalid'}):
            result = finish_delivery({'status': 'success', **self.publication}, 'report.csv')
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertIs(result['delivery']['files'][0]['archive_verified'], False)

    def test_unready_publication_names_all_blockers_before_archiving(self):
        cases = (
            ('status', 'failed', 'business_result_not_accepted'),
            ('output_written', False, 'final_output_not_published'),
            ('publication_verification', 'failed', 'publication_not_verified'),
        )
        for field, value, reason in cases:
            with self.subTest(field=field), patch('xlsx_delivery.archive_delivery') as copy:
                published = {'status': 'success', **self.publication, field: value}
                result = finish_delivery(published, 'report.csv')
                self.assertEqual(result['archive_status'], 'failed')
                self.assertFalse(result['archive_attempted'])
                self.assertFalse(result['same_turn_edit_ready'])
                self.assertEqual(result['delivery']['reason_code'], 'delivery_not_ready')
                self.assertEqual(result['delivery']['blocking_reasons'], [reason])
                self.assertEqual(result['delivery']['files'][0]['output'], 'report.csv')
                copy.assert_not_called()
        self.assertFalse(Path('output').exists())

    def test_missing_or_invalid_publication_digest_fails_without_copying(self):
        for digest in (None, 'not-a-sha256'):
            with self.subTest(digest=digest), patch('xlsx_delivery.archive_delivery') as copy:
                published = {'status': 'success', **self.publication, 'published_sha256': digest}
                result = finish_delivery(published, 'report.csv')
                self.assertEqual(result['delivery']['reason_code'], 'delivery_verification_failed')
                self.assertEqual(result['delivery']['diagnostic_code'], 'publication_evidence_missing')
                self.assertNotIn('sha256', result)
                copy.assert_not_called()
        self.assertFalse(Path('output').exists())

    def test_same_bytes_under_a_new_inode_do_not_reuse_publication(self):
        name = Path('report.csv')
        original = name.rename('original.csv')
        name.write_bytes(original.read_bytes())
        with patch('xlsx_delivery.archive_delivery') as copy:
            result = finish_delivery({'status': 'exported', **self.publication}, name)
        copy.assert_not_called()
        self.assertEqual(result['delivery']['diagnostic_code'], 'publication_type_or_size_changed')
        self.assertFalse(result['archive_verified'])
        self.assertFalse(Path('output').exists())

    def test_replacement_after_archive_loses_verification_without_rollback(self):
        real_archive = archive.archive_delivery

        def replace_after_archive(outputs, protected, *, expected_sha256):
            delivery = real_archive(outputs, protected, expected_sha256=expected_sha256)
            self.assertTrue(delivery['archive_verified'])
            original = Path(outputs[0]).rename('original.csv')
            Path(outputs[0]).write_bytes(original.read_bytes())
            return delivery

        with patch('xlsx_delivery.archive_delivery', side_effect=replace_after_archive):
            result = finish_delivery({'status': 'exported', **self.publication}, 'report.csv')
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertFalse(result['same_turn_edit_ready'])
        self.assertEqual(result['delivery']['completed_count'], 0)
        self.assertEqual(Path('output/test/report.csv').read_bytes(), b'original')
        self.assertEqual(Path('report.csv').read_bytes(), b'original')

    def test_readonly_standalone_install_needs_no_neighbor_skill(self):
        source = Path(__file__).resolve().parents[2]
        install = Path('install').resolve()
        shutil.copytree(source, install, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        files = [path for path in install.rglob('*') if path.is_file()]
        before = {path.relative_to(install).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
        directories = [path for path in install.rglob('*') if path.is_dir()] + [install]
        try:
            for path in files:
                path.chmod(0o444)
            for path in directories:
                path.chmod(0o555)
            code = ('import sys,json; sys.path.insert(0,sys.argv[1]); '
                    'from xlsx_delivery import finish_delivery,publish_output_bytes; '
                    'publication=publish_output_bytes("standalone.csv",b"original"); '
                    'print(json.dumps(finish_delivery({"status":"exported",**publication},"standalone.csv")))')
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(install / 'scripts')],
                                    capture_output=True, text=True, env={**os.environ, 'PATH': ''}, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)['delivery']['files'][0]['archive_verified'])
            after = {path.relative_to(install).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
            self.assertEqual(before, after)
            self.assertFalse(list(install.rglob('__pycache__')))
        finally:
            for path in directories:
                path.chmod(0o755)
            for path in files:
                path.chmod(0o644)


if __name__ == '__main__':
    unittest.main()
