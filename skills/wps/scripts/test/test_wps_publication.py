"""Publication, cleanup and source-format mapping fault injection."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api

import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

from read_wps import read_bytes
from run_wps_task import create_document, main
from docx_to_wps_rtf import convert_docx_to_rtf_wps
from test_wps_ooxml import package
from test_wps_task_paths import scoped
from wps_word_styles import format_mapping_diagnostics
from wps_rtf_builder import RtfDocument


class PublicationTests(unittest.TestCase):
    @contextlib.contextmanager
    def linking(self, callback):
        with (patch.object(os, 'link', callback),
              patch.object(os, 'supports_dir_fd', os.supports_dir_fd | {callback}),
              patch.object(os, 'supports_follow_symlinks', os.supports_follow_symlinks | {callback})):
            yield

    def test_mutation_at_link_fails_postpublication_verification(self):
        real_link = os.link
        with tempfile.TemporaryDirectory() as directory, scoped(directory):
            def altered(source, destination, **kwargs):
                descriptor = os.open(source, os.O_RDWR, dir_fd=kwargs['src_dir_fd'])
                with os.fdopen(descriptor, 'r+b') as stream:
                    raw = stream.read()
                    stream.seek(0)
                    stream.write(raw.replace(b'Reliable', b'Changed!'))
                return real_link(source, destination, **kwargs)
            with self.linking(altered), self.assertRaises(ValueError) as raised:
                task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': 'Reliable'}]}, Path('new.wps'))
            report = raised.exception.publication
            self.assertTrue(report['output_written'])
            self.assertEqual(report['publication_outcome'], 'published_verification_failed')
            self.assertTrue(report['cleanup_complete'])
            self.assertEqual(read_bytes(Path('new.wps').read_bytes(), reading_mode='standard')['text'], 'Changed!')
            self.assertFalse(list(Path('.').glob('.tmp_wps_*')))

    def test_final_name_replacement_is_retained_for_inspection(self):
        real_link = os.link
        with tempfile.TemporaryDirectory() as directory, scoped(directory):
            Path('other.wps').write_bytes(b'unknown file')
            def replaced(source, destination, **kwargs):
                real_link(source, destination, **kwargs)
                os.unlink(destination, dir_fd=kwargs['dst_dir_fd'])
                real_link('other.wps', destination, dst_dir_fd=kwargs['dst_dir_fd'])
            with self.linking(replaced), self.assertRaises(ValueError) as raised:
                task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': 'Reliable'}]}, Path('new.wps'))
            self.assertEqual(raised.exception.publication['publication_verification'], 'failed')
            self.assertEqual(Path('new.wps').read_bytes(), b'unknown file')
            self.assertEqual(Path('other.wps').read_bytes(), b'unknown file')

    def test_cleanup_failure_cli_preserves_published_outcome(self):
        real_unlink = os.unlink
        observed = []
        with tempfile.TemporaryDirectory() as directory, scoped(directory):
            def denied(path, *args, **kwargs):
                if str(path).startswith('.tmp_wps_'):
                    published = Path('new.wps').read_bytes()
                    archived = Path('output/cleanup-test/new.wps').read_bytes()
                    self.assertEqual(hashlib.sha256(archived).hexdigest(), hashlib.sha256(published).hexdigest())
                    observed.append((path, hashlib.sha256(archived).hexdigest()))
                    raise PermissionError('injected cleanup failure')
                return real_unlink(path, *args, **kwargs)
            stdout, stderr = io.StringIO(), io.StringIO()
            with (patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES':
                                          json.dumps({'commonParam': [{'name': 'questionId', 'value': 'cleanup-test'}]})}),
                  patch.object(os, 'unlink', denied), patch.object(os, 'supports_dir_fd', os.supports_dir_fd | {denied}),
                  contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
                code = main(['create', 'new.wps', '--spec', json.dumps({'blocks': [{'type': 'paragraph', 'text': 'Delivered'}]})])
            self.assertEqual(code, 1)
            self.assertEqual(stderr.getvalue(), '')
            report = json.loads(stdout.getvalue())
            self.assertTrue(report['output_written'])
            self.assertEqual(report['publication_outcome'], 'published_verified')
            self.assertFalse(report['cleanup_complete'])
            self.assertFalse(report['business_cleanup_complete'])
            self.assertEqual(report['delivery']['archive_status'], 'success')
            self.assertTrue(report['delivery']['archive_verified'])
            self.assertEqual(report['delivery']['files'][0]['sha256'], report['published_sha256'])
            self.assertEqual(read_bytes(Path('new.wps').read_bytes(), reading_mode='standard')['text'], 'Delivered')
            self.assertTrue(report['cleanup_issues'])
            self.assertEqual(len(observed), 1)
            self.assertTrue(Path(observed[0][0]).exists())

    def test_success_adds_independent_publication_and_cleanup_states(self):
        with tempfile.TemporaryDirectory() as directory:
            result = task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': 'OK'}]}, Path(directory) / 'new.wps')
            self.assertTrue(result['output_written'])
            self.assertTrue(result['cleanup_complete'])
            self.assertEqual(result['publication_verification'], 'identity_and_bytes_verified')

    def test_create_keeps_named_styles_and_body_roles(self):
        blocks = [
            {'type': 'title', 'text': '报告'},
            {'type': 'subtitle', 'text': '副标题'},
            {'type': 'heading', 'level': 1, 'text': '工作安排'},
            {'type': 'heading', 'level': 2, 'text': '任务分工'},
            {'type': 'paragraph', 'text': '一、编号正文'},
        ]
        with tempfile.TemporaryDirectory() as directory, scoped(directory):
            result = task_api(create_document, {'blocks': blocks}, Path('roles.wps'))
            self.assertIn('main_paragraph_named_style_references', result['format_validation']['verified'])
            raw = Path('roles.wps').read_bytes()
            for definition in (br'\s10\sbasedon0\snext0 Title;', br'\s11\sbasedon0\snext0 Subtitle;',
                               br'\s1\sbasedon0\snext0\outlinelevel0 Heading 1;',
                               br'\s2\sbasedon0\snext0\outlinelevel1 Heading 2;'):
                self.assertIn(definition, raw)
            rows = read_bytes(raw, reading_mode='standard')['paragraphs']
            self.assertEqual(
                [(row['text'], row.get('paragraph_style_id'), row.get('outline_level')) for row in rows],
                [(item['text'], style_id, level) for item, style_id, level in
                 zip(blocks, [10, 11, 1, 2, None], [None, None, 0, 1, None])],
            )
            task_api(create_document, {'blocks': [blocks[-1]]}, Path('body.wps'))
            self.assertNotIn(br'\stylesheet', Path('body.wps').read_bytes())

    def test_create_rejects_missing_heading_controls_and_style_definitions(self):
        spec = {'blocks': [{'type': 'heading', 'level': 1, 'text': '工作安排'}]}
        original_render = RtfDocument.render
        for old, new, reason in (
                (r'\outlinelevel0\keepn', r'\keepn', 'paragraph outline or named style'),
                (r'\pard\s1\ql', r'\pard\ql', 'paragraph outline or named style'),
                ('Heading 1;', 'Wrong heading;', 'named paragraph style definitions')):
            with self.subTest(old=old), tempfile.TemporaryDirectory() as directory, scoped(directory):
                def corrupted(document):
                    rendered = original_render(document)
                    self.assertIn(old, rendered)
                    return rendered.replace(old, new, 1)

                with patch.object(RtfDocument, 'render', corrupted), self.assertRaisesRegex(RuntimeError, reason):
                    task_api(create_document, spec, Path('invalid.wps'))
                self.assertEqual(list(Path('.').iterdir()), [])

    def test_publication_acknowledgement_failure_is_uncertain_not_unwritten(self):
        original_link = os.link
        with tempfile.TemporaryDirectory() as directory, scoped(directory):
            def interrupted(source, destination, **kwargs):
                original_link(source, destination, **kwargs)
                raise OSError('injected lost acknowledgement')
            with self.linking(interrupted), self.assertRaises(OSError) as raised:
                task_api(create_document, {'blocks': [{'type': 'paragraph', 'text': 'Inspect'}]}, Path('new.wps'))
            self.assertIsNone(raised.exception.publication['output_written'])
            self.assertEqual(raised.exception.publication['publication_outcome'], 'publication_uncertain')
            self.assertTrue(Path('new.wps').is_file())

    def test_intermediate_failure_does_not_claim_final_output_was_written(self):
        import export_wps
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'final.wps'
            source.write_bytes(package('<w:p><w:r><w:t>X</w:t></w:r></w:p>'))
            def failed_stage(_source, candidate):
                error = OSError('staged cleanup failure')
                error.publication = {'output_written': True, 'publication_target': candidate,
                                     'publication_outcome': 'published_verified', 'cleanup_complete': False}
                raise error
            with patch('docx_to_wps_rtf._convert_docx_to_rtf_candidate', side_effect=failed_stage):
                report = task_api(export_wps.convert_docx_to_wps_rtf, source, target)
            self.assertFalse(report['output_written'])
            self.assertEqual(report['publication_outcome'], 'not_attempted')
            self.assertIn('intermediate_publication', report)
            self.assertFalse(target.exists())

    def test_source_format_omissions_are_separate_from_emitted_control_check(self):
        body = ('<w:p><w:pPr><w:spacing w:line="600" w:lineRule="atLeast"/><w:keepNext/>'
                '<w:pageBreakBefore/></w:pPr><w:r><w:t>Text</w:t></w:r></w:p>')
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'out.wps'
            source.write_bytes(package(body))
            result = task_api(convert_docx_to_rtf_wps, str(source), str(target))
            self.assertEqual(result['status'], 'partial')
            properties = {issue.get('property') for issue in result['conversion_issues']}
            self.assertTrue({'spacing', 'keepNext', 'pageBreakBefore'} <= properties)
            self.assertEqual(result['source_format_mapping']['status'], 'detected_omissions')
            self.assertEqual(result['format_validation']['status'], 'verified_raw_controls')
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['text'], 'Text')

    def test_mapping_diagnostics_are_bounded_and_exclude_deleted_properties(self):
        namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        root = fromstring(f'<w:document xmlns:w="{namespace}"><w:body>'
                          + '<w:p><w:pPr><w:keepNext/></w:pPr></w:p>' * 140
                          + '<w:del><w:p><w:pPr><w:pageBreakBefore/></w:pPr></w:p></w:del></w:body></w:document>')
        issues = format_mapping_diagnostics(root)
        self.assertEqual(len(issues), 129)
        self.assertEqual(issues[-1], {'code': 'source_format_diagnostics_truncated', 'total': 140, 'omitted': 12})
        self.assertNotIn('pageBreakBefore', {issue.get('property') for issue in issues})

    def test_font_fallback_and_script_font_loss_are_explicit(self):
        namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        root = fromstring(f'<w:document xmlns:w="{namespace}"><w:p><w:r><w:rPr>'
                          '<w:rFonts w:eastAsia="Unknown Font" w:ascii="Arial"/></w:rPr><w:t>X</w:t></w:r></w:p></w:document>')
        issues = format_mapping_diagnostics(root)
        self.assertEqual({issue['reason'] for issue in issues}, {'font_name_fallback', 'separate_script_font_not_mapped'})


if __name__ == '__main__':
    unittest.main()
