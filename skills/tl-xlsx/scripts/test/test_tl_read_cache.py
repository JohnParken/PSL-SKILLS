# SPDX-License-Identifier: MIT
"""Exercise task-local parsed snapshots through the CLI and filesystem boundary."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from task_directory import TaskDirectory

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import tl_read_cache  # pylint: disable=wrong-import-position


class ReadCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TaskDirectory())).resolve()
        self.source = self.root / 'source.xlsx'
        book = Workbook()
        sheet = book.active
        sheet.title = '--数据'
        for index in range(12):
            sheet.append([f'{index:04}', index, '贷款比较' * 30])
        sheet.row_dimensions[3].hidden = True
        sheet['B5'].number_format = '0.00%'
        sheet['B6'] = '=2+2'
        book.save(self.source)
        book.close()
        self.initial = ['--sheet=--数据', '--range', 'A1:C12', '--visible-only', '--page-size', '3',
                        '--max-output-chars', '1900', '--max-output-bytes', '1900']

    def invoke(self, *args, directory=None, status=0):
        cmd = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run', *args]
        proc = subprocess.run(cmd, cwd=directory or self.root, capture_output=True, timeout=30, check=False)
        code = (status,) if isinstance(status, int) else status
        self.assertIn(proc.returncode, code, proc.stdout.decode() + proc.stderr.decode())
        return json.loads(proc.stdout) if proc.stdout else None, len(proc.stdout)

    def first(self):
        page, _ = self.invoke('read', 'source.xlsx', *self.initial, '--cache')
        return page, self.token(page)

    @staticmethod
    def token(page):
        values = [arg.split('=', 1)[1] for arg in page['next_arguments'] if arg.startswith('--cache-token=')]
        assert len(values) == 1
        return values[0]

    def cache_file(self):
        cache_files = list(self.root.glob('.tl-xlsx-read-*.cache'))
        self.assertEqual(len(cache_files), 1)
        return cache_files[0]

    def read_all(self, cache=False):
        args = self.initial + (['--cache'] if cache else [])
        actual, token = [], None
        for _ in range(12):
            page, size = self.invoke('read', 'source.xlsx', *args)
            self.assertLessEqual(size, 1900)
            self.assertNotIn('next_cursor', page)
            self.assertNotIn('cache', page)
            actual.extend(page['items'])
            args = page['next_arguments']
            if not page['has_more']:
                self.assertIsNone(args)
                return actual, token
            if cache:
                self.assertEqual(self.cache_file().stat().st_mode & 0o777, 0o600)
                token = token or self.token(page)
                self.assertEqual(self.token(page), token)
            else:
                self.assertFalse(any(arg.startswith('--cache-token') for arg in args))
        self.fail('Pages did not terminate')

    def test_cli_lossless_pages_terminal_cleanup_and_idempotent_release(self):
        original = self.source.read_bytes()
        normal, _ = self.read_all()
        self.assertEqual(set(self.root.iterdir()), {self.source})
        cached, token = self.read_all(cache=True)
        self.assertEqual(normal, cached)
        self.assertEqual([item['row'] for item in cached if item['kind'] == 'row'], [1, 2, *range(4, 13)])
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source})
        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'already_absent')

    def test_missing_cache_falls_back_without_creating_new_state(self):
        page, token = self.first()
        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'released')
        nxt, _ = self.invoke('read', 'source.xlsx', *page['next_arguments'])
        self.assertEqual(nxt['start'], page['returned_items'])
        self.assertEqual(set(self.root.iterdir()), {self.source})
        self.assertTrue(nxt['next_arguments'])
        self.assertFalse(any(arg.startswith('--cache-token') for arg in nxt['next_arguments']))

    def test_reject_changed_source_or_parse_options_and_keep_original_cache(self):
        page, token = self.first()
        changed = [arg for arg in page['next_arguments'] if arg != '--visible-only']
        fail, _ = self.invoke('read', 'source.xlsx', *changed, status=1)
        self.assertEqual(fail['error_code'], 'read_cache_error')
        original = self.source.read_bytes()
        with self.source.open('ab') as stream:
            stream.write(b'updated')
        fail, _ = self.invoke('read', 'source.xlsx', *page['next_arguments'], status=1)
        self.assertEqual(fail['error_code'], 'read_cache_error')
        self.cache_file()
        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'released')
        self.assertNotEqual(original, self.source.read_bytes())

    def test_retain_modified_symlink_hardlink_and_cross_task_cache(self):
        page, token = self.first()
        cache_file = self.cache_file()
        other_root = Path(self.enterContext(TaskDirectory())).resolve()
        shutil.copyfile(self.source, other_root / self.source.name)
        foreign_cache = other_root / cache_file.name
        shutil.copyfile(cache_file, foreign_cache)
        foreign_cache.chmod(0o600)
        fail, _ = self.invoke('read', 'source.xlsx', *page['next_arguments'], directory=other_root, status=1)
        self.assertEqual(fail['error_code'], 'read_cache_error')
        self.assertTrue(foreign_cache.exists())
        link = self.root / 'keep'
        os.link(cache_file, link)
        self.assertEqual(self.invoke('release-cache', token, status=1)[0]['error_code'], 'read_cache_error')
        self.assertTrue(cache_file.exists())
        link.unlink()
        with cache_file.open('ab') as stream:
            stream.write(b'tampered')
        self.assertEqual(self.invoke('release-cache', token, status=1)[0]['error_code'], 'read_cache_error')
        self.assertTrue(cache_file.exists())
        cache_file.unlink()
        cache_file.symlink_to(self.source.name)
        self.assertEqual(self.invoke('release-cache', token, status=1)[0]['error_code'], 'read_cache_error')
        self.assertTrue(cache_file.is_symlink())

    def test_one_page_invalid_modes_and_undelivered_cache(self):
        page, _ = self.invoke('read', 'source.xlsx', '--cache', '--page-size', '100')
        self.assertIsNone(page['next_arguments'])
        self.assertEqual(set(self.root.iterdir()), {self.source})
        for mode in ('--summary', '--streaming', '--all-content', '--legacy-view'):
            self.invoke('read', 'source.xlsx', '--cache', mode, status=2)
        cmd = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py'), 'run',
               'read', 'source.xlsx', *self.initial, '--cache']
        read_fd, write_fd = os.pipe()
        os.close(read_fd)  # Guaranteed EPIPE, even if the child writes immediately.
        try:
            process = subprocess.run(cmd, cwd=self.root, stdout=write_fd, stderr=subprocess.PIPE, timeout=30, check=False)
        finally:
            os.close(write_fd)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_cache_cap_and_write_denial_do_not_allocate_files(self):
        cache = tl_read_cache.ReadCache()
        self.addCleanup(cache.close)
        with patch.object(tl_read_cache, 'MAX_BYTES', 8):
            self.assertIsNone(cache.store('unused', {'long': 'long payload'}))
        with patch.object(cache, '_open_root', side_effect=PermissionError):
            self.assertIsNone(cache.store('unused', {'long': 'long payload'}))
        self.assertIsNone(cache.pending)
