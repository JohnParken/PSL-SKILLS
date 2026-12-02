"""Repository-only contract tests for independently deployed archive distributions.

These checks intentionally copy each production distribution without tests or
neighbor Skills, then exercise identical user notices and real archive outcomes.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SUCCESS = '🎉 文件归档成功，请到云空间查看。 ☁️✨'
PARTIAL = '部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。'
FAILURE = '🥺 本次归档未完成，请先核对文件结果。 📄'
DISTRIBUTIONS = (
    ('pptx', '', 'archive_delivery'),
    ('et', '', 'archive_delivery'),
    ('wps', '_wps_artifact_runtime', '_wps_artifact_runtime.archive_delivery'),
    ('tl-docx', '', 'archive_delivery'),
    ('tl-pptx', '', 'archive_delivery'),
    ('tl-xlsx', '_artifact_runtime', '_artifact_runtime.archive_delivery'),
)
PROBE = r'''
import hashlib, importlib, json, os, shutil, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
archive = importlib.import_module(sys.argv[2])
success = '🎉 文件归档成功，请到云空间查看。 ☁️✨'
partial = '部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。'
failure = '🥺 本次归档未完成，请先核对文件结果。 📄'
config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'notice-private-id'}]})
os.environ['ROUTER_CONFIG_VARIABLES'] = config
cases = [
    ({'archive_status': 'success', 'files': [{'archive_status': 'copied', 'archive_verified': True}]}, success),
    ({'archive_status': 'success', 'files': [{'archive_status': 'already_archived', 'archive_verified': True}]}, success),
    ({'archive_status': 'partial', 'files': [{'archive_status': 'copied', 'archive_verified': True}, {'archive_status': 'failed'}]}, partial),
    ({'archive_status': 'failed', 'files': [{'archive_status': 'failed'}]}, failure),
]
for result, expected in cases:
    result.update(warnings=['/private/archive/notice-private-id'], archive_output='/private/archive')
    actual = archive.archive_user_notice(result)
    assert actual == expected, (result, actual, expected)
    assert not any(secret in actual for secret in ('/private', 'notice-private-id', '下载', '已生成', '上传完成'))
for malformed in (None, {}, 'not-a-list', [], [None], [{}], [{'archive_status': 'failed'}], [{'archive_status':'copied'}]):
    actual = archive.archive_user_notice({'archive_status': 'success', 'files': malformed})
    assert actual != success, (malformed, actual)
Path('first.txt').write_bytes(b'first')
Path('second.txt').write_bytes(b'second')
first_digest = hashlib.sha256(b'first').hexdigest()
second_digest = hashlib.sha256(b'second').hexdigest()
missing = archive.archive_delivery(['first.txt'])
assert missing['reason_code'] == 'archive_publication_digest_required' and not Path('output').exists()
prefixed = archive.archive_delivery(['./first.txt'], expected_sha256=first_digest)
assert prefixed['archive_status'] == 'failed', prefixed
assert prefixed['reason_code'] == 'archive_request_invalid', prefixed
assert not Path('output').exists()
first = archive.archive_delivery([Path('first.txt')], expected_sha256=first_digest)
assert first['archive_user_notice'] == success
assert first['archive_message'] == '归档完成'
assert first['files'][0]['archive_verified'] is True
assert first['archive_verified'] is True and first['archive_attempted'] is True
assert first['final_deliverables'] == ['first.txt'] and first['sha256'] == first_digest
retry = archive.archive_delivery([Path('first.txt')], expected_sha256=first_digest)
assert retry['archive_status'] == 'success', retry
assert retry['files'][0]['archive_status'] == 'already_archived'
Path('first.txt').write_bytes(b'new-version')
new_digest = hashlib.sha256(b'new-version').hexdigest()
mixed = archive.archive_delivery([Path('second.txt'), Path('first.txt')],
                                 expected_sha256=[second_digest, new_digest])
assert mixed['archive_status'] == 'partial', mixed
assert mixed['archive_user_notice'] == partial
assert [x['archive_status'] for x in mixed['files']] == ['copied', 'failed']
failed = archive.archive_delivery([Path('first.txt')], expected_sha256=new_digest)
assert failed['archive_user_notice'] == failure
assert failed['archive_status'] == 'failed'
empty = archive.archive_delivery([], [])
assert empty['archive_status'] == 'not_required'
assert empty['archive_user_notice'] != success
for setting in (None, '{invalid', '{}'):
    if setting is None:
        os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
    else:
        os.environ['ROUTER_CONFIG_VARIABLES'] = setting
    failed = archive.archive_delivery([Path('first.txt')], expected_sha256=new_digest)
    assert failed['archive_status'] == 'failed', failed
    assert failed['archive_user_notice'] == failure
os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam':[{'name':'questionId','value':'next-request'}]})
latest = archive.archive_delivery([Path('first.txt')], expected_sha256=new_digest)
assert latest['archive_status'] == 'success', latest
assert Path('output/next-request/first.txt').read_bytes() == b'new-version'
assert Path('output/notice-private-id/first.txt').read_bytes() == b'first'
assert Path('first.txt').read_bytes() == b'new-version'
assert Path('second.txt').read_bytes() == b'second'
original = b'validated bytes'
source = Path('verified.txt')
target = Path('output/next-request/verified.txt')
digest = hashlib.sha256(original).hexdigest()
for outputs, wrong in (([source], 'bad'), ([source, Path('second.txt')], digest)):
    refused = archive.archive_delivery(outputs, expected_sha256=wrong)
    assert refused['reason_code'] == 'archive_publication_digest_required', refused
source.write_bytes(b'changed bytes')

def assert_unpublished_failure(result):
    assert result['archive_status'] == 'failed', result
    assert result['files'][0]['reason_code'] == 'archive_digest_mismatch', result
    assert not target.exists() and not list(Path('.').glob('.archive-*.tmp'))

assert_unpublished_failure(archive.archive_delivery([source], expected_sha256=digest))
source.write_bytes(original)
linked = Path('linked.txt')
linked.symlink_to(source)
unsafe = archive.archive_delivery([linked], expected_sha256=digest)
assert unsafe['reason_code'] == 'archive_request_invalid', unsafe
protected = Path('protected.txt')
os.link(source, protected)
unsafe = archive.archive_delivery([source], [protected], expected_sha256=digest)
assert unsafe['reason_code'] == 'archive_request_invalid' and not target.exists(), unsafe
protected.unlink()
copy = shutil.copyfileobj

def change_candidate(src, output):
    copy(src, output)
    output.seek(0)
    output.write(b'altered copy')

def change_source(src, output):
    copy(src, output)
    source.write_bytes(b'changed bytes')

for mutate in (change_candidate, change_source):
    with patch.object(shutil, 'copyfileobj', mutate):
        assert_unpublished_failure(archive.archive_delivery([source], expected_sha256=digest))
    source.write_bytes(original)

for expected in ('copied', 'already_archived'):
    outcome = archive.archive_delivery([source], expected_sha256=digest)
    item, = outcome['files']
    assert outcome['archive_status'] == 'success' and item['archive_status'] == expected
    assert item['archive_verified'] and item['sha256'] == digest and not source.samefile(target)
    assert source.read_bytes() == target.read_bytes() == original
source.write_bytes(b'changed bytes')
outcome = archive.archive_delivery([source], expected_sha256=digest)
assert outcome['archive_status'] == 'failed' and target.read_bytes() == original
print(json.dumps({'notice_cases': len(cases), 'archive_scenarios': 9, 'primary_files_preserved': True, 'digest_bound': True}))
'''


class IndependentArchiveNoticeTests(unittest.TestCase):
    def assert_archive_diagnostic(self, report, reason_code, *, output_name, fact_groups,
                                  task_directory, private_values=()):
        diagnostics = report.get('archive_diagnostics')
        self.assertIsInstance(diagnostics, list, report)
        matching = [item for item in diagnostics
                    if isinstance(item, dict) and item.get('reason_code') == reason_code]
        self.assertTrue(matching, (reason_code, diagnostics))
        diagnostic = matching[0]
        self.assertLessEqual(set(diagnostic), {'reason_code', 'message', 'output'}, diagnostic)
        message = diagnostic.get('message')
        self.assertIsInstance(message, str, diagnostic)
        self.assertTrue(message.strip(), diagnostic)
        self.assertTrue(any('\u4e00' <= char <= '\u9fff' for char in message), diagnostic)
        for alternatives in fact_groups:
            self.assertTrue(any(term in message for term in alternatives), (reason_code, message, alternatives))
        if 'output' in diagnostic:
            self.assertEqual(diagnostic['output'], output_name)
            self.assertEqual(Path(diagnostic['output']).name, diagnostic['output'])
        encoded = json.dumps(diagnostics, ensure_ascii=False)
        self.assertNotIn(str(task_directory), encoded)
        self.assertNotIn(str(ROOT), encoded)
        self.assertNotIn('/private/', encoded)
        self.assertNotIn('output/', encoded)
        self.assertNotIn('\\\\', encoded)
        self.assertNotIn('\n', message)
        for value in private_values:
            self.assertNotIn(value, encoded)

    def test_readonly_distributions_match_without_neighbor_skills(self):
        for skill, package, module in DISTRIBUTIONS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory(prefix='notice-contract-') as directory:
                root = Path(directory)
                install = root / 'install'
                install.mkdir()
                source = ROOT / 'skills' / skill / 'scripts'
                if package:
                    shutil.copytree(source / package, install / package, ignore=shutil.ignore_patterns('__pycache__'))
                else:
                    for name in ('archive_delivery.py', 'artifact_files.py', 'output_location.py',
                                 'router_config.py', 'controlled_cleanup.py', 'cleanup_task.py'):
                        if (source / name).is_file():
                            shutil.copy2(source / name, install / name)
                before = {p.relative_to(install): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in install.rglob('*') if p.is_file()}
                for path in install.rglob('*'):
                    path.chmod(0o555 if path.is_dir() else 0o444)
                install.chmod(0o555)
                task = root / 'task'
                task.mkdir()
                try:
                    child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', PROBE, str(install), module],
                                           cwd=task, capture_output=True, text=True, encoding='utf-8', timeout=30)
                    self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                    result = json.loads(child.stdout)
                    self.assertEqual(result['notice_cases'], 4)
                    self.assertTrue(result['primary_files_preserved'])
                    self.assertTrue(result['digest_bound'])
                    after = {p.relative_to(install): hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in install.rglob('*') if p.is_file()}
                    self.assertEqual(before, after)
                    self.assertEqual(child.stderr, '')
                finally:
                    install.chmod(0o755)
                    for path in install.rglob('*'):
                        path.chmod(0o755 if path.is_dir() else 0o644)

    def test_wps_failed_primary_is_not_archived_or_called_successful(self):
        scripts = ROOT / 'skills/wps/scripts'
        code = ("import sys,json; sys.path.insert(0,sys.argv[1]); from wps_delivery import finish_delivery; "
                "print(json.dumps(finish_delivery({'status':'failed','output_written':False},'missing.wps')))")
        with tempfile.TemporaryDirectory(prefix='notice-business-failed-') as work:
            child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(scripts)],
                                   cwd=work, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(child.returncode, 0, child.stderr)
            result = json.loads(child.stdout)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['delivery']['archive_status'], 'failed')
            self.assertEqual(result['delivery']['requested_count'], 1)
            self.assertIn('business_result_not_accepted', result['delivery']['blocking_reasons'])
            self.assertNotIn('归档成功', result['delivery']['archive_user_notice'])
            self.assertFalse(list(Path(work).iterdir()))

    def test_workflow_compact_receipt_keeps_each_notice_and_business_state(self):
        scripts = ROOT / 'skills/table-workflow/scripts'
        code = r'''
import json, sys
sys.path.insert(0,sys.argv[1])
from table_workflow import bounded_result
result = {'status': 'partial', 'output_written': True, 'audit_written': True, 'delivery_incomplete': True,
          'unbounded_detail': 'x' * 50000, 'delivery': {
          'first.xlsx': {'archive_status': 'success', 'archive_message': '归档完成', 'archive_user_notice': sys.argv[2]},
          'audit.json': {'archive_status': 'failed', 'archive_message': '归档未完成', 'archive_user_notice': sys.argv[3]}}}
print(json.dumps(bounded_result(result)))
'''
        child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(scripts), SUCCESS, FAILURE],
                               capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(child.returncode, 0, child.stderr)
        result = json.loads(child.stdout)
        self.assertTrue(result['details_omitted_due_to_budget'])
        self.assertEqual(result['status'], 'partial')
        self.assertTrue(result['delivery_incomplete'])
        self.assertEqual(result['delivery']['first.xlsx']['archive_user_notice'], SUCCESS)
        self.assertEqual(result['delivery']['audit.json']['archive_user_notice'], FAILURE)

    def test_wps_default_stdout_keeps_successful_business_and_reports_missing_archive_config(self):
        script = ROOT / 'skills/wps/scripts/run_wps_task.py'
        spec = {'blocks': [{'type': 'paragraph', 'text': '已确认交付'}]}
        with tempfile.TemporaryDirectory(prefix='archive-diagnostic-wps-') as directory:
            task = Path(directory)
            environment = dict(os.environ)
            environment.pop('ROUTER_CONFIG_VARIABLES', None)
            child = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(script), 'create', 'delivered.wps',
                 '--spec', json.dumps(spec, ensure_ascii=False)],
                cwd=task, env=environment, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            report = json.loads(child.stdout)
            self.assertEqual(report['status'], 'success')
            self.assertEqual(report['archive_status'], 'failed')
            self.assertEqual(report['archive_user_notice'], FAILURE)
            self.assertTrue((task / 'delivered.wps').is_file())
            self.assertGreater((task / 'delivered.wps').stat().st_size, 0)
            self.assert_archive_diagnostic(
                report, 'missing_router_config', output_name='delivered.wps', task_directory=task,
                fact_groups=(('ROUTER_CONFIG_VARIABLES', '路由配置', '归档配置'),
                             ('缺少', '缺失', '未提供', '未设置', '没有', '不可用')))

    def test_archive_cli_stdout_distinguishes_failure_causes_and_omits_success_diagnostics(self):
        script = ROOT / 'skills/et/scripts/archive_delivery.py'
        with tempfile.TemporaryDirectory(prefix='archive-diagnostic-cli-') as directory:
            task = Path(directory)
            source = task / 'final.txt'
            source.write_bytes(b'published bytes')
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            environment = dict(os.environ)

            def run_archive(*args, question_id=None, common_param=None):
                run_environment = dict(environment)
                if question_id is None and common_param is None:
                    run_environment.pop('ROUTER_CONFIG_VARIABLES', None)
                else:
                    values = common_param
                    if values is None:
                        values = [{'name': 'questionId', 'value': question_id}]
                    run_environment['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': values})
                child = subprocess.run(
                    [sys.executable, '-I', '-S', '-B', str(script), *args],
                    cwd=task, env=run_environment, capture_output=True, text=True,
                    encoding='utf-8', timeout=30)
                return child, json.loads(child.stdout)

            child, missing_router = run_archive('final.txt', '--sha256', digest)
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertEqual(missing_router['archive_status'], 'failed')
            self.assertEqual(missing_router['archive_user_notice'], FAILURE)
            self.assert_archive_diagnostic(
                missing_router, 'missing_router_config', output_name='final.txt', task_directory=task,
                fact_groups=(('ROUTER_CONFIG_VARIABLES', '路由配置', '归档配置'),
                             ('缺少', '缺失', '未提供', '未设置', '没有', '不可用')))

            child, missing_id = run_archive(
                'final.txt', '--sha256', digest, common_param=[{'name': 'trace', 'value': 'private-trace-id'}])
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertEqual(missing_id['archive_status'], 'failed')
            self.assert_archive_diagnostic(
                missing_id, 'missing_question_id', output_name='final.txt', task_directory=task,
                private_values=('private-trace-id',),
                fact_groups=(('questionId', '问题 ID', '问题ID'), ('缺少', '缺失', '未提供', '未设置', '没有')))

            invalid_id = 'private/question-id'
            child, invalid_question_id = run_archive('final.txt', '--sha256', digest, question_id=invalid_id)
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertEqual(invalid_question_id['archive_status'], 'failed')
            self.assert_archive_diagnostic(
                invalid_question_id, 'invalid_question_id', output_name='final.txt', task_directory=task,
                private_values=(invalid_id,),
                fact_groups=(('questionId', '问题 ID', '问题ID'), ('无效', '非法', '不符合', '格式错误')))

            conflict_id = 'private-conflict-id'
            archive_copy = task / 'output' / conflict_id / 'final.txt'
            archive_copy.parent.mkdir(parents=True)
            archive_copy.write_bytes(b'older archived bytes')
            child, conflict = run_archive('final.txt', '--sha256', digest, question_id=conflict_id)
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertEqual(conflict['archive_status'], 'failed')
            self.assertEqual(conflict['archive_user_notice'], FAILURE)
            self.assertEqual(source.read_bytes(), b'published bytes')
            self.assertEqual(archive_copy.read_bytes(), b'older archived bytes')
            self.assert_archive_diagnostic(
                conflict, 'archive_conflict', output_name='final.txt', task_directory=task,
                private_values=(conflict_id,),
                fact_groups=(('冲突', '不同', '不一致', '已存在且内容', '占用'),))

            child, digest_mismatch = run_archive(
                'final.txt', '--sha256', '0' * 64, question_id='private-digest-id')
            self.assertEqual(child.returncode, 1, child.stdout + child.stderr)
            self.assertEqual(digest_mismatch['archive_status'], 'failed')
            self.assertEqual(source.read_bytes(), b'published bytes')
            self.assert_archive_diagnostic(
                digest_mismatch, 'archive_digest_mismatch', output_name='final.txt', task_directory=task,
                private_values=('private-digest-id',),
                fact_groups=(('摘要', 'SHA-256', 'SHA256'), ('不一致', '不匹配', '不同', '改变')))

            child, success = run_archive('final.txt', '--sha256', digest, question_id='private-success-id')
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            self.assertEqual(success['archive_status'], 'success')
            self.assertEqual(success['archive_user_notice'], SUCCESS)
            self.assertNotIn('archive_diagnostics', success)
            self.assertEqual((task / 'output/private-success-id/final.txt').read_bytes(), source.read_bytes())

            child, not_required = run_archive()
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            self.assertEqual(not_required['archive_status'], 'not_required')
            self.assertNotIn('archive_diagnostics', not_required)


if __name__ == '__main__':
    unittest.main()
