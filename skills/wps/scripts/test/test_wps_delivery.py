"""Synthetic task-directory archival and explicit owned-config lifecycle tests."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from run_wps_task import create_document, main as create_cli
from run_wps_job import run_job
from export_wps import main as export_cli
from wps_delivery import finish_delivery, format_write_receipt
from wps_task_paths import TaskTemporaryDirectory, cli_boundary, deferred_cleanup_scope
from test_wps_ooxml import package
from test_wps_export import create_mock_cfb_with_word_document
from _wps_artifact_runtime.controlled_cleanup import finalize_cleanup, finalize_failed_cleanup
from _wps_artifact_runtime import archive_delivery

SCRIPTS = Path(__file__).resolve().parents[1]
SPEC = {'blocks': [{'type': 'paragraph', 'text': 'Reliable text'}]}
CONFIG = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wps-test'}]})
NOTICE = '本内容由AI生成，仅供参考。'


def binary_footer_fixture(body, footer, *, footer_kind=3):
    """One synthetic MS-DOC section with an explicit footer CP slot."""
    from test_wps import document, synthetic_cfb

    stories = [''] * 12
    stories[6 + footer_kind] = footer + '\r\r'
    streams = document(parts=[((body + '\r').encode('utf-16le'), False)],
                       other_stories={84: (''.join(stories) + '\r').encode('utf-16le')})
    word = bytearray(streams[('WordDocument',)])
    table = bytearray(streams[('0Table',)])
    starts = [0]
    for story in stories:
        starts.append(starts[-1] + len(story))
    for pair, values in (
            (6, struct.pack('<IIHIHI', 0, len(body) + 1, 13, 2000, 0, 0xffffffff)),
            (11, struct.pack('<14I', *starts, 0xffffffff))):
        struct.pack_into('<II', word, 154 + pair * 8, len(table), len(values))
        table.extend(values)
    return synthetic_cfb({'WordDocument': bytes(word), '0Table': bytes(table)})


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='wps-delivery-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': CONFIG})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    @contextlib.contextmanager
    def working(self):
        previous = Path.cwd()
        os.chdir(self.root)
        try:
            yield
        finally:
            os.chdir(previous)

    def cli(self, script, *arguments, stdin=None, scripts=SCRIPTS):
        return subprocess.run([sys.executable, '-I', '-S', '-B', str(scripts / script), *map(str, arguments)], cwd=self.root,
                              input=stdin, text=True, encoding='utf-8', capture_output=True, timeout=20)

    def job(self, spec=SPEC, output='job.wps'):
        return run_job({'script': 'run_wps_task.py', 'arguments': ['create', output, '--spec', '@spec'],
                        'output': output, 'configs': {'spec': spec}})

    def archived(self, result, name):
        if 'delivery' in result:
            self.assertEqual(result['delivery']['archive_status'], 'success', result)
            self.assertTrue(result['delivery']['files'][0]['archive_verified'])
            notice = result['delivery']['archive_user_notice']
        else:
            self.assertEqual(result['archive_status'], 'success', result)
            notice = result['archive_user_notice']
        self.assertEqual((self.root / name).read_bytes(), (self.root / 'output/wps-test' / Path(name).name).read_bytes())
        self.assertIn('云空间', notice)

    def test_ai_notice_create_edit_and_rtf_export_are_verified_before_archiving(self):
        from read_wps import read_bytes

        source = package('<w:p><w:r><w:t>Original report</w:t></w:r></w:p>')
        (self.root / 'input.docx').write_bytes(source)
        calls = [
            ('run_wps_task.py', ['create', 'created.wps', '--ai-notice'], 'created.wps', json.dumps(SPEC)),
            ('run_wps_edit.py', ['text', 'created.wps', 'updated.wps', '--find', 'Reliable', '--replace',
                                 'Updated', '--ai-notice'], 'updated.wps', None),
            ('export_wps.py', ['convert', 'input.docx', '-o', 'export.rtf', '--backend', 'rtf', '--ai-notice'],
             'export.rtf', None),
        ]
        for script, arguments, output, stdin in calls:
            with self.subTest(output=output):
                process = self.cli(script, *arguments, stdin=stdin)
                self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
                result = json.loads(process.stdout)
                self.assertTrue(result['ai_notice_verified'])
                self.archived(result, output)
                from wps_ai_notice import verify_notice
                data = (self.root / output).read_bytes()
                verify_notice(data)
                payload = read_bytes(data, reading_mode='standard', include_related=True)
                paragraphs = [item['text'] if isinstance(item, dict) else item for item in payload['paragraphs']]
                self.assertNotIn(NOTICE, paragraphs)
                footer, = [story for story in payload['related_stories'] if story['type'] == 'footer']
                self.assertEqual(footer['paragraphs'].count(NOTICE), 1)
        self.assertEqual((self.root / 'input.docx').read_bytes(), source)

    def test_binary_notice_checks_a_private_input_and_candidate(self):
        from read_wps import read_bytes
        original = package('<w:p><w:r><w:t>正文</w:t></w:r></w:p>')
        (self.root / 'input.docx').write_bytes(original)

        def fake_converter(command, **_options):
            private_source = Path(command[-1])
            private = read_bytes(private_source.read_bytes(), reading_mode='standard', include_related=True)
            self.assertEqual([item['text'] if isinstance(item, dict) else item for item in private['paragraphs']],
                             ['正文'])
            self.assertEqual([item['text'] for item in private['related_stories'] if item['type'] == 'footer'], [NOTICE])
            with ZipFile(private_source) as archive:
                self.assertIn(b'w:ftr', archive.read('word/footer1.xml'))
            private_source.with_suffix('.doc').write_bytes(binary_footer_fixture('正文', NOTICE))
            return MagicMock(returncode=0, stdout='converted', stderr='')

        stdout = io.StringIO()
        with (self.working(), patch('export_wps.find_soffice', return_value='/usr/bin/soffice'),
              patch('export_wps.subprocess.run', side_effect=fake_converter),
              patch.object(sys, 'argv', ['export_wps.py', 'convert', 'input.docx', '--backend', 'libreoffice',
                                         '--output', 'marked.doc', '--ai-notice']),
              contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as exit_status):
            export_cli()
        self.assertEqual(exit_status.exception.code, 3, stdout.getvalue())
        result = json.loads(stdout.getvalue())
        self.assertTrue(result['ai_notice_verified'])
        self.assertEqual(result['ai_notice_scope'], 'stored_footer_slots')
        self.assertEqual(result['ai_notice_layout_verification'], 'not_run')
        self.archived(result, 'marked.doc')
        self.assertEqual((self.root / 'input.docx').read_bytes(), original)

    def test_binary_notice_in_header_slot_does_not_satisfy_footer_verification(self):
        from export_wps import _read_marked_binary

        fixture = binary_footer_fixture('正文', NOTICE, footer_kind=1)
        with self.assertRaisesRegex(ValueError, 'default footer notice is missing'):
            _read_marked_binary(fixture, (('default',),))

    def test_private_docx_covers_active_variants_and_preserves_existing_page_field(self):
        from xml.etree import ElementTree as ET
        from wps_docx_footer import mark_private_docx, verify_private_docx
        from wps_ooxml import CONTENT_TYPES, R, RELATIONSHIPS, W

        default = '<w:footerReference w:type="default" r:id="footer"/>'
        main = (f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>'
                f'<w:p><w:pPr><w:sectPr>{default}<w:titlePg/></w:sectPr></w:pPr><w:r><w:t>第一节</w:t></w:r></w:p>'
                f'<w:p><w:r><w:t>{NOTICE}</w:t></w:r></w:p><w:sectPr/></w:body></w:document>')
        footer = f'<w:ftr xmlns:w="{W}"><w:p><w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>'
        relationships = (f'<Relationships xmlns="{RELATIONSHIPS}"><Relationship Id="footer" Type="{R}/footer" Target="footer1.xml"/>'
                         f'<Relationship Id="settings" Type="{R}/settings" Target="settings.xml"/></Relationships>')
        types = (f'<Types xmlns="{CONTENT_TYPES}"><Override PartName="/word/document.xml" '
                 'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                 '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
                 '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/></Types>')
        base = io.BytesIO()
        with ZipFile(io.BytesIO(package(document=main))) as source, ZipFile(base, 'w') as target:
            for name in source.namelist():
                target.writestr(name, types if name == '[Content_Types].xml' else source.read(name))
            target.writestr('word/_rels/document.xml.rels', relationships)
            target.writestr('word/footer1.xml', footer)
            target.writestr('word/settings.xml', f'<w:settings xmlns:w="{W}"><w:evenAndOddHeaders/></w:settings>')
        result = mark_private_docx(base.getvalue())
        self.assertEqual(verify_private_docx(result), (('default', 'first', 'even'), ('default', 'even')))
        self.assertEqual(mark_private_docx(result), result)
        with ZipFile(io.BytesIO(result)) as archive:
            self.assertEqual(len([name for name in archive.namelist() if name.startswith('word/footer')]), 3)
            self.assertIn(b'w:instr="PAGE"', archive.read('word/footer1.xml'))
            ns = {'w': W}
            after = ET.fromstring(archive.read('word/document.xml'))
            self.assertEqual([node.text for node in after.findall('w:body/w:p/w:r/w:t', ns)], ['第一节', NOTICE])
            for name in ('word/footer1.xml', 'word/footer2.xml', 'word/footer3.xml'):
                part = ET.fromstring(archive.read(name))
                last = part[-1]
                self.assertEqual(last.find('w:pPr/w:jc', ns).get(f'{{{W}}}val'), 'center')
                self.assertEqual(last.find('w:r/w:rPr/w:sz', ns).get(f'{{{W}}}val'), '21')
                self.assertEqual(last.find('w:r/w:rPr/w:rFonts', ns).get(f'{{{W}}}eastAsia'), '楷体_GB2312')


    def test_compact_receipt_reports_published_digest_and_verified_archive(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            finish_delivery(result, 'main.wps')
            receipt = format_write_receipt(result, output='main.wps')
        self.assertEqual(receipt['archive_status'], 'success')
        self.assertTrue(receipt['archive_attempted'])
        self.assertEqual(receipt['final_deliverables'], ['main.wps'])
        self.assertEqual(receipt['archive_message'], '归档完成')
        self.assertEqual(receipt['sha256'], result['published_sha256'])
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertEqual(receipt['output'], 'main.wps')
        self.assertNotIn('delivery', receipt)

    def test_compact_receipt_downgrades_malformed_archive_success(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            finish_delivery(result, 'main.wps')
            result['delivery']['requested_count'] = 2
            receipt = format_write_receipt(result, output='main.wps')
            result['delivery']['requested_count'] = 1
            result['delivery']['files'][0]['output'] = 'different.wps'
            wrong_name_receipt = format_write_receipt(result, output='main.wps')
        self.assertEqual(receipt['archive_status'], 'unknown')
        self.assertEqual(
            receipt['archive_user_notice'],
            archive_delivery.archive_user_notice({'archive_status': 'unknown'}),
        )
        self.assertFalse(receipt['archive_verified'])
        self.assertEqual(receipt['archive_failures'], [
            {'output': 'main.wps', 'reason_code': 'archive_receipt_unverified'}
        ])
        self.assertEqual(result['delivery']['archive_status'], 'success')
        self.assertEqual(wrong_name_receipt['archive_status'], 'unknown')
        self.assertFalse(wrong_name_receipt['archive_verified'])
        self.assertEqual(wrong_name_receipt['archive_user_notice'], receipt['archive_user_notice'])
        self.assertEqual(wrong_name_receipt['archive_failures'], [
            {'output': 'main.wps', 'reason_code': 'archive_output_mismatch'}
        ])

    def test_compact_receipt_without_question_id_reports_safe_archive_failure(self):
        with self.working():
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            result = create_document(SPEC, Path('main.wps'))
            finish_delivery(result, 'main.wps')
            receipt = format_write_receipt(result, output='main.wps')
        self.assertEqual(receipt['archive_status'], 'failed')
        self.assertEqual(receipt['reason_code'], 'current_question_id_unavailable')
        self.assertEqual(receipt['fallback_reason'], 'missing_router_config')
        self.assertEqual(receipt['archive_failures'], [
            {'output': 'main.wps', 'reason_code': 'current_question_id_unavailable'}
        ])
        self.assertFalse(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertNotIn('archive_output', json.dumps(receipt))
        self.assertNotIn('output/', json.dumps(receipt))
        self.assertFalse((self.root / 'output').exists())

    def test_compact_receipt_keeps_archive_cleanup_residuals_visible_without_paths(self):
        failure = {
            'archive_contract': archive_delivery.ARCHIVE_CONTRACT,
            'archive_status': 'failed',
            'requested_count': 1,
            'completed_count': 0,
            'failed_count': 1,
            'reason_code': 'archive_copy_or_verification_failed',
            'files': [{'output': 'main.wps', 'archive_output': 'output/wps-test/main.wps',
                       'archive_status': 'failed', 'archive_verified': False,
                       'reason_code': 'archive_copy_or_verification_failed'}],
            'temporary_residuals': ['output/wps-test/.archive-tmp-secret'],
            'warnings': [],
        }
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            with patch('wps_delivery.archive_delivery', return_value=failure):
                finish_delivery(result, 'main.wps')
            receipt = format_write_receipt(result, output='main.wps')
        self.assertFalse(receipt['cleanup_complete'])
        self.assertEqual(receipt['archive_temp_residual_count'], 1)
        self.assertEqual(receipt['archive_failures'], [
            {'output': 'main.wps', 'reason_code': 'archive_copy_or_verification_failed'}
        ])
        self.assertIn('.archive-tmp-secret', result['delivery']['temporary_residuals'][0])
        self.assertNotIn('.archive-tmp-secret', json.dumps(receipt))


    def test_unready_final_delivery_is_failed_not_unnecessary(self):
        base = {'status': 'success', 'output_written': True,
                'publication_verification': 'identity_and_bytes_verified', 'cleanup_complete': True}
        for field, value, reason in (
                ('publication_verification', 'unknown', 'publication_not_verified'),
                ('output_written', False, 'final_output_not_published'),
                ('status', 'failed', 'business_result_not_accepted')):
            with self.subTest(field=field), patch('wps_delivery.archive_delivery') as archive:
                result = base | {field: value}
                finish_delivery(result, 'requested.wps')
                delivery = result['delivery']
                self.assertEqual(delivery['archive_status'], 'failed')
                self.assertEqual(delivery['requested_count'], 1)
                self.assertEqual(delivery['failed_count'], 1)
                self.assertIn(reason, delivery['blocking_reasons'])
                self.assertEqual(delivery['files'][0]['output'], 'requested.wps')
                self.assertNotIn('没有需要', delivery['archive_user_notice'])
                archive.assert_not_called()

    def test_cleanup_incomplete_does_not_block_verified_archive(self):
        with self.working():
            result = create_document(SPEC, Path('recover.wps'))
            original = Path('recover.wps').read_bytes()
            result['cleanup_complete'] = False
            finish_delivery(result, 'recover.wps')
            self.assertEqual(result['delivery']['archive_status'], 'success')
            self.assertTrue(result['delivery']['archive_verified'])
            self.assertTrue((Path('output/wps-test/recover.wps')).is_file())
            self.assertEqual(Path('recover.wps').read_bytes(), original)
            finish_delivery(result, 'recover.wps')
            self.assertEqual(result['delivery']['files'][0]['archive_status'], 'already_archived')
            self.assertEqual(Path('recover.wps').read_bytes(), original)

    def test_three_clis_auto_archive_and_preserve_inputs(self):
        (self.root / 'spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        created = self.cli('run_wps_task.py', 'create', 'created.wps', '--spec', 'spec.json')
        self.assertEqual(created.returncode, 0, created.stderr)
        self.archived(json.loads(created.stdout), 'created.wps')
        original = (self.root / 'created.wps').read_bytes()
        edited = self.cli('run_wps_edit.py', 'text', 'created.wps', 'edited.wps', '--find', 'Reliable', '--replace', 'Edited')
        self.assertEqual(edited.returncode, 0, edited.stderr)
        self.archived(json.loads(edited.stdout), 'edited.wps')
        docx = package('<w:p><w:r><w:t>Exported text</w:t></w:r></w:p>')
        (self.root / 'input.docx').write_bytes(docx)
        exported = self.cli('export_wps.py', 'convert', 'input.docx', '--backend', 'rtf', '--output', 'exported.wps', '--verify-read', '--verbose')
        self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
        exported_result = json.loads(exported.stdout)
        self.archived(exported_result, 'exported.wps')
        self.assertEqual(exported_result['readback']['status'], 'readback-ok')
        self.assertFalse(list(self.root.glob('.tmp_wps_readback_*')))
        self.assertEqual((self.root / 'input.docx').read_bytes(), docx)
        self.assertEqual((self.root / 'created.wps').read_bytes(), original)
        self.assertEqual(json.loads((self.root / 'spec.json').read_text(encoding='utf-8')), SPEC)

    def test_libreoffice_workspace_and_candidate_cleanup_follow_archive(self):
        (self.root / 'input.docx').write_bytes(package(
            '<w:p><w:r><w:t>Hello 中文</w:t></w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p>'))
        workspaces = []
        real_archive = archive_delivery.archive_delivery

        def fake_converter(command, **kwargs):
            private = Path(command[command.index('--outdir') + 1])
            workspaces.append(private)
            (private / 'input.doc').write_bytes(create_mock_cfb_with_word_document())
            return MagicMock(returncode=0, stdout='converted', stderr='')

        def archive_after_publish(outputs, protected_inputs=(), *, expected_sha256=None):
            workspace = workspaces[0]
            self.assertTrue(workspace.is_dir())
            output = Path(outputs[0])
            self.assertEqual(output.stat().st_nlink, 2)
            candidates = list(self.root.glob('.tmp_wps_publish_*.rtf'))
            self.assertEqual(len(candidates), 1)
            self.assertTrue(candidates[0].samefile(output))
            return real_archive(outputs, protected_inputs, expected_sha256=expected_sha256)

        stdout = io.StringIO()
        with (self.working(), patch('export_wps.find_soffice', return_value='/usr/bin/soffice'),
              patch('export_wps.subprocess.run', side_effect=fake_converter),
              patch('wps_delivery.archive_delivery', side_effect=archive_after_publish),
              patch.object(sys, 'argv', ['export_wps.py', 'convert', 'input.docx', '--backend', 'libreoffice',
                                         '--output', 'lo.wps', '--verbose']),
              contextlib.redirect_stdout(stdout)):
            with self.assertRaises(SystemExit) as exit_status:
                export_cli()
            code = exit_status.exception.code
        result = json.loads(stdout.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(result['delivery']['archive_status'], 'success')
        self.assertTrue(result['cleanup_complete'], result)
        self.assertEqual(len(workspaces), 1)
        self.assertFalse(workspaces[0].exists())
        self.assertFalse(list(self.root.glob('.tmp_wps_publish_*.rtf')))
        self.assertEqual((self.root / 'lo.wps').stat().st_nlink, 1)
        self.assertEqual((self.root / 'lo.wps').read_bytes(), (self.root / 'output/wps-test/lo.wps').read_bytes())

    def test_libreoffice_workspace_cleanup_failure_keeps_verified_archive(self):
        (self.root / 'input.docx').write_bytes(package(
            '<w:p><w:r><w:t>Hello 中文</w:t></w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p>'))
        workspaces = []
        real_archive = archive_delivery.archive_delivery
        real_unlink = os.unlink

        def fake_converter(command, **kwargs):
            private = Path(command[command.index('--outdir') + 1])
            workspaces.append(private)
            (private / 'input.doc').write_bytes(create_mock_cfb_with_word_document())
            return MagicMock(returncode=0, stdout='converted', stderr='')

        def deny_workspace_cleanup(path, *args, **kwargs):
            if str(path) in ('input.doc', 'input.docx'):
                archived = Path('output/wps-test/lo.wps')
                self.assertTrue(archived.is_file())
                self.assertEqual(hashlib.sha256(archived.read_bytes()).hexdigest(),
                                 hashlib.sha256(Path('lo.wps').read_bytes()).hexdigest())
                raise PermissionError('injected workspace cleanup failure')
            return real_unlink(path, *args, **kwargs)

        stdout = io.StringIO()
        with (self.working(), patch('export_wps.find_soffice', return_value='/usr/bin/soffice'),
              patch('export_wps.subprocess.run', side_effect=fake_converter),
              patch.object(os, 'unlink', deny_workspace_cleanup),
              patch.object(os, 'supports_dir_fd', os.supports_dir_fd | {deny_workspace_cleanup}),
              patch('wps_delivery.archive_delivery', wraps=real_archive),
              patch.object(sys, 'argv', ['export_wps.py', 'convert', 'input.docx', '--backend', 'libreoffice',
                                         '--output', 'lo.wps', '--verbose']),
              contextlib.redirect_stdout(stdout)):
            try:
                export_cli()
            except SystemExit as exit_status:
                code = exit_status.code
            else:
                code = 1
        result = json.loads(stdout.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(result['delivery']['archive_status'], 'success')
        self.assertTrue(result['delivery']['archive_verified'])
        self.assertTrue(result['business_cleanup_complete'] is False)
        self.assertFalse(result['cleanup_complete'])
        self.assertTrue(result['cleanup_issues'])
        self.assertTrue(workspaces[0].is_dir())
        self.assertFalse(list(self.root.glob('.tmp_wps_publish_*.rtf')))
        self.assertEqual((self.root / 'lo.wps').stat().st_nlink, 1)

    @cli_boundary
    def cleanup_workspace_with_different_device(self, file_path):
        relative = Path(file_path)
        real_stat = os.stat

        def stat_on_other_device(path, *, dir_fd=None, follow_symlinks=True):
            info = real_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
            if dir_fd is None or path != relative.parts[0]:
                return info
            fields = list(info)
            fields[stat.ST_DEV] = os.fstat(dir_fd).st_dev + 1
            return os.stat_result(fields)

        with deferred_cleanup_scope() as cleanup:
            workspace = TaskTemporaryDirectory(prefix='.tmp_wps_export_', directory='.')
            candidate = workspace.path / relative
            candidate.parent.mkdir(exist_ok=True)
            candidate.write_bytes(b'workspace content')
            with patch.object(os, 'stat', side_effect=stat_on_other_device):
                cleanup.close()
        return workspace.path, cleanup.report()

    def test_workspace_cleanup_allows_overlayfs_regular_file_on_different_device(self):
        with self.working():
            workspace, report = self.cleanup_workspace_with_different_device('candidate.doc')
        self.assertIs(report['cleanup_complete'], True)
        self.assertEqual(report['cleanup_issues'], [])
        self.assertFalse(workspace.exists())

    def test_workspace_cleanup_retains_subdirectory_on_different_device(self):
        with self.working():
            workspace, report = self.cleanup_workspace_with_different_device('mounted/candidate.doc')
        self.assertIs(report['cleanup_complete'], False)
        self.assertEqual(report['cleanup_issues'], [{
            'reason': 'Unexpected mounted filesystem; temporary workspace retained',
            'temporary': str(workspace),
        }])
        self.assertEqual((workspace / 'mounted' / 'candidate.doc').read_bytes(), b'workspace content')

    def test_runner_accepts_dot_prefixed_inputs_with_owned_config(self):
        source = br'{\rtf1 Reliable text\par}'
        (self.root / 'inputs').mkdir()
        (self.root / 'inputs/source.rtf').write_bytes(source)
        operations = [{'operation': 'replace_text', 'find': 'Reliable', 'replace': 'Edited'}]
        with self.working():
            code, result = run_job({'script': 'run_wps_edit.py',
                'arguments': ['batch', './inputs/source.rtf', 'edited.wps', '--spec', '@ops'],
                'output': 'edited.wps', 'inputs': ['./inputs/source.rtf'], 'configs': {'ops': operations}})
        self.assertEqual(code, 0, result)
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.assertEqual((self.root / 'inputs/source.rtf').read_bytes(), source)
        read = self.cli('read_wps.py', 'edited.wps')
        self.assertEqual(read.returncode, 0, read.stdout + read.stderr)
        self.assertIn('Edited text', read.stdout)
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_runner_rejects_unsafe_inputs_before_normalization(self):
        (self.root / 'source.rtf').write_bytes(br'{\rtf1 Source\par}')
        (self.root / 'linked.rtf').symlink_to('source.rtf')
        (self.root / 'linked-dir').symlink_to('.')
        with self.working():
            for name in ('../source.rtf', './a/../source.rtf', str(self.root / 'source.rtf'),
                         r'..\source.rtf', 'a//source.rtf', 'linked.rtf', 'linked-dir/./source.rtf'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    run_job({'script': 'run_wps_edit.py',
                             'arguments': ['batch', name, 'out.wps', '--spec', '@ops'],
                             'output': 'out.wps', 'configs': {'ops': []}})
        self.assertFalse((self.root / 'out.wps').exists())
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_runner_checks_auto_inputs_in_both_config_modes(self):
        source = br'{\rtf1 Reliable text\par}'
        (self.root / 'inputs').mkdir()
        (self.root / 'inputs/source.rtf').write_bytes(source)
        operations = [{'operation': 'replace_text', 'find': 'Reliable', 'replace': 'Edited'}]
        (self.root / 'ops.json').write_text(json.dumps(operations), encoding='utf-8')
        with self.working():
            for with_config in (False, True):
                configs = {'ops': operations} if with_config else {}
                spec_arg = '@ops' if with_config else 'ops.json'
                invalid = {'script': 'run_wps_edit.py',
                           'arguments': ['batch', './inputs//source.rtf', 'bad.wps', '--spec', spec_arg],
                           'output': 'bad.wps', 'configs': configs}
                with self.subTest(config=with_config), self.assertRaises(ValueError):
                    run_job(invalid)
                output = f'good-{with_config}.wps'
                valid = {'script': 'run_wps_edit.py',
                         'arguments': ['batch', './inputs/./source.rtf', output, '--spec', spec_arg],
                         'output': output, 'configs': configs}
                code, result = run_job(valid)
                self.assertEqual(code, 0, result)
                read = self.cli('read_wps.py', output)
                self.assertEqual(read.returncode, 0, read.stdout + read.stderr)
                self.assertIn('Edited text', read.stdout)
        self.assertEqual((self.root / 'inputs/source.rtf').read_bytes(), source)
        self.assertFalse((self.root / 'bad.wps').exists())
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_explicit_inputs_reject_empty_components_in_both_config_modes(self):
        (self.root / 'inputs').mkdir()
        (self.root / 'inputs/source.rtf').write_bytes(br'{\rtf1 Source\par}')
        (self.root / 'spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        with self.working():
            for with_config in (False, True):
                for name in ('inputs//source.rtf', 'inputs/source.rtf/'):
                    spec_arg = '@spec' if with_config else 'spec.json'
                    configs = {'spec': SPEC} if with_config else {}
                    with self.subTest(config=with_config, name=name), self.assertRaises(ValueError):
                        run_job({'script': 'run_wps_task.py',
                                 'arguments': ['create', 'out.wps', '--spec', spec_arg],
                                 'output': 'out.wps', 'inputs': [name], 'configs': configs})
        self.assertFalse((self.root / 'out.wps').exists())
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_runner_does_not_overwrite_dot_prefixed_input(self):
        source = br'{\rtf1 Reliable text\par}'
        (self.root / 'source.rtf').write_bytes(source)
        with self.working():
            for configs in ({}, {'ops': []}):
                spec_arg = '@ops' if configs else '[]'
                with self.subTest(configs=bool(configs)), self.assertRaises(ValueError):
                    run_job({'script': 'run_wps_edit.py',
                             'arguments': ['batch', './source.rtf', 'source.rtf', '--spec', spec_arg],
                             'output': 'source.rtf', 'configs': configs})
        self.assertEqual((self.root / 'source.rtf').read_bytes(), source)

    def test_missing_or_invalid_config_skips_but_keeps_main_and_cleans_owned_json(self):
        for value in (None, 'invalid JSON'):
            with self.subTest(value=value), self.working():
                if value is None:
                    os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
                else:
                    os.environ['ROUTER_CONFIG_VARIABLES'] = value
                name = 'missing.wps' if value is None else 'invalid.wps'
                code, result = self.job(output=name)
                self.assertEqual(code, 0, result)
                self.assertEqual(result['delivery']['archive_status'], 'failed')
                self.assertTrue(result['job_cleanup']['cleanup_complete'])
                self.assertTrue(Path(name).is_file())
                self.assertFalse(list(Path('.').glob('wps-job-*')))

    def test_archive_conflict_preserves_both_files_and_closes_job(self):
        existing = self.root / 'output/wps-test/job.wps'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'history')
        with self.working():
            code, result = self.job()
        self.assertEqual(code, 0)
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertEqual(result['delivery']['files'][0]['error_code'], 'archive_conflict')
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.assertEqual(existing.read_bytes(), b'history')
        self.assertNotEqual((self.root / 'job.wps').read_bytes(), b'history')

    def test_copy_verification_failure_preserves_main_and_does_not_announce_success(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            original = Path('main.wps').read_bytes()
            copy = archive_delivery._copy_main_to_archive
            def corrupted(source, target, **kwargs):
                copy(source, target, **kwargs)
                target.write_bytes(b'corrupted copy')
            with patch.object(archive_delivery, '_copy_main_to_archive', side_effect=corrupted):
                finish_delivery(result, 'main.wps')
            self.assertEqual(result['delivery']['archive_status'], 'failed')
            self.assertNotEqual(result['delivery']['archive_message'], '归档完成')
            self.assertEqual(Path('main.wps').read_bytes(), original)

    def test_bare_api_and_stdout_read_do_not_archive(self):
        from run_wps_edit import execute_edit_task
        from export_wps import convert_docx_to_wps_rtf
        with self.working():
            result = create_document(SPEC, Path('api.wps'))
            self.assertNotIn('delivery', result)
            edited = execute_edit_task(Path('api.wps'), Path('api-edit.wps'), [{'operation': 'replace_text', 'find': 'Reliable', 'replace': 'Edited'}])
            self.assertNotIn('delivery', edited)
            Path('input.docx').write_bytes(package('<w:p><w:r><w:t>API</w:t></w:r></w:p>'))
            exported = convert_docx_to_wps_rtf('input.docx', 'api-export.wps')
            self.assertNotIn('delivery', exported)
        read = self.cli('read_wps.py', 'api.wps')
        self.assertEqual(read.returncode, 0)
        self.assertFalse((self.root / 'output').exists())
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_partial_export_archives_without_erasing_diagnostics(self):
        body = '<w:p><w:pPr><w:keepNext/></w:pPr><w:r><w:t>Partial text</w:t></w:r></w:p>'
        (self.root / 'input.docx').write_bytes(package(body))
        process = self.cli('export_wps.py', 'convert', 'input.docx', '--backend', 'rtf', '--output', 'partial.wps', '--verbose')
        self.assertEqual(process.returncode, 3)
        result = json.loads(process.stdout)
        self.archived(result, 'partial.wps')
        self.assertTrue(result['partial'])
        self.assertTrue(result['conversion_issues'])

    def test_partial_edit_job_keeps_exit3_and_cleans_owned_config(self):
        source = br'{\rtf1{\header omitted}Reliable text\par}'
        (self.root / 'source.rtf').write_bytes(source)
        with self.working():
            code, result = run_job({'script': 'run_wps_edit.py', 'arguments': ['batch', 'source.rtf', 'partial.wps', '--spec', '@ops', '--allow-lossy-reflow'],
                                    'output': 'partial.wps', 'configs': {'ops': [{'operation': 'replace_text', 'find': 'Reliable', 'replace': 'Changed'}]}})
        self.assertEqual(code, 3)
        self.assertTrue(result['partial'])
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.archived(result, 'partial.wps')
        self.assertEqual((self.root / 'source.rtf').read_bytes(), source)
        self.assertFalse(list(self.root.glob('wps-job-*')))

    def test_source_change_after_publication_blocks_archive(self):
        with self.working():
            result = create_document(SPEC, Path('main.wps'))
            Path('main.wps').write_bytes(b'changed')
            finish_delivery(result, 'main.wps')
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertFalse((self.root / 'output').exists())
        self.assertEqual((self.root / 'main.wps').read_bytes(), b'changed')
        self.assertEqual(result['delivery']['files'][0]['output'], 'main.wps')
        self.assertEqual(result['delivery']['failed_count'], 1)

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


if __name__ == '__main__':
    unittest.main()
