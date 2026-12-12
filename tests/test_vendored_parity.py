"""Regression tests for the repository vendored-copy parity tool."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'check_vendored_parity.py'
SPEC = importlib.util.spec_from_file_location('vendored_parity_tool', TOOL)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f'cannot load parity tool from {TOOL}')
PARITY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PARITY
SPEC.loader.exec_module(PARITY)


class VendoredParityTests(unittest.TestCase):
    """Exercise checking and explicit synchronization in disposable repositories."""

    def setUp(self):
        resources = contextlib.ExitStack()
        self.addCleanup(resources.close)
        self.root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix='vendored-parity-')))
        catalog = Path('tools/artifact_lifecycle/upstream.json')
        self._copy_real_file(catalog)
        self.copies = PARITY.declared_copies(self.root)
        for copy in self.copies:
            self._copy_real_file(copy.source)
            self._copy_real_file(copy.target)

    def _copy_real_file(self, relative):
        """Copy one repository file into the disposable fixture."""
        source = ROOT / relative
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    def _invoke(self, arguments):
        """Run the public API with captured output and the fixture root."""
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = PARITY.main(arguments, root=self.root)
        return code, stdout.getvalue() + stderr.getvalue()

    def _snapshot(self):
        """Capture names, file contents, link targets, modes, and timestamps."""
        snapshot = {}
        for path in sorted(self.root.rglob('*')):
            relative = path.relative_to(self.root).as_posix()
            metadata = path.lstat()
            mode = stat.S_IMODE(metadata.st_mode)
            if path.is_symlink():
                value = ('link', os.readlink(path), mode, metadata.st_mtime_ns)
            elif path.is_dir():
                value = ('directory', mode, metadata.st_mtime_ns)
            else:
                value = ('file', path.read_bytes(), mode, metadata.st_mtime_ns)
            snapshot[relative] = value
        return snapshot

    def _target(self, copy):
        """Return one fixture target path and its repository-relative spelling."""
        return self.root / copy.target, copy.target.as_posix()

    def test_clean_check_is_read_only(self):
        """Default and explicit checks preserve matching files and directories."""
        before = self._snapshot()

        for arguments in ([], ['--check']):
            code, output = self._invoke(arguments)

            self.assertEqual(code, 0, output)
        self.assertEqual(self._snapshot(), before)

    def test_drift_check_reports_unified_diff_without_writing(self):
        """Show a unified diff for byte drift without changing the target."""
        target, relative = self._target(self.copies[0])
        original = target.read_bytes()
        target.write_bytes(original + b'\nfixture drift\n')
        before = self._snapshot()

        code, output = self._invoke(['--check'])

        self.assertEqual(code, 1, output)
        self.assertIn(target.name, output)
        self.assertIn('--- ', output)
        self.assertIn('+++ ', output)
        self.assertIn('@@', output)
        self.assertIn(relative, output)
        self.assertEqual(self._snapshot(), before)

    def test_sync_repairs_drift_preserves_mode_and_rechecks(self):
        """Restore exact bytes and keep an existing target's permissions."""
        target, relative = self._target(self.copies[0])
        expected = target.read_bytes()
        target.write_bytes(expected + b'\nfixture drift\n')
        target.chmod(0o640)

        code, output = self._invoke(['--sync'])

        self.assertEqual(code, 0, output)
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        self.assertEqual(self._invoke(['--check', '--target', relative])[0], 0)
        self.assertEqual(self._invoke(['--check'])[0], 0)

    def test_sync_repairs_packaged_copy(self):
        """Rewrite real sibling imports and preserve matching text in strings and comments."""
        copy = next(
            item for item in self.copies
            if item.target.as_posix() == 'skills/tll-xlsx/scripts/_artifact_runtime/output_location.py'
        )
        target, relative = self._target(copy)
        source = self.root / copy.source
        source.write_bytes(
            source.read_bytes()
            + b'\n# from router_config import marker\n'
            + b'_IMPORT_TEXT = "from router_config import marker"\n'
        )

        code, output = self._invoke(['--sync', '--target', relative])

        self.assertEqual(code, 0, output)
        text = target.read_text(encoding='utf-8')
        self.assertIn('from .router_config import RouterConfigError', text)
        self.assertIn('# from router_config import marker', text)
        self.assertIn('_IMPORT_TEXT = "from router_config import marker"', text)
        self.assertEqual(self._invoke(['--check', '--target', relative])[0], 0)

    def test_filtered_sync_changes_only_selected_target_and_rechecks(self):
        """Limit writes to the explicitly selected targets, including repeat selections."""
        first = self.copies[0]
        second = self.copies[1]
        first_target, first_relative = self._target(first)
        second_target, second_relative = self._target(second)
        first_expected = first_target.read_bytes()
        second_expected = second_target.read_bytes()
        first_target.write_bytes(first_expected + b'\nfirst drift\n')
        second_target.write_bytes(second_expected + b'\nsecond drift\n')

        code, output = self._invoke(['--sync', '--target', first_relative])

        self.assertEqual(code, 0, output)
        self.assertEqual(first_target.read_bytes(), first_expected)
        self.assertEqual(second_target.read_bytes(), second_expected + b'\nsecond drift\n')
        self.assertEqual(self._invoke(['--check', '--target', first_relative])[0], 0)
        self.assertEqual(self._invoke(['--check', '--target', second_relative])[0], 1)

        code, output = self._invoke([
            '--sync', '--target', first_relative, '--target', second_relative,
        ])

        self.assertEqual(code, 0, output)
        self.assertEqual(second_target.read_bytes(), second_expected)
        self.assertEqual(self._invoke(['--check'])[0], 0)

    def test_missing_selected_target_is_restored(self):
        """Report a missing copy during check and restore it during sync."""
        target, relative = self._target(self.copies[0])
        expected = target.read_bytes()
        target.unlink()

        code, output = self._invoke(['--check', '--target', relative])
        self.assertEqual(code, 1, output)
        self.assertIn(f'MISSING {relative}', output)
        self.assertFalse(target.exists())

        code, output = self._invoke(['--sync', '--target', relative])

        self.assertEqual(code, 0, output)
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(self._invoke(['--check'])[0], 0)

    def test_unknown_target_is_rejected_without_writing(self):
        """Reject an unknown argument before attempting any writes."""
        unknown = 'skills/unknown/scripts/archive_delivery.py'
        declared_target, _ = self._target(self.copies[0])
        declared_target.write_bytes(declared_target.read_bytes() + b'\nunknown target drift\n')
        before = self._snapshot()

        code, output = self._invoke(['--sync', '--target', unknown])

        self.assertEqual(code, 2, output)
        self.assertIn('unknown', output.lower())
        self.assertIn(unknown, output)
        self.assertEqual(self._snapshot(), before)

    def test_unexpected_tracked_basename_is_rejected_without_writing(self):
        """Detect an unregistered copy before syncing a declared target."""
        unexpected = Path('skills/unexpected/scripts/router_config.py')
        path = self.root / unexpected
        path.parent.mkdir(parents=True)
        path.write_bytes(b'unexpected tracked copy\n')
        declared_target, _ = self._target(self.copies[0])
        declared_target.write_bytes(declared_target.read_bytes() + b'\nunexpected sync drift\n')
        before = self._snapshot()

        code, output = self._invoke(['--sync'])

        self.assertEqual(code, 2, output)
        self.assertIn(unexpected.as_posix(), output)
        self.assertEqual(self._snapshot(), before)

    def test_sync_rejects_symlink_target_without_changing_link_or_referent(self):
        """Protect both an unexpected symlink and the file behind it."""
        target, relative = self._target(self.copies[0])
        target.unlink()
        referent = self.root / 'referent.bin'
        referent.write_bytes(b'outside target data\n')
        target.symlink_to(referent)
        before = referent.read_bytes()

        code, output = self._invoke(['--sync', '--target', relative])

        self.assertEqual(code, 2, output)
        self.assertTrue(target.is_symlink())
        self.assertEqual(os.readlink(target), str(referent))
        self.assertEqual(referent.read_bytes(), before)

    def test_sync_prepares_all_targets_before_first_publication(self):
        first, second = self.copies[:2]
        for copy in (first, second):
            target = self.root / copy.target
            target.write_bytes(target.read_bytes() + b'\n# before failing preparation\n')
        before = {copy.target: (self.root / copy.target).read_bytes() for copy in (first, second)}
        chmod = os.fchmod
        count = 0

        def fail_second_prepare(fd, mode):
            nonlocal count
            count += 1
            if count == 2:
                raise PermissionError('simulated second target permission failure')
            chmod(fd, mode)

        with patch.object(PARITY.os, 'fchmod', side_effect=fail_second_prepare):
            code, output = self._invoke(['--sync', '--target', str(first.target), '--target', str(second.target)])

        self.assertEqual(code, 2, output)
        self.assertIn('second target permission failure', output)
        self.assertNotIn('SYNCED', output)
        for relative, content in before.items():
            self.assertEqual((self.root / relative).read_bytes(), content)
        self.assertFalse(list(self.root.rglob('.*.sync-*')))

    def test_sync_restores_edit_made_between_verification_and_publication(self):
        target, relative = self._target(self.copies[0])
        original = target.read_bytes()
        target.write_bytes(original + b'\n# before sync\n')
        edited = original + b'\n# concurrent edit\n'
        exchange = PARITY._exchange_operation()
        exchanges = 0

        def exchange_with_concurrent_edit(parent, left, right):
            nonlocal exchanges
            exchanges += 1
            if exchanges == 1:
                target.write_bytes(edited)
            exchange(parent, left, right)

        with patch.object(PARITY, '_exchange_operation', return_value=exchange_with_concurrent_edit):
            code, output = self._invoke(['--sync', '--target', relative])

        self.assertEqual(code, 2, output)
        self.assertIn('displaced file restored', output)
        self.assertEqual(exchanges, 2)
        self.assertEqual(target.read_bytes(), edited)
        self.assertFalse(list(self.root.rglob('.*.sync-*')))

    def test_sync_rejects_relinked_parent_after_staging(self):
        target, relative = self._target(self.copies[0])
        prior = target.read_bytes() + b'\n# drift\n'
        target.write_bytes(prior)
        saved_parent = target.parent.with_name('saved-scripts')
        external = self.root / 'external'
        external.mkdir()
        (external / target.name).write_bytes(b'external file')
        verify = PARITY._verify_prepared
        calls = 0

        def verify_after_parent_edit(root_fd, entry):
            nonlocal calls
            calls += 1
            if calls == 2:
                target.parent.rename(saved_parent)
                target.parent.symlink_to(external, target_is_directory=True)
            verify(root_fd, entry)

        with patch.object(PARITY, '_verify_prepared', side_effect=verify_after_parent_edit):
            code, output = self._invoke(['--sync', '--target', relative])

        self.assertEqual(code, 2, output)
        self.assertIn('pending: ' + relative, output)
        self.assertEqual((external / target.name).read_bytes(), b'external file')
        self.assertEqual((saved_parent / target.name).read_bytes(), prior)
        self.assertFalse(list(saved_parent.glob('.*.sync-*')))


if __name__ == '__main__':
    unittest.main()
