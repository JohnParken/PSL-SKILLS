"""Archive and owned-config lifecycle regressions; only isolated synthetic tasks."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx import Workbook, CT
from run_xlsx_task import run_task
from xlsx_delivery import compact_write_receipt, finish_delivery
from xlsx_tabular import export_table, import_table
from _artifact_runtime.controlled_cleanup import cleanup_task
from test_xlsx_management import fictional_facts, spec_for, config_example
from xlsx_management import build
from test_xlsx_dashboard import query

SCRIPTS = Path(__file__).resolve().parents[1]
SPEC = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '中文'}, 'B1': {'value': 42}}}]}


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.temp = tempfile.TemporaryDirectory(prefix='xlsx-delivery-')
        os.chdir(self.temp.name)
        self.env = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'test'}]}), 'DOCX_DEBUG_ROUTER_CONFIG': '0'}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        os.chdir(self.previous)
        self.temp.cleanup()

    def cli(self, script, *args):
        child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/script), *args], capture_output=True, text=True)
        return child.returncode, json.loads(child.stdout)

    def task(self, filename='report.xlsx', spec=None):
        return run_task({'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', filename], 'output': filename, 'configs': {'spec': SPEC if spec is None else spec}})

    def test_first_edit_copy_exact_and_protected(self):
        self.task()
        patch = json.dumps({'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 77}}}]})
        def execute(source, target):
            return subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'run_xlsx_task.py'),
                                   '--ai-notice-cell', 'Data', 'D1', '--edit', source, '--output', target],
                                  input=patch, capture_output=True, text=True)
        no_notice = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'run_xlsx_task.py'),
                                    '--edit', 'report.xlsx', '--output', 'unmarked.xlsx'],
                                   input=patch, capture_output=True, text=True)
        self.assertNotEqual(no_notice.returncode, 0)
        self.assertIn('--ai-notice-cell', no_notice.stdout)
        self.assertFalse(Path('unmarked.xlsx').exists())
        before = Path('report.xlsx').read_bytes()
        self.assertEqual(execute('report.xlsx', 'named.xlsx').returncode, 0)
        created = Path('named.xlsx').read_bytes()
        self.assertNotEqual(execute('report.xlsx', 'named.xlsx').returncode, 0)
        self.assertNotEqual(execute('report.xlsx', 'report.xlsx').returncode, 0)
        self.assertEqual(Path('report.xlsx').read_bytes(), before)
        self.assertEqual(Path('named.xlsx').read_bytes(), created)
        self.assertEqual(len(list(Path().glob('*.xlsx'))), 2)

    def test_continue_edit_binds_filename_digest_and_current_turn(self):
        _, created = self.task()
        patch_spec = json.dumps({'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 77}}}]})
        def call(name, digest):
            proc = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'run_xlsx_task.py'),
                                   '--ai-notice-cell', 'Data', 'D1', '--continue-edit', name, digest],
                                  input=patch_spec, capture_output=True, text=True)
            return proc.returncode, json.loads(proc.stdout)

        self.assertNotEqual(call('output/test/report.xlsx', created['sha256'])[0], 0)
        rc, updated = call('report.xlsx', created['sha256'])
        self.assertEqual(rc, 0, updated)
        self.assert_archived(updated, 'report.xlsx')
        self.assertEqual(updated['ai_notice']['status'], 'applied')
        self.assertNotEqual(updated['sha256'], created['sha256'])
        self.assertNotEqual(call('report.xlsx', created['sha256'])[0], 0)
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': '{"commonParam":[{"name":"questionId","value":"next"}]}'}):
            self.assertNotEqual(call('report.xlsx', updated['sha256'])[0], 0)
            spec = {'arguments': ['edit', 'output/test/report.xlsx', '@patch', 'another.xlsx'],
                    'configs': {'patch': json.loads(patch_spec)}}
            with self.assertRaisesRegex(ValueError, 'top-level'):
                run_task(spec)
        self.assertEqual(sorted(p.name for p in Path().glob('*.xlsx')), ['report.xlsx'])
        self.assertFalse(Path('output/next').exists())
        self.assertEqual(hashlib.sha256(Path('report.xlsx').read_bytes()).hexdigest(), updated['sha256'])

    def assert_archived(self, result, filename):
        digest = hashlib.sha256(Path(filename).read_bytes()).hexdigest()
        self.assertTrue(result['archive_attempted'])
        self.assertEqual(result['final_deliverables'], [filename])
        self.assertIs(result['archive_verified'], True)
        self.assertEqual(result['sha256'], digest)
        self.assertTrue(result['archive_message'])
        self.assertTrue(result['cleanup_complete'])
        if 'delivery' in result:
            self.assertEqual(result['delivery']['archive_status'], 'success')
            self.assertEqual(result['delivery']['archive_message'], '归档完成')
            self.assertTrue(result['delivery']['files'][0]['archive_verified'])
            notice = result['delivery']['archive_user_notice']
        else:
            self.assertEqual(result['archive_status'], 'success')
            notice = result['archive_user_notice']
        self.assertIn('云空间', notice)
        self.assertEqual(Path(filename).read_bytes(), Path('output/test', Path(filename).name).read_bytes())

    def test_owned_json_success_cleans_and_final_remains(self):
        code, result = self.task()
        self.assertEqual(code, 0)
        self.assert_archived(result, 'report.xlsx')
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertIsNone(result['manifest'])
        self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))
        self.assertEqual(Workbook.load('report.xlsx').cells['Data']['A1']['value'], '中文')

    def test_archive_residual_keeps_archive_success_and_still_cleans_owned_config(self):
        from run_xlsx_task import _run_child

        owned_configs = []

        def report_archive_residual(script, arguments):
            code, result = _run_child(script, arguments)
            self.assertEqual(code, 0)
            self.assertTrue(result['archive_verified'])
            config = Path(arguments[1])
            self.assertTrue(config.is_file())
            owned_configs.append(config)
            self.assertEqual(Path('output/test/report.xlsx').read_bytes(), Path('report.xlsx').read_bytes())
            Path('archive-owned.tmp').write_bytes(b'archive residual')
            result['delivery'].update(temporary_residuals=['archive-owned.tmp'], cleanup_complete=False)
            return code, result

        with patch('run_xlsx_task._run_child', side_effect=report_archive_residual):
            code, result = self.task()
        self.assertEqual(code, 3)
        self.assertEqual(result['archive_status'], 'success')
        self.assertTrue(result['archive_verified'])
        self.assertFalse(result['cleanup_complete'])
        self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertIsNone(result['manifest'])
        self.assertEqual(len(owned_configs), 1)
        self.assertFalse(owned_configs[0].exists())
        self.assertEqual(Path('archive-owned.tmp').read_bytes(), b'archive residual')

    def test_candidate_cleanup_failure_preserves_archive_and_cleans_owned_config(self):
        unlink = os.unlink

        def deny_candidate_unlink(name, *args, **kwargs):
            if str(name).startswith('.xlsx-stage-'):
                raise PermissionError('injected candidate cleanup failure')
            return unlink(name, *args, **kwargs)

        with (patch.object(os, 'unlink', deny_candidate_unlink),
              patch.object(os, 'supports_dir_fd', os.supports_dir_fd | {deny_candidate_unlink})):
            code, result = self.task()
        self.assertEqual(code, 3, result)
        self.assertTrue(result['archive_verified'])
        self.assertFalse(result['same_turn_edit_ready'])
        self.assertFalse(result['business_cleanup_complete'])
        self.assertFalse(result['cleanup_complete'])
        self.assertEqual(result['task_status'], 'cleanup_incomplete')
        self.assertTrue(result['cleanup']['manifest_removed'])
        staged, = Path('.').glob('.xlsx-stage-*')
        self.assertTrue(staged.samefile('report.xlsx'))
        self.assertEqual(Path('report.xlsx').read_bytes(), Path('output/test/report.xlsx').read_bytes())

    def test_runner_accepts_dot_prefixed_inputs_with_owned_config(self):
        Path('inputs').mkdir()
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        Path('source.xlsx').rename('inputs/source.xlsx')
        original = Path('inputs/source.xlsx').read_bytes()
        patch_spec = {'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 99}}}]}
        code, result = run_task({'script': 'stdlib_xlsx.py',
            'arguments': ['edit', './inputs/source.xlsx', '@spec', 'edited.xlsx'],
            'output': 'edited.xlsx', 'inputs': ['./inputs/source.xlsx'], 'configs': {'spec': patch_spec}})
        self.assertEqual(code, 0, result)
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertEqual(Path('inputs/source.xlsx').read_bytes(), original)
        self.assertEqual(Workbook.load('edited.xlsx').cells['Data']['B1']['value'], 99)
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))

    def test_runner_rejects_unsafe_inputs_before_normalization(self):
        Path('source.json').write_text('{}', encoding='utf-8')
        Path('linked.json').symlink_to('source.json')
        Path('linked-dir').symlink_to('.')
        for name in ('../source.json', './a/../source.json', str(Path.cwd() / 'source.json'),
                     r'..\source.json', 'a//source.json', 'linked.json', 'linked-dir/./source.json'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                run_task({'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'out.xlsx'],
                          'output': 'out.xlsx', 'inputs': [name], 'configs': {'spec': SPEC}})
        self.assertFalse(Path('out.xlsx').exists())
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))

    def test_runner_checks_auto_inputs_in_both_config_modes(self):
        Path('inputs').mkdir()
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        Path('source.xlsx').rename('inputs/source.xlsx')
        original = Path('inputs/source.xlsx').read_bytes()
        patch_spec = {'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 101}}}]}
        Path('patch.json').write_text(json.dumps(patch_spec), encoding='utf-8')
        for with_config in (False, True):
            config = {'spec': patch_spec} if with_config else {}
            spec_arg = '@spec' if with_config else 'patch.json'
            with self.subTest(config=with_config):
                invalid = {'script': 'stdlib_xlsx.py',
                           'arguments': ['edit', './inputs//source.xlsx', spec_arg, 'bad.xlsx'],
                           'output': 'bad.xlsx', 'configs': config}
                with self.assertRaises(ValueError):
                    run_task(invalid)
                valid = {'script': 'stdlib_xlsx.py',
                         'arguments': ['edit', './inputs/./source.xlsx', spec_arg, f'good-{with_config}.xlsx'],
                         'output': f'good-{with_config}.xlsx', 'configs': config}
                code, result = run_task(valid)
                self.assertEqual(code, 0, result)
                self.assertEqual(Workbook.load(valid['output']).cells['Data']['B1']['value'], 101)
        self.assertEqual(Path('inputs/source.xlsx').read_bytes(), original)
        self.assertFalse(Path('bad.xlsx').exists())
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))

    def test_explicit_inputs_reject_empty_components_in_both_config_modes(self):
        Path('inputs').mkdir()
        Path('inputs/source.json').write_text('{}', encoding='utf-8')
        Path('spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        for with_config in (False, True):
            for name in ('inputs//source.json', 'inputs/source.json/'):
                spec_arg = '@spec' if with_config else 'spec.json'
                configs = {'spec': SPEC} if with_config else {}
                with self.subTest(config=with_config, name=name), self.assertRaises(ValueError):
                    run_task({'script': 'stdlib_xlsx.py', 'arguments': ['create', spec_arg, 'out.xlsx'],
                              'output': 'out.xlsx', 'inputs': [name], 'configs': configs})
        self.assertFalse(Path('out.xlsx').exists())
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))

    def test_runner_does_not_overwrite_dot_prefixed_input(self):
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        original = Path('source.xlsx').read_bytes()
        for configs in ({}, {'spec': SPEC}):
            spec_arg = '@spec' if configs else 'source.xlsx'
            with self.subTest(configs=bool(configs)), self.assertRaises(ValueError):
                run_task({'script': 'stdlib_xlsx.py',
                          'arguments': ['edit', './source.xlsx', spec_arg, 'source.xlsx'],
                          'output': 'source.xlsx', 'configs': configs})
        self.assertEqual(Path('source.xlsx').read_bytes(), original)

    def test_partial_result_archive_residual_never_reports_cleaned(self):
        def partial_child(script, arguments):
            Path('report.xlsx').write_bytes(b'partial output')
            Path('archive-owned.tmp').write_bytes(b'archive residual')
            return 2, {'status': 'incomplete', 'delivery': {
                'archive_status': 'failed', 'temporary_residuals': ['archive-owned.tmp']}}
        with patch('run_xlsx_task._run_child', side_effect=partial_child):
            code, result = self.task()
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['task_status'], 'cleanup_incomplete')
        self.assertFalse(result['cleanup']['cleanup_complete'])
        self.assertTrue(Path(result['manifest']).exists())
        self.assertEqual(Path('report.xlsx').read_bytes(), b'partial output')
        self.assertEqual(Path('archive-owned.tmp').read_bytes(), b'archive residual')

    def test_no_config_archive_residual_never_reports_successful_cleanup(self):
        Path('user-spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        result = {'status': 'created', 'delivery': {
            'archive_status': 'failed', 'temporary_residuals': ['archive-owned.tmp']}}
        with patch('run_xlsx_task._run_child', return_value=(0, result)):
            code, report = run_task({'script': 'stdlib_xlsx.py',
                'arguments': ['create', 'user-spec.json', 'report.xlsx'],
                'output': 'report.xlsx', 'configs': {}})
        self.assertEqual(code, 3)
        self.assertFalse(report['cleanup']['cleanup_complete'])
        self.assertEqual(report['task_status'], 'cleanup_incomplete')
        self.assertEqual(
            json.loads(Path('user-spec.json').read_text(encoding='utf-8')), SPEC
        )

    def test_failure_cleans_spec_and_preserves_original(self):
        Path('user.json').write_text('original', encoding='utf-8')
        code, result = self.task(spec={'invalid': True})
        self.assertEqual(code, 1)
        self.assertEqual(result['task_status'], 'failed_cleaned')
        self.assertIsNone(result['manifest'])
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertEqual(Path('user.json').read_text(encoding='utf-8'), 'original')
        self.assertFalse(Path('report.xlsx').exists())

    def test_existing_output_never_adopted_by_native_json_create(self):
        code, first = self.task()
        self.assertEqual(code, 0, first)
        original = Path('report.xlsx').read_bytes()
        request = {'arguments': ['create', '@spec', 'report.xlsx'], 'configs': {'spec': SPEC}}
        child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice'],
                               input=json.dumps(request), capture_output=True, text=True, timeout=20)
        self.assertEqual(child.returncode, 1, child.stdout)
        self.assertIn('already exists', json.loads(child.stdout)['message'])
        self.assertEqual(Path('report.xlsx').read_bytes(), original)
        self.assertEqual(Path('output/test/report.xlsx').read_bytes(), original)
        self.assertEqual(list(Path('.').glob('*.xlsx')), [Path('report.xlsx')])
        self.assertEqual(list(Path('output/test').iterdir()), [Path('output/test/report.xlsx')])
        self.assertFalse(list(Path('.').glob('*.cleanup.json')))

    def test_archive_only_collision_retains_requested_main_and_old_archive(self):
        target = Path('output/test/report.xlsx')
        target.parent.mkdir(parents=True)
        target.write_bytes(b'previous archive')
        code, result = self.task()
        self.assertEqual(code, 0)
        self.assertEqual(result['output'], 'report.xlsx')
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertFalse(result['same_turn_edit_ready'])
        self.assertEqual(result['delivery']['files'][0]['error_code'], 'archive_conflict')
        self.assertEqual(compact_write_receipt(result)['archive_failures'],
                         [{'output': 'report.xlsx', 'reason_code': 'archive_conflict'}])
        self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertEqual(result['sha256'], hashlib.sha256(Path('report.xlsx').read_bytes()).hexdigest())
        self.assertEqual(list(Path('.').glob('*.xlsx')), [Path('report.xlsx')])
        self.assertEqual(list(target.parent.iterdir()), [target])
        self.assertEqual(target.read_bytes(), b'previous archive')
        code, conflict = self.cli('archive_delivery.py', 'report.xlsx', '--sha256', result['sha256'])
        self.assertEqual(code, 1)
        self.assertEqual(conflict['files'][0]['error_code'], 'archive_conflict')
        rejected = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'archive_delivery.py'),
                                   'report.xlsx', '--replace-existing'], capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(target.read_bytes(), b'previous archive')

    def test_archive_failure_keeps_primary_and_removes_helpers(self):
        Path('output').write_text('blocked', encoding='utf-8')
        code, result = self.task()
        self.assertEqual(code, 0)
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertNotEqual(result['delivery']['archive_message'], '归档完成')
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertIsNone(result['manifest'])
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))
        self.assertTrue(Path('report.xlsx').exists())

    def test_missing_config_skips_archive_and_cleans(self):
        os.environ.pop('ROUTER_CONFIG_VARIABLES')
        code, result = self.task()
        self.assertEqual(code, 0)
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertIsNone(result['manifest'])
        self.assertFalse(list(Path('.').glob('xlsx-task-*')))
        self.assertFalse(Path('output').exists())

    def test_read_stdout_does_not_create_lifecycle_files(self):
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        before = set(Path('.').iterdir())
        code, result = self.cli('stdlib_xlsx.py', 'read', 'source.xlsx')
        self.assertEqual(code, 0)
        self.assertNotIn('delivery', result)
        self.assertEqual(set(Path('.').iterdir()), before)

    def test_external_workbook_edits_across_turns_keep_prior_content(self):
        from openpyxl import Workbook as External, load_workbook
        book = External()
        book.active.title = 'Data'
        book.active['A1'] = 'source'
        book.save('report.xlsx')
        original = Path('report.xlsx').read_bytes()
        def update(source, ref, expected=None):
            spec = {'sheets': [{'name': 'Data', 'cells': {ref: {'value': ref}}}]}
            args = ['edit', source, '@spec', source]
            if expected is not None:
                args.extend(['--expected-input-sha256', expected])
            code, result = run_task({'arguments': args,
                                     'configs': {'spec': spec}}, ai_notice=True)
            self.assertEqual(code, 0, result)
            self.assertTrue(result['archive_verified'])
            self.assertTrue(result['same_turn_edit_ready'])
            return result['output']
        current = update('report.xlsx', 'B2')
        self.assertEqual(current, 'report_第2版.xlsx')
        from hashlib import sha256
        previous = sha256(Path(current).read_bytes()).hexdigest()
        self.assertEqual(update(current, 'C3', previous), current)
        for destination in (current, 'separate.xlsx'):
            before = Path(current).read_bytes()
            args = ['edit', current, '@spec', destination, '--expected-input-sha256', previous]
            code, _ = run_task({'arguments': args, 'configs': {'spec': {'sheets': [
                {'name': 'Data', 'cells': {'C3': {'value': 'stale'}}}]}}}, ai_notice=True)
            self.assertNotEqual(code, 0)
            self.assertEqual(Path(current).read_bytes(), before)
            self.assertEqual((Path('output/test') / current).read_bytes(), before)
            self.assertFalse(Path('separate.xlsx').exists())
        q1 = Path(current).read_bytes()
        self.assertEqual(q1, (Path('output/test') / current).read_bytes())
        os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'next'}]})
        final = update(current, 'D4')
        self.assertEqual(final, 'report_第3版.xlsx')
        digest = hashlib.sha256(Path(final).read_bytes()).hexdigest()
        patch_spec = {'sheets': [{'name': 'Data', 'cells': {'E5': {'value': 'E5'}}}]}
        continued = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'run_xlsx_task.py'), '--ai-notice',
                                   '--continue-edit', final, digest],
                                   input=json.dumps(patch_spec), capture_output=True, text=True, timeout=20)
        self.assertEqual(continued.returncode, 0, continued.stdout + continued.stderr)
        continuation = json.loads(continued.stdout)
        self.assertEqual(continuation['output'], final)
        self.assertTrue(continuation['archive_verified'])
        self.assertTrue(continuation['same_turn_edit_ready'])
        self.assertEqual(Path('report.xlsx').read_bytes(), original)
        self.assertEqual(Path(current).read_bytes(), q1)
        self.assertEqual((Path('output/test') / current).read_bytes(), q1)
        self.assertEqual(Path(final).read_bytes(), (Path('output/next') / final).read_bytes())
        self.assertEqual(list(Path('output/next').iterdir()), [Path('output/next') / final])
        with Path(final).open('rb') as stream:
            reopened = load_workbook(stream)
            self.assertEqual([reopened['Data'][ref].value for ref in ('A1', 'B2', 'C3', 'D4', 'E5')],
                             ['source', 'B2', 'C3', 'D4', 'E5'])
            self.assertEqual(reopened['AI生成声明']['A1'].value, '本内容由AI生成，仅供参考。')
            reopened.close()

    def test_no_config_task_does_not_create_cleanup_manifest(self):
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        source_bytes = Path('source.xlsx').read_bytes()
        request = {'arguments': ['calculate', 'source.xlsx', 'calculated.xlsx']}
        code, result = run_task(request)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['task_status'], 'no_intermediates')
        self.assert_archived(result, 'calculated.xlsx')
        in_place = {'arguments': ['calculate', 'calculated.xlsx', 'calculated.xlsx',
                                 '--expected-input-sha256', result['sha256']]}
        code, updated = run_task(in_place)
        self.assertEqual(code, 0, updated)
        self.assert_archived(updated, 'calculated.xlsx')
        self.assertTrue(updated['same_turn_edit_ready'])
        published_bytes = Path('calculated.xlsx').read_bytes()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            run_task(request)
        next_config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'delivery-q2'}]})
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': next_config}):
            with self.assertRaisesRegex(ValueError, 'already exists'):
                run_task(request)
        self.assertEqual(Path('calculated.xlsx').read_bytes(), published_bytes)
        self.assertEqual(Path('output/test/calculated.xlsx').read_bytes(), published_bytes)
        self.assertEqual({path.name for path in Path('.').glob('*.xlsx')}, {'source.xlsx', 'calculated.xlsx'})
        self.assertFalse(Path('output/delivery-q2').exists())
        self.assertEqual(Path('source.xlsx').read_bytes(), source_bytes)
        self.assertFalse(list(Path('.').glob('*.cleanup.json')))

    def test_no_config_archive_failure_keeps_business_success_and_receipt(self):
        Path('spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        Path('output').write_text('blocked archive destination', encoding='utf-8')
        code, result = run_task({'script': 'stdlib_xlsx.py',
            'arguments': ['create', 'spec.json', 'report.xlsx'],
            'output': 'report.xlsx', 'configs': {}})
        self.assertEqual(code, 0)
        self.assertTrue(result['output_written'])
        self.assertTrue(Path('report.xlsx').is_file())
        self.assertTrue(result['archive_attempted'])
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertTrue(result['cleanup_complete'])

    def test_generation_failure_at_unused_name_cleans_helpers_and_keeps_history(self):
        Path('report.xlsx').write_bytes(b'previous main')
        target = Path('output/test/report.xlsx')
        target.parent.mkdir(parents=True)
        target.write_bytes(b'previous archive')
        code, result = self.task(filename='other.xlsx', spec={'invalid': True})
        self.assertEqual(code, 1)
        self.assertEqual(result['task_status'], 'failed_cleaned')
        self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertEqual(Path('report.xlsx').read_bytes(), b'previous main')
        self.assertEqual(target.read_bytes(), b'previous archive')
        self.assertEqual({p.name for p in Path('.').iterdir()}, {'report.xlsx', 'output'})

    def test_old_create_edit_cli_retains_user_specs(self):
        Path('spec.json').write_text(json.dumps(SPEC), encoding='utf-8')
        code, result = self.cli('stdlib_xlsx.py', 'create', 'spec.json', 'new.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'new.xlsx')
        Path('patch.json').write_text(
            json.dumps({'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 99}}}]}),
            encoding='utf-8',
        )
        code, result = self.cli('stdlib_xlsx.py', 'edit', 'new.xlsx', 'patch.json', 'edited.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'edited.xlsx')
        self.assertTrue(Path('spec.json').exists())
        self.assertTrue(Path('patch.json').exists())

    def test_csv_tsv_cli_archives_outputs_and_preserves_source(self):
        Path('input.csv').write_text('Name,Value\n甲,42\n', encoding='utf-8')
        original = Path('input.csv').read_bytes()
        code, result = self.cli('xlsx_tabular.py', 'import', 'input.csv', 'imported.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'imported.xlsx')
        code, result = self.cli('xlsx_tabular.py', 'export', 'imported.xlsx', 'table.tsv', '--sheet', 'Sheet1')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'table.tsv')
        self.assertEqual(Path('input.csv').read_bytes(), original)
        report = Path('table.tsv').read_bytes()
        request = {'script': 'xlsx_tabular.py', 'output': 'table.tsv',
                   'arguments': ['export', 'imported.xlsx', 'table.tsv', '--sheet', 'Sheet1']}
        with self.assertRaisesRegex(ValueError, 'already exists'):
            run_task(request)
        self.assertEqual(Path('table.tsv').read_bytes(), report)
        self.assertEqual(Path('output/test/table.tsv').read_bytes(), report)
        self.assertEqual(list(Path('.').glob('*.tsv')), [Path('table.tsv')])

    def test_csv_publication_digest_rejects_valid_replacement_before_archive(self):
        Workbook.create(SPEC)._save_for_delivery('source.xlsx')
        exported = export_table('source.xlsx', 'report.csv', 'Data')
        publication_sha = hashlib.sha256(Path('report.csv').read_bytes()).hexdigest()
        self.assertEqual(exported['sha256'], publication_sha)

        Path('replacement.csv').write_text('Name,Value\nreplacement,99\n', encoding='utf-8')
        imported = import_table('replacement.csv', 'replacement.xlsx')
        self.assertEqual(imported['sha256'], hashlib.sha256(Path('replacement.xlsx').read_bytes()).hexdigest())
        self.assertNotEqual(Path('report.csv').read_bytes(), Path('replacement.xlsx').read_bytes())
        with Path('report.csv').open('r+b') as stream:
            original = stream.read()
            stream.seek(0)
            stream.write(b'X' + original[1:])

        result = finish_delivery(exported, 'report.csv', ['source.xlsx'])
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertEqual(result['delivery']['diagnostic_code'], 'archive_digest_mismatch')
        self.assertFalse(result['archive_attempted'])
        self.assertFalse(Path('output/test/report.csv').exists())

    def test_compact_receipt_preserves_archive_failure_and_residual_cleanup(self):
        result = compact_write_receipt({
            'status': 'incomplete', 'output': 'report.xlsx', 'output_written': True,
            'sha256': 'a' * 64, 'archive_attempted': True,
            'final_deliverables': ['report.xlsx'], 'task_status': 'completed',
            'issues': [{'code': 'unsupported', 'sheet': 'Data'}],
            'cleanup': {'cleanup_complete': True},
            'delivery': {
                'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                'reason_code': 'archive_publication_digest_required',
                'archive_message': '归档未完成', 'archive_user_notice': 'archive failed',
                'temporary_residuals': ['.archive-owned.tmp'],
                'files': [{'output': 'report.xlsx', 'archive_status': 'failed',
                           'reason_code': 'archive_publication_digest_required'}],
            },
        })
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_verified'])
        self.assertEqual(result['reason_code'], 'archive_publication_digest_required')
        self.assertEqual(result['archive_temp_residual_count'], 1)
        self.assertNotIn('temporary_residuals', result)
        self.assertFalse(result['cleanup_complete'])
        self.assertEqual(result['sha256'], 'a' * 64)
        self.assertEqual(result['final_deliverables'], ['report.xlsx'])

    def test_wide_dashboard_and_generic_result_exports(self):
        Workbook.create(spec_for(fictional_facts()))._save_for_delivery('facts.xlsx')
        Path('query.json').write_text(json.dumps(config_example()), encoding='utf-8')
        code, result = self.cli('xlsx_management.py', 'facts.xlsx', '--sheet', 'Facts', '--query', 'query.json', '--xlsx', 'wide.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'wide.xlsx')
        wide = build('facts.xlsx', 'Facts', config_example())
        Path('wide.json').write_text(json.dumps(wide, default=str), encoding='utf-8')
        Path('dash.json').write_text(json.dumps(query()), encoding='utf-8')
        code, result = self.cli('xlsx_dashboard.py', 'wide.json', '--query', 'dash.json', '--xlsx', 'dashboard.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'dashboard.xlsx')
        code, result = self.cli('xlsx_result_export.py', 'wide.json', 'export.xlsx')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'export.xlsx')
        requests = [
            ('xlsx_management.py', ['facts.xlsx', '--sheet', 'Facts', '--query', 'query.json', '--xlsx', 'wide.xlsx'], 'wide.xlsx'),
            ('xlsx_result_export.py', ['wide.json', 'export.xlsx'], 'export.xlsx'),
            ('xlsx_dashboard.py', ['wide.json', '--query', 'dash.json', '--xlsx', 'dashboard.xlsx'], 'dashboard.xlsx'),
        ]
        for script, arguments, name in requests:
            with self.subTest(script=script):
                original = Path(name).read_bytes()
                request = {'script': script, 'arguments': arguments, 'output': name}
                with self.assertRaisesRegex(ValueError, 'already exists'):
                    run_task(request, ai_notice=True)
                self.assertEqual(Path(name).read_bytes(), original)
                self.assertEqual(Path('output/test', name).read_bytes(), original)
        self.assertEqual({path.name for path in Path('output/test').iterdir()}, {'wide.xlsx', 'export.xlsx', 'dashboard.xlsx'})

    def test_archive_alias_never_overwrites_input(self):
        Path('source.json').write_text('input', encoding='utf-8')
        Path('output/test').mkdir(parents=True)
        os.link('source.json', 'output/test/report.xlsx')
        book = Workbook.create(SPEC)
        book._save_for_delivery('report.xlsx')
        result = finish_delivery({'status': 'exported', **book.publication}, 'report.xlsx', ['source.json'])
        self.assertEqual(result['delivery']['archive_status'], 'failed')
        self.assertTrue(result['archive_attempted'])
        self.assertEqual(Path('source.json').read_text(encoding='utf-8'), 'input')

    def test_concurrent_same_request_has_one_winner_at_requested_name(self):
        spec = {'script': 'stdlib_xlsx.py', 'arguments': ['create', '@spec', 'same.xlsx'], 'output': 'same.xlsx', 'configs': {'spec': SPEC}}
        payload = json.dumps(spec)
        def run():
            p = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'run_xlsx_task.py'), '--ai-notice', '--verbose'], input=payload, text=True, capture_output=True)
            return p.returncode, json.loads(p.stdout)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: run(), range(2)))
        winners = [result for code, result in results if code == 0]
        self.assertEqual(sorted(code for code, _ in results), [0, 1], results)
        self.assertEqual([result['output'] for result in winners], ['same.xlsx'])
        self.assertEqual({p.name for p in Path('.').glob('*.xlsx')},
                         {result['output'] for result in winners})
        for result in winners:
            self.assertEqual(Workbook.load(result['output']).cells['Data']['B1']['value'], 42)
            self.assert_archived(result, result['output'])
            self.assertTrue(result['cleanup']['manifest_removed'])
        self.assertFalse(list(Path('.').glob('tll-xlsx-task-*')))
        self.assertFalse(list(Path('.').glob('.xlsx-stage-*')))

    def test_unknown_script_or_wrong_output_rejected_before_creation(self):
        for spec in ({'script':'unknown.py','arguments':[],'output':'x.xlsx'}, {'script':'stdlib_xlsx.py','arguments':['create','@spec','other.xlsx'],'output':'x.xlsx','configs':{'spec':SPEC}}):
            with self.assertRaises(ValueError):
                run_task(spec)
        self.assertFalse(list(Path('.').iterdir()))

    def test_cleanup_error_reports_incomplete_without_regeneration(self):
        with patch('run_xlsx_task.cleanup_task', side_effect=OSError('injected receipt failure')):
            code, result = self.task()
        self.assertEqual(code, 3)
        self.assertEqual(result['task_status'], 'cleanup_incomplete')
        self.assertTrue(Path('report.xlsx').exists())

    def test_macro_cli_preserves_opaque_vba_and_archives(self):
        book = Workbook.create(SPEC)
        book.parts['[Content_Types].xml'] = book.parts['[Content_Types].xml'].replace(
            b'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml',
            b'application/vnd.ms-excel.sheet.macroEnabled.main+xml',
        )
        book.parts['xl/vbaProject.bin'] = b'opaque-macro-sentinel'
        book._save_for_delivery('source.xlsm')
        code, result = self.cli('stdlib_xlsx.py', 'calculate', 'source.xlsm', 'result.xlsm')
        self.assertEqual(code, 0)
        self.assert_archived(result, 'result.xlsm')
        with zipfile.ZipFile('result.xlsm') as package:
            self.assertEqual(package.read('xl/vbaProject.bin'), b'opaque-macro-sentinel')

    def test_incomplete_calculation_keeps_exit_and_source_status(self):
        book = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A1': {'formula': 'UNKNOWN(1)'}}}]})
        book._save_for_delivery('source.xlsx')
        code, result = self.cli('stdlib_xlsx.py', 'calculate', 'source.xlsx', 'partial.xlsx')
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'incomplete')
        self.assert_archived(result, 'partial.xlsx')

    def test_incomplete_calculation_task_cleans_configs_and_keeps_delivery(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'formula': 'UNKNOWN(1)'}}}]}
        code, result = self.task(spec=spec)
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['task_status'], 'completed')
        self.assert_archived(result, 'report.xlsx')
        self.assertEqual(result['sha256'], hashlib.sha256(Path('report.xlsx').read_bytes()).hexdigest())
        self.assertIsNone(result['manifest'])
        self.assertNotIn('next_action', result)
        self.assertFalse(list(Path('.').glob('tll-xlsx-task-*')))
        self.assertTrue(result['cleanup']['cleanup_complete'])
        self.assertTrue(result['cleanup']['manifest_removed'])

    def test_symlink_output_and_parent_traversal_rejected(self):
        Path('user.txt').write_text('original', encoding='utf-8')
        Path('report.xlsx').symlink_to('user.txt')
        with self.assertRaises(ValueError):
            self.task()
        with self.assertRaises(ValueError):
            self.task(filename='../escape.xlsx')
        self.assertEqual(Path('user.txt').read_text(encoding='utf-8'), 'original')

    def test_remaining_report_clis_archive_relative_task_outputs(self):
        from copy import deepcopy
        from test_xlsx_deposits import rows_example, snapshot_spec, config_example as deposit_config
        from test_xlsx_deposit_structure import structure_config
        from test_xlsx_customers import records, spec_for as customer_spec, config_example as customer_config
        from test_xlsx_hierarchy import two_branches, config_with_tree
        from test_xlsx_reconcile import query as reconcile_query
        from test_xlsx_management_policy import policy_config
        def write(name, value):
            Path(name).write_text(json.dumps(value, default=str), encoding='utf-8')
        left, right = rows_example()
        Workbook.create(snapshot_spec(left))._save_for_delivery('before.xlsx')
        Workbook.create(snapshot_spec(right))._save_for_delivery('after.xlsx')
        write('deposit-query.json', deposit_config())
        write('structure-query.json', structure_config())
        cases = [('xlsx_deposits.py', ['before.xlsx', 'after.xlsx', '--query', 'deposit-query.json'], 'deposit.xlsx'),
                 ('xlsx_deposit_structure.py', ['after.xlsx', '--query', 'structure-query.json'], 'structure.xlsx')]
        left, right = records()
        Workbook.create(customer_spec(left))._save_for_delivery('customers-left.xlsx')
        Workbook.create(customer_spec(right))._save_for_delivery('customers-right.xlsx')
        write('customer-query.json', customer_config())
        cases.append(('xlsx_customers.py', ['customers-left.xlsx', 'customers-right.xlsx', '--query', 'customer-query.json'], 'customers.xlsx'))
        config = config_with_tree()
        config['metrics'] = [m for m in config['metrics'] if m['metric_id'] == 'balance']
        all_facts = []
        for index, period in enumerate(('2025-01', '2025-02', '2025-03')):
            facts = deepcopy(two_branches())
            for row in facts:
                row[0] = period
            facts = [row for row in facts if row[6] == 'balance']
            all_facts.extend(facts)
            name = 'period%d.xlsx' % index
            Workbook.create(spec_for(facts))._save_for_delivery(name)
            write('period%d.json' % index, build(name, 'Facts', config))
        reconciliation = reconcile_query()
        reconciliation['tolerance'] = 0.01
        write('reconcile-query.json', reconciliation)
        cases.append(('xlsx_reconcile.py', ['period0.json', 'period1.json', '--query', 'reconcile-query.json'], 'reconcile.xlsx'))
        Workbook.create(spec_for(all_facts))._save_for_delivery('all-periods.xlsx')
        write('policy-source.json', build('all-periods.xlsx', 'Facts', config))
        write('policy-query.json', policy_config())
        cases.append(('xlsx_management_policy.py', ['policy-source.json', '--query', 'policy-query.json'], 'policy.xlsx'))
        for script, arguments, output in cases:
            with self.subTest(script=script):
                code, result = self.cli(script, *arguments, '--xlsx', output)
                self.assertEqual(code, 0, result)
                self.assert_archived(result, output)

    def test_setup_failure_cleans_all_config_and_manifest_files(self):
        with patch('run_xlsx_task._invoke_entry', side_effect=OSError('synthetic')):
            code,result=self.task()
        self.assertEqual(code,1)
        self.assertEqual(result['task_status'],'failed_cleaned')
        self.assertIsNone(result['manifest'])
        self.assertEqual(list(Path('.').iterdir()), [])

    def test_manifest_delete_failure_keeps_primary_and_receipt(self):
        original=os.unlink
        def refuse(path,*args,**kwargs):
            if str(path).endswith('.cleanup.json'):
                raise PermissionError('injected retirement denial')
            return original(path,*args,**kwargs)
        with patch('run_xlsx_task.os.unlink',side_effect=refuse) as mocked:
            with patch('run_xlsx_task.os.supports_dir_fd',os.supports_dir_fd | {mocked}):
                code,result=self.task()
        self.assertEqual(code,3)
        self.assertTrue(Path('report.xlsx').exists())
        self.assertTrue(Path(result['manifest']).exists())
        self.assertFalse(result['cleanup']['cleanup_complete'])
