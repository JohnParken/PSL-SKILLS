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
    ('docx', '', 'archive_delivery'),
    ('pptx', '', 'archive_delivery'),
    ('et', '', 'archive_delivery'),
    ('xlsx', '_artifact_runtime', '_artifact_runtime.archive_delivery'),
    ('wps', '_wps_artifact_runtime', '_wps_artifact_runtime.archive_delivery'),
    ('tl-docx', '', 'archive_delivery'),
    ('tl-pptx', '', 'archive_delivery'),
    ('tl-xlsx', '_artifact_runtime', '_artifact_runtime.archive_delivery'),
)
DIGEST_BOUND = {'pptx', 'tl-pptx', 'wps', 'tl-docx'}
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
prefixed = archive.archive_delivery(['./first.txt'], [])
assert prefixed['archive_status'] == 'failed', prefixed
assert prefixed['reason_code'] == 'archive_request_invalid', prefixed
assert not Path('output').exists()
first = archive.archive_delivery([Path('first.txt')], [])
assert first['archive_user_notice'] == success
assert first['archive_message'] == '归档完成'
assert first['files'][0]['archive_verified'] is True
retry = archive.archive_delivery([Path('first.txt')], [])
assert retry['archive_status'] == 'success', retry
assert retry['files'][0]['archive_status'] == 'already_archived'
Path('first.txt').write_bytes(b'new-version')
mixed = archive.archive_delivery([Path('second.txt'), Path('first.txt')], [])
assert mixed['archive_status'] == 'partial', mixed
assert mixed['archive_user_notice'] == partial
assert [x['archive_status'] for x in mixed['files']] == ['copied', 'failed']
failed = archive.archive_delivery([Path('first.txt')], [])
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
    failed = archive.archive_delivery([Path('first.txt')], [])
    assert failed['archive_status'] == 'failed', failed
    assert failed['archive_user_notice'] == failure
os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam':[{'name':'questionId','value':'next-request'}]})
latest = archive.archive_delivery([Path('first.txt')], [])
assert latest['archive_status'] == 'success', latest
assert Path('output/next-request/first.txt').read_bytes() == b'new-version'
assert Path('output/notice-private-id/first.txt').read_bytes() == b'first'
assert Path('first.txt').read_bytes() == b'new-version'
assert Path('second.txt').read_bytes() == b'second'
bound = sys.argv[3] == 'bound'
if bound:
    original = b'validated bytes'
    source = Path('verified.txt')
    target = Path('output/next-request/verified.txt')
    digest = hashlib.sha256(original).hexdigest()
    for outputs, wrong in (([source], 'bad'), ([source, Path('second.txt')], digest)):
        refused = archive.archive_delivery(outputs, expected_sha256=wrong)
        assert refused['reason_code'] == 'archive_request_invalid', refused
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

    for expected_sha256 in (digest, None):
        for mutate in (change_candidate, change_source):
            with patch.object(shutil, 'copyfileobj', mutate):
                assert_unpublished_failure(archive.archive_delivery([source], expected_sha256=expected_sha256))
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
print(json.dumps({'notice_cases': len(cases), 'archive_scenarios': 9, 'primary_files_preserved': True, 'digest_bound': bound}))
'''


class IndependentArchiveNoticeTests(unittest.TestCase):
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
                    mode = 'bound' if skill in DIGEST_BOUND else 'unbound'
                    child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', PROBE, str(install), module, mode],
                                           cwd=task, capture_output=True, text=True, encoding='utf-8', timeout=30)
                    self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                    result = json.loads(child.stdout)
                    self.assertEqual(result['notice_cases'], 4)
                    self.assertTrue(result['primary_files_preserved'])
                    self.assertEqual(result['digest_bound'], skill in DIGEST_BOUND)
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


if __name__ == '__main__':
    unittest.main()
