"""Exercise the explicitly enabled ET cache through both content-page CLI entrypoints."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_wps_ooxml_sheet import package, T


class ReadCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / '预算.et'
        rows = ''.join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 21))
        self.source.write_bytes(package(overrides={
            'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{T}"><sheetData>{rows}</sheetData></worksheet>'}))
        self.initial = ['--content-page', '--sheet=Data', '--range', 'A1:A20', '--page-size', '3',
                        '--max-output-chars', '2900', '--max-output-bytes', '2900']

    def run_et(self, *args, status=(0, 3), direct=False):
        command = [sys.executable, '-I', '-S', '-B', str(SCRIPTS / ('read_et.py' if direct else 'et_cli.py'))]
        if not direct:
            command.append('run')
        proc = subprocess.run(command + list(args), cwd=self.root, capture_output=True, check=False, timeout=30)
        self.assertIn(proc.returncode, status, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout) if proc.stdout else None, len(proc.stdout)

    @staticmethod
    def token(page):
        return next((a.partition('=')[2] for a in page['next_arguments'] or [] if a.startswith('--cache-token=')), None)

    def snapshot(self):
        paths = list(self.root.glob('.et-read-*.cache'))
        self.assertEqual(len(paths), 1)
        return paths[0]

    def collect(self, cached):
        args = self.initial + (['--cache'] if cached else [])
        items = []
        for i in range(12):
            page, size = self.run_et(self.source.name, *args, direct=bool(i % 2))
            self.assertLessEqual(size, 2900)
            self.assertEqual(page['start'], len(items))
            self.assertNotIn('next_cursor', page)
            self.assertNotIn('continuation_entrypoint', page)
            items.extend(page['items'])
            args = page['next_arguments']
            if not page['has_more']:
                self.assertIsNone(args)
                return items
            self.assertEqual(bool(self.token(page)), cached)
            if cached:
                self.assertEqual(self.snapshot().stat().st_mode & 0o777, 0o600)
        self.fail('Paging did not complete')

    def test_cached_and_uncached_are_equal_and_terminal_cache_is_removed(self):
        expected = self.collect(False)
        self.assertEqual(set(self.root.iterdir()), {self.source})
        self.assertEqual(self.collect(True), expected)
        self.assertEqual(set(self.root.iterdir()), {self.source})
        self.assertEqual(len([item for item in expected if item['kind'] == 'row']), 20)

    def test_explicit_release_and_missing_cache_fallback(self):
        page, _ = self.run_et(self.source.name, '--cache', *self.initial)
        token = self.token(page)
        self.assertTrue(self.run_et('--release-cache', token)[0]['cache_released'])
        self.assertFalse(self.run_et('--release-cache=' + token)[0]['cache_released'])
        nxt, _ = self.run_et(self.source.name, *page['next_arguments'])
        self.assertIsNone(self.token(nxt))
        self.assertEqual(nxt['start'], page['returned_items'])

    def test_change_source_options_link_and_payload_fail_closed(self):
        page, _ = self.run_et(self.source.name, '--cache', *self.initial)
        token = self.token(page)
        cache = self.snapshot()
        flags = page['next_arguments']
        changed, _ = self.run_et(self.source.name, *flags, '--compatibility', 'strict', status=(1,))
        self.assertEqual(changed['status'], 'read_cache_error')
        raw = self.source.read_bytes()
        self.source.write_bytes(raw + b'a')
        changed, _ = self.run_et(self.source.name, *flags, status=(1,))
        self.assertEqual(changed['status'], 'read_cache_error')
        self.source.write_bytes(raw)
        moved = self.root / 'moved'
        cache.rename(moved)
        cache.symlink_to(moved.name)
        unsafe, _ = self.run_et('--release-cache', token, status=(1,))
        self.assertEqual(unsafe['status'], 'read_cache_error')
        self.assertTrue(cache.is_symlink())
        cache.unlink()
        moved.rename(cache)
        cache.write_bytes(cache.read_bytes() + b'b')
        corrupt, _ = self.run_et(self.source.name, *flags, status=(1,))
        self.assertEqual(corrupt['status'], 'read_cache_error')
        self.assertTrue(cache.exists())

    def test_incompatible_modes_and_closed_stdout_do_not_strand_cache(self):
        for flag in ('--summary', '--all-content'):
            self.run_et(self.source.name, '--cache', flag, status=(2,))
        full, _ = self.run_et(self.source.name, '--cache')
        self.assertIsNone(full['next_arguments'])
        self.assertEqual(set(self.root.iterdir()), {self.source})
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            process = subprocess.run([sys.executable, '-I', '-S', '-B', str(SCRIPTS / 'read_et.py'),
                                      self.source.name, '--cache', *self.initial], cwd=self.root,
                                     stdout=write_fd, stderr=subprocess.PIPE, timeout=30, check=False)
        finally:
            os.close(write_fd)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(set(self.root.iterdir()), {self.source})


if __name__ == '__main__':
    unittest.main()
