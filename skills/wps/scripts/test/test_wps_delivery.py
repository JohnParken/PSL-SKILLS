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
from _wps_artifact_runtime.controlled_cleanup import finalize_cleanup, finalize_failed_cleanup
from _wps_artifact_runtime import archive_delivery
from wps_delivery_cases import DeliveryCasesMixin, NOTICE, SPEC

SCRIPTS = Path(__file__).resolve().parents[1]
CONFIG = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'wps-test'}]})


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


class DeliveryTests(DeliveryCasesMixin, unittest.TestCase):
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

    def test_formal_commands_default_to_verified_footer(self):
        """Missing the optional compatibility switch cannot bypass notice verification."""
        from wps_ai_notice import verify_notice
        (self.root / 'input.docx').write_bytes(package('<w:p><w:r><w:t>Report</w:t></w:r></w:p>'))
        commands = [
            ('run_wps_task.py', ['create', 'first.wps'], 'first.wps', json.dumps(SPEC)),
            ('run_wps_edit.py', ['text', 'first.wps', 'second.wps', '--find', 'Reliable', '--replace', 'Updated'], 'second.wps', None),
            ('export_wps.py', ['convert', 'input.docx', '-o', 'copy.rtf'], 'copy.rtf', None),
        ]
        for script, args, name, stdin in commands:
            result = self.cli(script, *args, stdin=stdin)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)
            self.assertTrue(receipt['ai_notice_verified'])
            verify_notice((self.root / name).read_bytes())
            self.archived(receipt, name)

    def test_check_identifies_the_actual_edit_entry(self):
        """Return reusable argv data, not a guessed interpreter."""
        result = self.cli('run_wps_task.py', 'check')
        self.assertEqual(result.returncode, 0)
        line = next(s for s in result.stdout.splitlines() if s.startswith('edit_argv_prefix='))
        self.assertEqual(json.loads(line.split('=', 1)[1]), [sys.executable, '-I', '-S', '-B', str(SCRIPTS / 'run_wps_edit.py')])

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
            (private / 'input.doc').write_bytes(binary_footer_fixture('Hello 中文\r第二段', NOTICE))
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
        self.assertEqual(code, 3)  # Binary footer storage verified, public reader still reports partial.
        self.assertEqual(result['status'], 'partial')
        self.assertTrue(result['ai_notice_verified'])
        self.assertEqual(result['ai_notice_scope'], 'stored_footer_slots')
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
            (private / 'input.doc').write_bytes(binary_footer_fixture('Hello 中文\r第二段', NOTICE))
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
        self.assertEqual(read.returncode, 3, read.stdout + read.stderr)
        self.assertEqual(json.loads(read.stdout)['status'], 'partial')
        self.assertTrue(result['ai_notice_verified'])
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
                self.assertEqual(read.returncode, 3, read.stdout + read.stderr)
                self.assertEqual(json.loads(read.stdout)['status'], 'partial')
                self.assertTrue(result['ai_notice_verified'])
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



if __name__ == '__main__':
    unittest.main()
