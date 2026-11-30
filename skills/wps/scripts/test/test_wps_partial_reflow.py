"""Explicit lossy reflow preserves recovered data and exposes omissions."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from read_wps import read_bytes
from run_wps_edit import _normalize_source_text_controls, execute_edit_task
from run_wps_task import create_document

SCRIPTS = Path(__file__).resolve().parents[1]


class PartialReflowTests(unittest.TestCase):
    def test_partial_result_seam_requires_opt_in_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'source.wps', Path(temporary) / 'copy.wps'
            task_api(create_document, {'page_numbering': False, 'blocks': [{'type': 'paragraph', 'text': '可靠😀正文'}]}, source)
            original = source.read_bytes()
            partial = read_bytes(original, reading_mode='standard')
            partial.update(status='partial', issues=[{'code': 'object_not_decoded'}], omitted_regions=[{'type': 'object'}])
            with patch('run_wps_edit.read_bytes', return_value=partial), self.assertRaises(ValueError):
                task_api(execute_edit_task, source, target, [])
            self.assertFalse(target.exists())
            calls = []
            def read_candidate(data, **options):
                calls.append(data)
                return partial if len(calls) == 1 else read_bytes(data, reading_mode='standard')
            with patch('run_wps_edit.read_bytes', side_effect=read_candidate):
                result = task_api(execute_edit_task, source, target, [], allow_lossy_reflow=True)
            self.assertTrue(result['partial'])
            self.assertEqual(result['source_issues'], partial['issues'])
            self.assertEqual(result['source_omitted_regions'], partial['omitted_regions'])
            self.assertNotIn('source_text_controls_normalized', result)
            self.assertIn('可靠😀正文', read_bytes(target.read_bytes(), reading_mode='standard')['text'])
            self.assertIn('部分内容重排副本', read_bytes(target.read_bytes(), reading_mode='standard')['text'])
            self.assertEqual(source.read_bytes(), original)
            with self.assertRaises(ValueError):
                task_api(execute_edit_task, source, target, [], allow_lossy_reflow=True)

    def test_actual_binary_partial_recovers_without_mocking_parser(self):
        from test_wps import document
        from test_wps_cfb import synthetic_cfb
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'partial.wps', Path(temporary) / 'copy.rtf'
            streams = document([('前\x00后\r'.encode('utf-16le'), False)])
            raw = synthetic_cfb({key[0]: value for key, value in streams.items()})
            source.write_bytes(raw)
            self.assertEqual(read_bytes(raw, reading_mode='standard')['status'], 'partial')
            result = task_api(execute_edit_task, source, target, [], allow_lossy_reflow=True)
            self.assertTrue(result['partial'])
            self.assertIn('前\ufffc后', read_bytes(target.read_bytes(), reading_mode='standard')['text'])
            self.assertEqual(source.read_bytes(), raw)

    def test_c0_source_controls_map_to_visible_rtf_text_without_changing_boundaries(self):
        paragraphs = ['a\vb\fc\ad\x00e\x01f\x08g\x1fh\r\n\t']
        tables = [[['x\fy\x07z\x01'], ['next', 'cell']]]
        counts = _normalize_source_text_controls(paragraphs, tables)
        self.assertEqual(paragraphs, ['a\nb\nc\td\ufffce\ufffcf\ufffcg\ufffch\r\n\t'])
        self.assertEqual(tables, [[['x\ny\tz\ufffc'], ['next', 'cell']]])
        self.assertEqual(counts, {
            'U+0000': 1,
            'U+0001': 2,
            'U+0007': 2,
            'U+0008': 1,
            'U+000B': 1,
            'U+000C': 2,
            'U+001F': 1,
        })

    def test_source_paragraph_and_table_controls_normalize_before_edit(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'source.wps', Path(temporary) / 'copy.rtf'
            task_api(create_document, {
                'blocks': [{'type': 'paragraph', 'text': 'A'},
                           {'type': 'table', 'rows': [['C', 'D']]}],
            }, source)
            original = source.read_bytes()
            parsed = read_bytes(original, reading_mode='standard')
            parsed['paragraphs'][0]['text'] = 'A\fB'
            parsed['tables'][0]['rows'][0][0]['text'] = 'C\fD'

            with patch('run_wps_edit.read_bytes', return_value=parsed), self.assertRaises(ValueError):
                task_api(execute_edit_task, source, target, [])
            self.assertFalse(target.exists())
            calls = []

            def controlled_read(data, **options):
                calls.append(data)
                return parsed if len(calls) == 1 else read_bytes(data, **options)

            operations = [
                {'operation': 'replace_text', 'find': 'A\nB', 'replace': 'A\nEdited'},
                {'operation': 'replace_text', 'find': 'C\nD', 'replace': 'Cell Updated'},
            ]
            with patch('run_wps_edit.read_bytes', side_effect=controlled_read):
                result = task_api(execute_edit_task, source, target, operations, allow_lossy_reflow=True)
            self.assertEqual(result['source_text_controls_normalized'], {'U+000C': 2})
            self.assertTrue(result['partial'])
            self.assertIn('Unsupported recovered source text controls were normalized for RTF output', result['losses'])
            rendered = read_bytes(target.read_bytes(), reading_mode='standard')
            self.assertIn('A\nEdited', rendered['text'])
            self.assertEqual([cell['text'] for cell in rendered['tables'][0]['rows'][0]],
                             ['Cell Updated', 'D'])
            self.assertIn('Original formatting, fields, objects and pagination are not preserved', result['losses'])
            self.assertEqual(source.read_bytes(), original)

    def test_rtf_rich_run_controls_normalize_before_replacement_without_double_counting(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'source.rtf', Path(temporary) / 'copy.rtf'
            original = br'{\rtf1\ansi A{\b \u12?B}\par}'
            source.write_bytes(original)
            result = task_api(execute_edit_task, source, target, [
                {'operation': 'replace_text', 'find': 'B', 'replace': 'C'},
            ], allow_lossy_reflow=True)
            self.assertEqual(result['source_text_controls_normalized'], {'U+000C': 1})
            rendered = read_bytes(target.read_bytes(), reading_mode='standard')
            self.assertIn('A\nC', rendered['text'])
            self.assertIn(r'\b ', target.read_text(encoding='ascii'))
            self.assertEqual(source.read_bytes(), original)

    def test_binary_structure_cli_normalizes_form_feed_and_archives_partial_output(self):
        from test_wps import document
        from test_wps_cfb import synthetic_cfb

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, target = root / 'recoverable.wps', root / 'reflow.rtf'
            streams = document([('前\f后\r'.encode('utf-16le'), False)])
            original = synthetic_cfb({key[0]: value for key, value in streams.items()})
            self.assertEqual(read_bytes(original, reading_mode='standard')['status'], 'ok')
            source.write_bytes(original)
            identity = source.stat()
            environment = os.environ.copy()
            environment['ROUTER_CONFIG_VARIABLES'] = json.dumps(
                {'commonParam': [{'name': 'questionId', 'value': 'wps-reflow-control-test'}]}
            )
            process = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(SCRIPTS / 'run_wps_edit.py'),
                 'structure', source.name, target.name, '--text', '新增段落', '--allow-lossy-reflow'],
                cwd=root, env=environment, text=True, encoding='utf-8', capture_output=True,
                timeout=30, check=False,
            )
            self.assertEqual(process.returncode, 3, process.stderr)
            receipt = json.loads(process.stdout)
            self.assertTrue(receipt['partial'])
            self.assertEqual(receipt['source_text_controls_normalized'], {'U+000C': 1})
            self.assertEqual(receipt['archive_status'], 'success')
            self.assertTrue(receipt['archive_verified'])
            self.assertEqual(receipt['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())
            archived = root / 'output' / 'wps-reflow-control-test' / target.name
            self.assertEqual(archived.read_bytes(), target.read_bytes())
            rendered = read_bytes(target.read_bytes(), reading_mode='standard')
            self.assertIn('前\n后', rendered['text'])
            self.assertTrue(rendered['paragraphs'][0]['text'].startswith('[部分内容重排副本'))
            self.assertNotIn('\f', rendered['text'])
            self.assertEqual(source.read_bytes(), original)
            after = source.stat()
            self.assertEqual((after.st_dev, after.st_ino, after.st_nlink),
                             (identity.st_dev, identity.st_ino, identity.st_nlink))

    def test_authored_unsupported_control_is_rejected_during_allowed_reflow(self):
        from run_wps_edit import main as edit_cli
        from test_task_cli_support import run_main
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'source.wps', Path(temporary) / 'authored.rtf'
            task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': 'Readable'}]}, source)
            original = source.read_bytes()
            stderr = io.StringIO()
            with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': json.dumps(
                    {'commonParam': [{'name': 'questionId', 'value': 'wps-reflow-control-test'}]})}), \
                    contextlib.redirect_stderr(stderr):
                code = run_main(edit_cli, [
                    'structure', str(source), str(target), '--replace-paragraph', '1',
                    '--text', 'Authored\fControl', '--allow-lossy-reflow',
                ])
            self.assertEqual(code, 1)
            self.assertIn('Unsupported text control character', stderr.getvalue())
            self.assertFalse(target.exists())
            self.assertFalse((Path(temporary) / 'output').exists())
            self.assertEqual(source.read_bytes(), original)

    def test_unknown_order_retains_paragraphs_and_tables_with_warning(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / 'source.wps', Path(temporary) / 'copy.wps'
            task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': '正文'}]}, source)
            parsed = read_bytes(source.read_bytes(), reading_mode='standard')
            parsed.pop('blocks')
            parsed['tables'] = [{'rows': [[{'text': '可靠单元格'}]]}]
            calls = []
            def read_candidate(data, **options):
                calls.append(data)
                return parsed if len(calls) == 1 else read_bytes(data, reading_mode='standard')
            with patch('run_wps_edit.read_bytes', side_effect=read_candidate):
                result = task_api(execute_edit_task, source, target, [], allow_lossy_reflow=True)
            self.assertTrue(result['partial'])
            self.assertEqual(result['order_status'], 'unknown_paragraphs_then_tables')
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['tables'][0]['rows'][0][0]['text'], '可靠单元格')


if __name__ == '__main__':
    unittest.main()
