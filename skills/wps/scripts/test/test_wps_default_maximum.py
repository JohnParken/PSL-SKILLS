"""Default content-first, explicit legacy mode, and non-current revision boundaries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import read_wps
from test_wps_related_resilience import header_package
from test_wps_maximum_reading import ooxml_with_textbox
from test_wps_ooxml import package
from test_wps import document, synthetic_cfb


class DefaultMaximumTests(unittest.TestCase):
    @staticmethod
    def run_cli(directory, script, *args, payload=None):
        """Run the real WPS CLI with the task directory and isolated stdlib interpreter."""
        entry = Path(__file__).resolve().parents[1] / script
        environment = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({
            'commonParam': [{'name': 'questionId', 'value': 'wps-default-rtf'}],
        })}
        return subprocess.run([sys.executable, '-I', '-S', '-B', str(entry), *args], cwd=directory, env=environment,
                              capture_output=True, input=payload, text=True, check=False, timeout=30)

    def test_exported_layout_controls_allow_default_and_explicit_current_view(self):
        # Reduced LibreOffice 26.8 RTF export with Word/WPS default-font and session IDs.
        data = (
            br'{\rtf1\ansi\ansicpg1252\deff0\stshfdbch0\stshfloch0\stshfhich0\stshfbi0\adeflang1025'
            br'{\fonttbl{\f0\froman\fcharset0 Cambria;}}{\stylesheet{\s0\hyphpar0\contextualspace Normal;}}'
            br'\sectd\sbknone\sectrsid120\pgwsxn12240\pghsxn15840\marglsxn1800\margrsxn1800'
            br'\pard\plain\s0\pararsid101\charrsid102\hich\af0\loch\f0 Quarterly report\par'
            br'\trowd\trql\trleft0\ltrrow\tblrsid103\trftsWidth3\trwWidth8640\trpaddft3\trpaddt0'
            br'\trpaddfl3\trpaddl0\clpadft3\clpadt108\clftsWidth3\clwWidth4320\cellx4320'
            br'\clpadfr3\clpadr108\cellx8640\pard\plain\s0\intbl Item\cell Amount\cell\row'
            br'\pard End of report\par}'
        )
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'source.wps').write_bytes(data)
            for args in ((), ('--revisions', 'accepted')):
                with self.subTest(args=args):
                    run = self.run_cli(directory, 'read_wps.py', 'source.wps', *args)
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    result = json.loads(run.stdout)
                    self.assertEqual(result['status'], 'ok')
                    self.assertTrue(result['current_view_available'])
                    self.assertEqual(result['body'], [{'text': 'Quarterly report'}, {'table': 1}, {'text': 'End of report'}])
                    expected = [{'text': text, 'edit_target': {'operation': 'update_cell', 'table_index': 0,
                                                               'row': 0, 'col': col, 'expected_text': text}}
                                for col, text in enumerate(('Item', 'Amount'))]
                    self.assertEqual(result['tables'][0]['rows'], [expected])

    def test_unknown_layout_control_retains_stored_text_only_for_default_policy(self):
        data = br'{\rtf1\ansi\ansicpg1252 Before {\deleted Old}{\revised New}\wpsfuturelayout1\par After\par}'
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'source.wps').write_bytes(data)
            run = self.run_cli(directory, 'read_wps.py', 'source.wps')
            self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(result['text'], 'Before OldNew\nAfter')
            self.assertFalse(result['current_view_available'])
            self.assertEqual(result['content_view'], 'stored_text_not_verified_current')
            self.assertTrue({'current_revision_view_unresolved', 'rtf_revision_view_unknown'}
                            <= {note['code'] for note in result['notes']})
            for args in (('--revisions', 'accepted'), ('--reading-mode', 'standard', '--revisions', 'original'),
                         ('--reading-mode', 'standard', '--hidden-text', 'exclude')):
                with self.subTest(args=args):
                    rejected = self.run_cli(directory, 'read_wps.py', 'source.wps', *args)
                    self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
                    failure = json.loads(rejected.stdout)
                    self.assertEqual(failure['status'], 'unsupported')
                    self.assertIn('Unsupported RTF control prevents verified filtering: wpsfuturelayout', failure['message'])
                    self.assertIsNone(failure.get('text'))

    def test_default_reads_created_edited_and_rtf_exported_artifacts(self):
        spec = {'page_numbering': False, 'blocks': [{'type': 'paragraph', 'text': 'Initial text'}]}
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'source.docx').write_bytes(package('<w:p><w:r><w:t>Exported text</w:t></w:r></w:p>'))
            commands = (
                ('run_wps_task.py', ('create', 'created.wps', '--ai-notice'), json.dumps(spec), 'created.wps', 'Initial text'),
                ('run_wps_edit.py', ('text', 'created.wps', 'edited.wps', '--find', 'Initial', '--replace', 'Edited', '--ai-notice'),
                 None, 'edited.wps', 'Edited text'),
                ('export_wps.py', ('convert', 'source.docx', '-o', 'exported.wps', '--backend', 'rtf', '--ai-notice'),
                 None, 'exported.wps', 'Exported text'),
            )
            for script, args, payload, name, expected in commands:
                with self.subTest(script=script):
                    produced = self.run_cli(directory, script, *args, payload=payload)
                    self.assertEqual(produced.returncode, 0, produced.stdout + produced.stderr)
                    read = self.run_cli(directory, 'read_wps.py', name)
                    self.assertEqual(read.returncode, 3, read.stdout + read.stderr)
                    result = json.loads(read.stdout)
                    self.assertEqual(result['status'], 'partial')
                    self.assertTrue(result['current_view_available'])
                    self.assertIn(expected, result['text'])
                    self.assertNotIn('本内容由AI生成，仅供参考。', result['text'])
                    related = read_wps.read_bytes(Path(directory, name).read_bytes(), include_related=True)
                    self.assertEqual(related['status'], 'partial')
                    stories = related['related_stories']
                    footer, = [story for story in stories if story['type'] == 'footer']
                    self.assertEqual(footer['paragraphs'].count('本内容由AI生成，仅供参考。'), 1)

    def test_ai_notice_is_footer_only_canonical_and_idempotent(self):
        from wps_ai_notice import ensure_rtf_notice, notice_paragraph_rtf, verify_notice
        from wps_rtf_builder import build_document_from_spec

        notice = '本内容由AI生成，仅供参考。'
        document = build_document_from_spec({'blocks': [{'type': 'paragraph', 'text': '正文'}]})
        ensure_rtf_notice(document)
        ensure_rtf_notice(document)
        data = document.render().encode('ascii')
        verify_notice(data)
        parsed = read_wps.read_bytes(data, include_related=True)
        footer, = [story for story in parsed['related_stories'] if story['type'] == 'footer']
        self.assertEqual(parsed['text'], '正文')
        self.assertEqual(footer['paragraphs'].count(notice), 1)
        canonical = notice_paragraph_rtf().encode('ascii')
        self.assertEqual(data.count(canonical), 1)
        self.assertIn(b'\\f10\\fs21\\cf0\\v0 ', canonical)
        self.assertIn(b'\\pard\\plain\\qc\\fi0', canonical)

        wrong_font = data.replace(b'KaiTi_GB2312;', b'Other_Font;', 1)
        with self.assertRaisesRegex(ValueError, 'font table'):
            verify_notice(wrong_font)
        wrong_size = data.replace(b'\\f10\\fs21', b'\\f10\\fs22', 1)
        with self.assertRaises(ValueError):
            verify_notice(wrong_size)

    def test_default_api_keeps_current_text_and_separate_stored_view(self):
        result = read_wps.read_bytes(ooxml_with_textbox())
        self.assertEqual(result['reading_mode'], 'content')
        self.assertEqual(result['text'], 'MainNew\n')
        self.assertEqual(result['revision_content']['content']['text'], 'MainNewOld\n')
        self.assertEqual(result['content_view'], 'accepted_supported_revision_view')
        self.assertTrue(result['current_view_available'])
        self.assertEqual(result['status'], 'partial')

    def test_rtf_deleted_text_not_current_text(self):
        result = read_wps.read_bytes(b'{\\rtf1 Amount {\\deleted 100}{\\revised 200}}')
        self.assertEqual(result['text'], 'Amount 200')
        self.assertEqual(result['revision_content']['content']['text'], 'Amount 100200')
        self.assertEqual(result['status'], 'partial')

    def test_unresolved_rtf_revision_styles_preserve_labeled_stored_text(self):
        result = read_wps.read_bytes(br'{\rtf1{\stylesheet{\s0\deleted Deleted;}}\s0 text}')
        self.assertEqual(result['text'], 'text')
        self.assertFalse(result['current_view_available'])
        self.assertEqual(result['content_view'], 'stored_text_not_verified_current')
        self.assertEqual(result['status'], 'partial')

    def test_explicit_all_is_never_labeled_current(self):
        result = read_wps.read_bytes(ooxml_with_textbox(), revisions='all')
        self.assertEqual(result['text'], 'MainNewOld\n')
        self.assertFalse(result['current_view_available'])
        self.assertEqual(result['content_view'], 'all_stored_revisions_not_current')
        self.assertEqual(result['status'], 'partial')

    def test_binary_stored_text_is_retained_but_current_unknown(self):
        payload = synthetic_cfb({path[0]: value for path, value in document().items()})
        result = read_wps.read_bytes(payload)
        self.assertTrue(result['text'])
        self.assertFalse(result['current_view_available'])
        self.assertEqual(result['content_view'], 'stored_text_not_verified_current')
        self.assertEqual(result['status'], 'partial')

    def test_default_preserves_readable_body_and_footer(self):
        result = read_wps.read_bytes(header_package())
        self.assertEqual(result['text'], 'Intact body')
        self.assertEqual(result['related_stories'][1]['text'], 'Intact footer')
        self.assertEqual(result['reading_mode'], 'content')

    def test_explicit_standard_does_not_read_related(self):
        result = read_wps.read_bytes(header_package(), reading_mode='standard')
        self.assertNotIn('related_stories', result)
        self.assertNotIn('maximum_reading', result)

    def test_secondary_revision_failure_keeps_current_text(self):
        import wps_ooxml
        original = wps_ooxml.read_bytes
        def reader(data, **options):
            if options.get('revisions') == 'all':
                return {'status': 'resource_limit', 'text': None}
            return original(data, **options)
        with patch.object(wps_ooxml, 'read_bytes', side_effect=reader):
            result = read_wps.read_bytes(ooxml_with_textbox())
        self.assertEqual(result['text'], 'MainNew\n')
        self.assertEqual(result['revision_content']['status'], 'unavailable')
        self.assertEqual(result['status'], 'partial')

    def test_output_budget_raises_before_partial_json(self):
        result = read_wps.read_bytes(header_package())
        with patch.object(read_wps, 'MAX_JSON_OUTPUT_BYTES', 32), self.assertRaises(read_wps.ParseError):
            read_wps.encode_result(result)

    def test_cli_default_and_explicit_standard_and_projection_guard(self):
        script = str(Path(read_wps.__file__).resolve())
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'source.wps').write_bytes(header_package())
            base = [sys.executable, '-I', '-S', '-B', script, 'source.wps']
            result = subprocess.run(base, cwd=directory, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 3)
            self.assertEqual(json.loads(result.stdout)['reading_mode'], 'content')
            standard = subprocess.run([*base, '--reading-mode', 'standard'], cwd=directory, capture_output=True, text=True, check=False)
            self.assertNotIn('related_stories', json.loads(standard.stdout))
            summary = subprocess.run([*base, '--summary'], cwd=directory, capture_output=True, text=True, check=False)
            self.assertEqual(summary.returncode, 3)
            self.assertEqual(json.loads(summary.stdout)['schema_version'], 'wps_read_view_v1')
            rejected = subprocess.run([*base, '--reading-mode', 'content', '--summary'],
                                      cwd=directory, capture_output=True, text=True, check=False)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(rejected.stdout, '')
            self.assertIn('--summary requires --reading-mode standard', rejected.stderr)


if __name__ == '__main__':
    unittest.main()
