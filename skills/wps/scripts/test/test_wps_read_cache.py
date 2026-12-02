"""The task-local snapshot must not replace WPS's source/cursor checks."""
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from wps_maximum_pages import assemble_pages
from wps_rtf_builder import build_document_from_spec


SCRIPT = Path(__file__).resolve().parents[1] / 'read_wps.py'


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Path(self.temp) / 'input.rtf'
        self.source.write_text(build_document_from_spec({'blocks': [
            {'type': 'paragraph', 'text': f'{index:04}预算与核验完成情况，金额 128,450.00 元。'}
            for index in range(1000)
        ]}).render(), encoding='ascii')

    def cli(self, *args, no_input=False):
        command = [sys.executable, '-I', '-S', '-B', str(SCRIPT)]
        if not no_input:
            command.append(self.source.name)
        response = subprocess.run(command + list(args), capture_output=True, cwd=self.temp)
        return response, json.loads(response.stdout) if response.stdout else None

    def files(self):
        return list(Path(self.temp).glob('.wps-read-*.cache'))

    def pages(self, *args):
        all_pages = []
        while True:
            process, page = self.cli(*args)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertLessEqual(len(process.stdout), 32768)
            self.assertNotIn('next_cursor', page)
            all_pages.append(page)
            args = page['next_arguments']
            if args is None:
                return all_pages

    def test_opt_in_assembly_matches_uncached_and_terminal_removes(self):
        ordinary = self.pages()
        self.assertEqual(self.files(), [])
        cached = self.pages('--cache')
        self.assertGreater(len(cached), 1)
        self.assertTrue(any(arg.startswith('--cache-token=') for arg in cached[0]['next_arguments']))
        self.assertEqual(self.files(), [])
        self.assertEqual(assemble_pages(cached), assemble_pages(ordinary))

    def test_source_change_errors_then_explicit_cleanup_and_absent_fallback(self):
        _, first = self.cli('--cache', '--page-size', '8000')
        args = first['next_arguments']
        token = next(arg.split('=', 1)[1] for arg in args if arg.startswith('--cache-token='))
        cache_file, = self.files()
        original_source = self.source.read_bytes()
        self.source.write_bytes(original_source + b' ')
        result, failure = self.cli(*args)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(failure['status'], 'read_cache_error')
        self.assertTrue(cache_file.exists())
        self.source.write_bytes(original_source)
        status, removed = self.cli('--release-cache', token, no_input=True)
        self.assertEqual((status.returncode, removed['cache_removed']), (0, True))
        result, page = self.cli(*args)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(page['start'], first['end'])
        self.assertFalse(any(arg.startswith('--cache-token=') for arg in page['next_arguments']))

    def test_inline_never_stores_and_tampered_file_is_retained(self):
        _, first = self.cli('--cache')
        args = first['next_arguments']
        file, = self.files()
        checksum = hashlib.sha256(file.read_bytes()).hexdigest()
        file.write_bytes(file.read_bytes() + b' ')
        result, payload = self.cli(*args)
        self.assertEqual((result.returncode, payload['status']), (1, 'read_cache_error'))
        self.assertNotEqual(hashlib.sha256(file.read_bytes()).hexdigest(), checksum)
        self.source.write_bytes(b'{\\rtf1 small}')
        process, inline = self.cli('--cache')
        self.assertEqual(process.returncode, 0)
        self.assertEqual(inline['schema_version'], 'wps_content_v1')
        self.assertEqual(self.files(), [file])

    def test_cache_rejects_wrong_options_cursor_and_symlinks(self):
        _, first = self.cli('--cache')
        args = first['next_arguments']
        token = next(arg.split('=', 1)[1] for arg in args if arg.startswith('--cache-token='))
        process, payload = self.cli(*args, '--hidden-text', 'exclude')
        self.assertEqual((process.returncode, payload['status']), (1, 'read_cache_error'))
        changed = args.copy()
        changed[changed.index('--cursor') + 1] = 'not-a-cursor'
        process, payload = self.cli(*changed)
        self.assertEqual((process.returncode, payload['status']), (1, 'output_view_error'))
        cache, = self.files()
        original = cache.read_bytes()
        destination = cache.with_name('payload')
        cache.rename(destination)
        cache.symlink_to(destination.name)
        for flags, no_input in ((args, False), (['--release-cache', token], True)):
            process, payload = self.cli(*flags, no_input=no_input)
            self.assertEqual((process.returncode, payload['status']), (1, 'read_cache_error'))
        self.assertTrue(cache.is_symlink())
        self.assertEqual(destination.read_bytes(), original)
        for options in (('--reading-mode', 'maximum'), ('--profile', 'full'),
                        ('--reading-mode', 'standard', '--heading-only')):
            process, _ = self.cli('--cache', *options)
            self.assertEqual(process.returncode, 2)

    def test_failure_to_deliver_stdout_cleans_new_snapshot(self):
        # Exercise the real implementation before the terminal outer CLI handler,
        # with a deterministic failing stdout rather than a subprocess race.
        from argparse import Namespace
        import os
        from unittest.mock import patch
        from read_wps import _cached_content_cli

        def blocked(*_args, **_kwargs):
            self.assertEqual(len(self.files()), 1)
            raise BrokenPipeError

        def invoke():
            options = dict(reading_mode='content')
            args = Namespace(input=self.source.name, cache=True, cache_token=None,
                             release_cache=None, page_size=None, cursor=None,
                             max_output_chars=None, max_output_bytes=None, profile='content',
                             reading_mode='content', binary_paragraph_sources=False)
            with patch('wps_read_view.print_json_record', side_effect=blocked):
                _cached_content_cli(args, options, explicit_page=False)

        previous = Path.cwd()
        os.chdir(self.temp)
        try:
            with self.assertRaises(BrokenPipeError):
                invoke()
        finally:
            os.chdir(previous)
        self.assertEqual(self.files(), [])
