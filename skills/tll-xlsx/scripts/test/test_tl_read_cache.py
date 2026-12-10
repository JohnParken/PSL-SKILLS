# SPDX-License-Identifier: MIT
"""Exercise task-local parsed snapshots through the CLI and filesystem boundary."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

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
        target = book.create_sheet('Budget Summary')
        target['A1'], target['A2'], target['B2'] = '预算', '0007', '=2+2'
        target.merge_cells('A1:B1')
        target.freeze_panes = 'A3'
        table_sheet = book.create_sheet('Data table')
        table_sheet.append(['Code', 'Amount'])
        table_sheet.append(['0007', 42])
        table_sheet.add_table(Table(displayName='Details', ref='A1:B2'))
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
        cache_files = list(self.root.glob('.tll-xlsx-read-*.cache'))
        self.assertEqual(len(cache_files), 1)
        return cache_files[0]

    def read_all(self, cache=False):
        args = self.initial + (['--cache'] if cache else [])
        actual, token = [], None
        for _ in range(128):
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
        from tl_content_page import expand_row_cells

        original = self.source.read_bytes()
        normal, _ = self.read_all()
        self.assertEqual(set(self.root.iterdir()), {self.source})
        cached, token = self.read_all(cache=True)
        self.assertEqual(normal, cached)
        row_items = [item for item in cached if item['kind'] == 'row']
        visible_rows = {1, 2, *range(4, 13)}
        self.assertEqual({item['row'] for item in row_items}, visible_rows)
        cells = {}
        fragments = {}
        for item in row_items:
            for ref, cell in expand_row_cells(item).items():
                self.assertNotIn(ref, cells)
                cells[ref] = cell
        for item in cached:
            if item['kind'] == 'record_fragment':
                fragments.setdefault(item['record_id'], []).append(item)
        for pieces in fragments.values():
            pieces.sort(key=lambda fragment: fragment['offset'])
            self.assertEqual(pieces[0]['offset'], 0)
            self.assertEqual([piece['offset'] for piece in pieces],
                             [sum(len(part['text']) for part in pieces[:index]) for index in range(len(pieces))])
            text = ''.join(piece['text'] for piece in pieces)
            self.assertEqual(len(text), pieces[0]['total_chars'])
            reconstructed = json.loads(text)
            for ref, cell in expand_row_cells(reconstructed).items():
                self.assertNotIn(ref, cells)
                cells[ref] = cell
        self.assertEqual(set(cells), {f'{col}{row}' for row in visible_rows for col in 'ABC'})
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

    def test_previous_projection_cache_cannot_be_reused_but_can_be_released(self):
        source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        legacy_binding = hashlib.sha256(json.dumps(
            [source_hash, self.source.name, False, 8], separators=(',', ':'),
        ).encode()).hexdigest()
        snapshot = {'schema_version': 'tl_xlsx_content_v1', 'status': 'ok', 'sheets': []}
        cache = tl_read_cache.ReadCache()
        try:
            token = cache.store(legacy_binding, snapshot)
            self.assertIsNotNone(token)
            cache.handoff()
        finally:
            cache.close()
        stale, _ = self.invoke('preview', 'source.xlsx', '--cache-token', token, status=1)
        self.assertIn('restart the read', stale['message'])
        self.cache_file()
        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'released')
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_missing_cache_resumes_inside_same_oversized_record_fragment(self):
        from openpyxl import load_workbook

        book = load_workbook(self.source)
        book['--数据']['C1'] = '中' * 14000
        book.save(self.source)
        book.close()

        args = ['--sheet=--数据', '--range', 'A1:C12', '--page-size', '3',
                '--max-output-chars', '1900', '--max-output-bytes', '1900', '--cache']
        page, size = self.invoke('read', 'source.xlsx', *args)
        self.assertLessEqual(size, 1900)
        token = self.token(page)
        fragments = []
        while not fragments:
            self.assertTrue(page['has_more'])
            page, size = self.invoke('read', 'source.xlsx', *page['next_arguments'])
            self.assertLessEqual(size, 1900)
            self.assertEqual(self.token(page), token)
            fragments = [item for item in page['items'] if item['kind'] == 'record_fragment']
        self.assertTrue(token)
        self.assertEqual(fragments[0]['offset'], 0)
        self.assertTrue(page['has_more'])
        self.assertLess(fragments[-1]['offset'] + len(fragments[-1]['text']), fragments[-1]['total_chars'])

        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'released')
        next_args = page['next_arguments']
        while fragments[-1]['offset'] + len(fragments[-1]['text']) < fragments[-1]['total_chars']:
            page, size = self.invoke('read', 'source.xlsx', *next_args)
            self.assertLessEqual(size, 1900)
            self.assertFalse(any(arg.startswith('--cache-token') for arg in page['next_arguments'] or []))
            current = [item for item in page['items'] if item['kind'] == 'record_fragment']
            self.assertTrue(current)
            self.assertEqual(current[0]['record_id'], fragments[0]['record_id'])
            self.assertEqual(current[0]['offset'], fragments[-1]['offset'] + len(fragments[-1]['text']))
            fragments.extend(current)
            next_args = page['next_arguments']

        text = ''.join(item['text'] for item in fragments)
        self.assertEqual(len(text), fragments[0]['total_chars'])
        record = json.loads(text)
        self.assertEqual(record['kind'], 'row')
        value = record['cells']['C']['v'] if isinstance(record['cells']['C'], dict) else record['cells']['C']
        self.assertEqual(value, '中' * 14000)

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

    def test_preview_jumps_between_sheets_without_consuming_pagination_cache(self):
        args = [arg for arg in self.initial if arg != '--visible-only']
        first, _ = self.invoke('read', 'source.xlsx', *args, '--cache')
        token = self.token(first)
        cache_file = self.cache_file()
        original = cache_file.read_bytes()
        for selection in (('--sheet=Budget Summary', '--range', 'A1:C4', '--max-rows', '3'),
                          ('--sheet=--数据', '--range', 'A2:C3'), ('--sheet=Data table',)):
            cold, _ = self.invoke('preview', 'source.xlsx', *selection)
            warm, _ = self.invoke('preview', 'source.xlsx', *selection, '--cache-token', token)
            self.assertEqual(cold, warm)
        self.assertEqual(warm['tables'][0]['ref'], 'A1:B2')
        layout, _ = self.invoke('preview', 'source.xlsx', '--sheet=Budget Summary', '--cache-token', token)
        self.assertEqual(layout['merges'], ['A1:B1'])
        self.assertEqual(layout['rows'][1]['cells']['A'], '0007')
        self.assertEqual(layout['formula_cells'][0]['cell'], 'B2')
        self.assertEqual(layout['frozen_panes'], 'A3')
        self.assertEqual(cache_file.read_bytes(), original)
        second, _ = self.invoke('read', 'source.xlsx', *first['next_arguments'])
        self.assertEqual(second['start'], first['returned_items'])
        self.assertEqual(self.token(second), token)
        self.assertEqual(self.invoke('release-cache', token)[0]['status'], 'released')
        cold, _ = self.invoke('preview', 'source.xlsx')
        missing, _ = self.invoke('preview', 'source.xlsx', '--cache-token', token)
        self.assertEqual(cold, missing)
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_preview_rejects_incompatible_or_tampered_cache_and_streaming_conflict(self):
        _, filtered = self.first()
        bad, _ = self.invoke('preview', 'source.xlsx', '--cache-token', filtered, status=1)
        self.assertEqual(bad['error_code'], 'read_cache_error')
        self.invoke('release-cache', filtered)
        first, _ = self.invoke('read', 'source.xlsx', '--page-size', '2', '--cache')
        token = self.token(first)
        self.invoke('preview', 'source.xlsx', '--cache-token', token, '--streaming', status=2)
        self.invoke('preview', 'source.xlsx', '--cache-token', token, '--sheet=No such worksheet', status=1)
        self.invoke('preview', 'source.xlsx', '--cache-token', token, '--max-rows', '0', status=1)
        other = self.root / 'same-bytes.xlsx'
        shutil.copyfile(self.source, other)
        for filename, supplied_token in ((other.name, token), ('source.xlsx', 'invalid')):
            failure, _ = self.invoke('preview', filename, '--cache-token', supplied_token, status=1)
            self.assertEqual(failure['error_code'], 'read_cache_error')
        saved = self.source.read_bytes()
        self.source.write_bytes(saved + b'changed')
        changed, _ = self.invoke('preview', 'source.xlsx', '--cache-token', token, status=1)
        self.assertEqual(changed['error_code'], 'read_cache_error')
        self.source.write_bytes(saved)
        cache_file = self.cache_file()
        with cache_file.open('ab') as writable:
            writable.write(b'tampered')
        failure, _ = self.invoke('preview', 'source.xlsx', '--cache-token', token, status=1)
        self.assertEqual(failure['error_code'], 'read_cache_error')
        self.assertTrue(cache_file.exists())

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
