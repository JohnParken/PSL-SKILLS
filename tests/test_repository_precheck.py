"""Behavior tests for repository precheck and concurrent suite reporting."""
import ast
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PRECHECK = load('repository_precheck', ROOT / 'tools/precheck.py')
RUNNER = load('all_suite_runner', ROOT / 'tools/run_all_tests.py')


class PrecheckTests(unittest.TestCase):
    def test_lint_only_rejects_ignored_or_empty_scopes_before_selection(self):
        """Never turn an unsupported scope into a successful empty lint run."""
        for flags in (['--all'], ['--skills', 'tl-pptx'], ['--with-tests'], ['--all-python', '--skills', 'et'],
                      ['--diff-base', 'HEAD', '--all'], ['--diff-base', '  ']):
            with self.subTest(flags=flags), patch.object(PRECHECK, 'git_changes') as changed, \
                    patch.object(PRECHECK, 'git_python_files') as tracked, contextlib.redirect_stderr(io.StringIO()) as errors, \
                    self.assertRaises(SystemExit) as caught:
                PRECHECK.main(['--lint-only', *flags])
            self.assertEqual(caught.exception.code, 2)
            self.assertIn(flags[-1] if flags[-1].startswith('--') else flags[0], errors.getvalue())
            changed.assert_not_called()
            tracked.assert_not_called()

    def test_all_python_lints_tracked_sources_even_in_clean_worktree(self):
        """Select all tracked Python files independently of the local change list."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            (root / 'tracked.py').write_text('VALUE = 1\n', encoding='utf-8')
            subprocess.run(['git', 'add', 'tracked.py'], cwd=root, check=True)
            with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                    patch.object(PRECHECK, 'lint_files', return_value={'status': 'passed'}) as lint, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PRECHECK.main(['--lint-only', '--all-python', '--required-only', '--json']), 0)
            lint.assert_called_once_with(root, ['tracked.py'], required_only=True)

    def test_git_status_rename_untracked_and_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', 'config', 'status.renames', 'true'], cwd=root, check=True)
            skill = root / 'skills' / 'demo'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('fixture', encoding='utf-8')
            (skill / 'old.py').write_text('x = 1\n', encoding='utf-8')
            deleted = skill / 'deleted.py'
            deleted.write_text('y = 3\n', encoding='utf-8')
            subprocess.run(['git', 'add', '.'], cwd=root, check=True)
            (skill / 'old.py').rename(skill / 'new.py')
            deleted.unlink()
            subprocess.run(['git', 'add', '-N', 'skills/demo/new.py'], cwd=root, check=True)
            (root / 'new file.py').write_text('x = 2\n', encoding='utf-8')
            paths = PRECHECK.git_changes(root)
            skills, files = PRECHECK.select_changes(root, paths)
            self.assertEqual(skills, ['demo'])
            self.assertEqual(files, ['new file.py', 'skills/demo/new.py'])
            self.assertIn('skills/demo/old.py', paths)
        self.assertIn('skills/demo/deleted.py', paths)

    def test_failed_check_is_nonzero_and_skips_do_not_pass_as_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                    patch.object(PRECHECK, 'lint_files', return_value={'name': 'pylint', 'status': 'skipped'}), \
                    patch.object(PRECHECK, 'run_command', side_effect=[
                        {'name': 'project docs', 'status': 'failed', 'exit_code': 1},
                        {'name': 'vendored parity', 'status': 'passed', 'exit_code': 0},
                        {'name': 'git diff', 'status': 'passed', 'exit_code': 0},
                        {'name': 'git staged diff', 'status': 'passed', 'exit_code': 0}]), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                code = PRECHECK.main(['--json'])
            report = json.loads(output.getvalue())
            self.assertEqual(code, 1)
            self.assertFalse(report['ok'])
            self.assertEqual(report['checks'][-1]['status'], 'skipped')

    def test_vendored_parity_report_and_exit_code(self):
        """Propagate parity failures and record the isolated command in the report."""
        def fake_run_for(calls, parity_exit_code):
            def fake_run(label, command, _root):
                calls.append((label, command))
                code = parity_exit_code if label == 'vendored parity' else 0
                return {'name': label, 'status': 'failed' if code else 'passed', 'exit_code': code}
            return fake_run

        for exit_code in (0, 1):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                commands = []
                with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                        patch.object(PRECHECK, 'run_command', side_effect=fake_run_for(commands, exit_code)), \
                        patch.object(PRECHECK, 'lint_files', return_value={'name': 'pylint', 'status': 'skipped'}), \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(PRECHECK.main(['--json']), exit_code)
                report = json.loads(output.getvalue())
                parity = next(check for check in report['checks'] if check['name'] == 'vendored parity')
                self.assertEqual(parity['exit_code'], exit_code)
                self.assertEqual(parity['status'], 'failed' if exit_code else 'passed')
                self.assertEqual(report['ok'], exit_code == 0)
                self.assertEqual([item[0] for item in commands[:2]], ['project docs', 'vendored parity'])
                self.assertEqual(commands[1][1], [PRECHECK.sys.executable, '-I', '-S', '-B',
                                                   str(root / 'tools/check_vendored_parity.py'), '--check'])

    def test_invalid_explicit_skill_fails(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(PRECHECK, 'ROOT', Path(directory)), \
                patch.object(PRECHECK, 'git_changes', return_value=[]), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(PRECHECK.main(['--skills', '../invalid', '--json']), 1)
        self.assertEqual(json.loads(output.getvalue())['checks'][0]['status'], 'failed')

    def test_lint_hook_adds_nested_python_directories_and_skips_excluded_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            scripts = root / 'skills/demo/scripts'
            nested = scripts / 'helpers/nested'
            outside = Path(directory) / 'outside'
            for folder in (nested, scripts / '.hidden/modules', scripts / '__pycache__/modules', outside):
                folder.mkdir(parents=True)
                (folder / 'module.py').write_text('value = 1\n', encoding='utf-8')
            (scripts / 'test').symlink_to(outside, target_is_directory=True)
            (scripts / 'helpers/linked').symlink_to(outside, target_is_directory=True)

            changed = (nested / 'module.py').relative_to(root).as_posix()
            probe = {'status': 'passed', 'stdout': 'pylint fixture'}
            lint = {'exit_code': 0, 'stdout': '[]'}
            with patch.object(PRECHECK, 'run_command', side_effect=[probe, lint]) as run:
                self.assertEqual(PRECHECK.lint_files(root, [changed])['status'], 'passed')

            command = run.call_args.args[1]
            hook = next(argument for argument in command if argument.startswith('--init-hook='))
            self.assertEqual(ast.literal_eval(hook.split(' = ', 1)[1]), [str(scripts), str(nested)])

    def test_test_lint_isolates_same_named_providers(self):
        """Do not resolve WPS readers against ET or hide missing XLSX imports."""
        expected = {
            ('tests/test_read_view_budget.py',): ['et/scripts/test', 'et/scripts'],
            ('tests/test_et_xlsx_workflow_handoff.py',): ['et/scripts/test', 'et/scripts', 'tll-xlsx/scripts'],
            ('tests/probes/wps_read_quality_profile.py', 'tests/benchmark_read_view_cost.py', 'tests/test_read_view_budget.py'):
                ['wps/scripts/test', 'wps/scripts'],
            ('tests/benchmark_large_workbooks.py',): ['tll-xlsx/scripts'],
        }
        files = ['tests/probes/wps_read_quality_profile.py', 'tests/benchmark_large_workbooks.py',
                 'tests/test_et_xlsx_workflow_handoff.py', 'tests/benchmark_read_view_cost.py',
                 'tests/test_read_view_budget.py']
        probe = {'status': 'passed', 'stdout': 'pylint fixture'}
        lint = {'exit_code': 0, 'stdout': '[]'}
        with patch.object(PRECHECK, 'run_command', side_effect=[probe] + [lint] * len(expected)) as run:
            result = PRECHECK.lint_files(ROOT, files)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(len(result['commands']), len(expected))
        observed = {}
        for call in run.call_args_list[1:]:
            argv = call.args[1]
            hook = next(arg for arg in argv if arg.startswith('--init-hook='))
            paths = ast.literal_eval(hook.split(' = ', 1)[1])
            group_files = tuple(arg for arg in argv if arg in files)
            observed[group_files] = paths
        self.assertEqual(set(observed), set(expected))
        for group_files, providers in expected.items():
            self.assertEqual(observed[group_files], [str(ROOT / 'skills' / path) for path in providers]
                             + [str(ROOT / 'tests'), str(ROOT / 'tools')]
                             + ([str(ROOT / 'tests/probes')] if any(f.startswith('tests/probes/') for f in group_files) else []))

    def test_lint_deduplicates_provider_diagnostics(self):
        """Keep both runs and distinct messages, counting shared findings only once."""
        shared = {'path': 'tests/test_read_view_budget.py', 'line': 1, 'column': 0,
                  'message-id': 'E0401', 'message': 'shared', 'type': 'error'}
        distinct = dict(shared, message='distinct')
        probe = {'status': 'passed', 'stdout': 'pylint fixture'}
        runs = [{'exit_code': 2, 'stdout': json.dumps(items)}
                for items in ([shared], [shared, distinct])]
        with patch.object(PRECHECK, 'run_command', side_effect=[probe] + runs):
            result = PRECHECK.lint_files(ROOT, ['tests/test_read_view_budget.py'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['required'], [shared, distinct])
        self.assertEqual(result['diagnostics'], 2)
        self.assertEqual([item['exit_code'] for item in result['commands']], [2, 2])

    def test_test_lint_rejects_linked_provider(self):
        """Never put an external directory into the test lint import path."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            (root / 'skills').mkdir(parents=True)
            (root / 'skills/wps').symlink_to(directory, target_is_directory=True)
            with patch.object(PRECHECK, 'run_command', return_value={'status': 'passed'}), self.assertRaisesRegex(ValueError, 'Linked'):
                PRECHECK.lint_files(root, ['tests/probes/wps_read_quality_profile.py'])

    def test_lint_missing_is_incomplete_but_broken_probe_fails(self):
        missing = {'status': 'failed', 'exit_code': 1, 'stderr': 'No module named pylint'}
        broken = {'status': 'failed', 'exit_code': 1, 'stderr': 'Pylint crashed'}
        with patch.object(PRECHECK, 'run_command', return_value=missing), patch.object(PRECHECK.shutil, 'which', return_value=None):
            self.assertEqual(PRECHECK.lint_files(ROOT, ['example.py'])['status'], 'incomplete')
        with patch.object(PRECHECK, 'run_command', return_value=broken):
            self.assertEqual(PRECHECK.lint_files(ROOT, ['example.py'])['status'], 'failed')

    def test_required_lint_cannot_be_skipped_even_with_valid_syntax(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'example.py'
            for code, syntax_status in (('VALUE = 1\n', 'passed'), ('if (\n', 'failed')):
                source.write_text(code, encoding='utf-8')

                def simulate_checks(name, _command, _root):
                    if name == 'pylint probe':
                        return {'status': 'failed', 'exit_code': 1, 'stderr': 'No module named pylint'}
                    return {'name': name, 'status': 'passed', 'exit_code': 0}

                with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[source.name]), \
                        patch.object(PRECHECK, 'run_command', side_effect=simulate_checks), \
                        patch.object(PRECHECK.shutil, 'which', return_value=None), contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(PRECHECK.main(['--json']), 1)
                report = json.loads(output.getvalue())
                self.assertFalse(report['ok'])
                checks = {item['name']: item for item in report['checks']}
                self.assertEqual(checks['python syntax']['status'], syntax_status)
                self.assertEqual(checks['pylint']['status'], 'incomplete')
                if syntax_status == 'failed':
                    self.assertIn('example.py', checks['python syntax']['detail'])

    def test_linked_skill_is_rejected_in_every_selection_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            (root / 'skills').mkdir(parents=True)
            external = Path(directory) / 'outside'
            external.mkdir()
            (external / 'SKILL.md').write_text('fixture', encoding='utf-8')
            (root / 'skills/external').symlink_to(external, target_is_directory=True)
            for selection, changed in ((['--skills', 'external'], []), (['--all'], []), ([], ['skills/external'])):
                with self.subTest(selection=selection), patch.object(PRECHECK, 'ROOT', root), \
                        patch.object(PRECHECK, 'git_changes', return_value=changed), patch.object(PRECHECK, 'run_command') as run, \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(PRECHECK.main(['--json', '--with-tests', *selection]), 1)
                run.assert_not_called()
                self.assertIn('Linked repository path', json.loads(output.getvalue())['checks'][0]['reason'])

    def test_linked_test_directory_is_rejected_before_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'repo'
            skill = root / 'skills/demo'
            (skill / 'scripts').mkdir(parents=True)
            (skill / 'SKILL.md').write_text('fixture', encoding='utf-8')
            (skill / 'scripts/test').symlink_to(Path(directory), target_is_directory=True)
            with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                    patch.object(PRECHECK, 'run_command') as run, contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(PRECHECK.main(['--skills', 'demo', '--with-tests', '--json']), 1)
            run.assert_not_called()
            self.assertIn('skills/demo/scripts/test', json.loads(output.getvalue())['checks'][0]['reason'])

    def test_explicit_skill_with_tests_invokes_strict_and_isolated_suite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / 'skills/demo'
            (skill / 'scripts/test').mkdir(parents=True)
            (skill / 'SKILL.md').write_text('fixture', encoding='utf-8')
            commands = []

            def fake_run(label, command, _root):
                commands.append((label, command))
                return {'name': label, 'status': 'passed', 'exit_code': 0}

            with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                    patch.object(PRECHECK, 'run_command', side_effect=fake_run), \
                    patch.object(PRECHECK, 'lint_files', return_value={'name': 'pylint', 'status': 'skipped'}), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(PRECHECK.main(['--skills', 'demo', '--with-tests', '--json']), 0)
            self.assertEqual(json.loads(output.getvalue())['skills'], ['demo'])
            self.assertIn('--strict', commands[0][1])
            self.assertEqual(commands[-1][0], 'tests: demo')
            self.assertEqual(commands[-1][1][1:4], ['-I', '-S', '-B'])

    def test_ds_store_strict_failure_adds_hint_without_relaxing_status(self):
        """Attach a macOS .DS_Store cleanup hint without downgrading strict failure."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / 'skills/demo'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('fixture', encoding='utf-8')

            def fake_run(label, _command, _root):
                if label == 'skill strict':
                    return {'name': label, 'status': 'failed', 'exit_code': 1,
                            'stdout': 'ERROR skills/demo:.DS_Store: [file-name] invalid\n', 'stderr': ''}
                return {'name': label, 'status': 'passed', 'exit_code': 0}

            with patch.object(PRECHECK, 'ROOT', root), patch.object(PRECHECK, 'git_changes', return_value=[]), \
                    patch.object(PRECHECK, 'run_command', side_effect=fake_run), \
                    patch.object(PRECHECK, 'lint_files', return_value={'name': 'pylint', 'status': 'skipped'}), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(PRECHECK.main(['--skills', 'demo', '--json']), 1)
            report = json.loads(output.getvalue())
            self.assertFalse(report['ok'])
            self.assertEqual(report['checks'][0]['status'], 'failed')
            self.assertIn('.DS_Store', report['checks'][0]['hint'])

    def test_lint_only_required_only_uses_git_scope_and_skips_other_checks(self):
        """Run only syntax and required-only Pylint when invoked with --lint-only."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = root / 'tools/sample.py'
            sample.parent.mkdir(parents=True)
            sample.write_text('VALUE = 1\n', encoding='utf-8')
            probe = {'status': 'passed', 'stdout': 'pylint 4.0.4'}
            lint = {'exit_code': 0, 'stdout': '[]'}
            with patch.object(PRECHECK, 'ROOT', root), \
                    patch.object(PRECHECK, 'git_python_files', return_value=['tools/sample.py']) as selector, \
                    patch.object(PRECHECK, 'run_command', side_effect=[probe, lint]) as run, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                code = PRECHECK.main(['--lint-only', '--diff-base', 'HEAD~1', '--required-only', '--json'])
            self.assertEqual(code, 0)
            selector.assert_called_once_with(root, diff_base='HEAD~1')
            report = json.loads(output.getvalue())
            self.assertTrue(report['ok'])
            self.assertEqual([item['name'] for item in report['checks']], ['python syntax', 'pylint'])
            command = run.call_args.args[1]
            self.assertIn('--disable=all', command)
            self.assertIn('--enable=E,F,C0103,C0301,C0321', command)


class ParallelRunnerTests(unittest.TestCase):
    PASSING_TEST = 'import unittest\nclass Example(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n'

    def test_required_tl_directories_cannot_disappear_behind_passing_handoffs(self):
        """Run real fixture tests and require explicit failures for missing Skill suites."""
        declared = set(RUNNER.TL_REQUIREMENTS)
        handoffs = {'tests/et-xlsx-handoff', 'tests/compute-document-handoff', 'tests/model-driven-delivery'}
        for missing in ({'skills/tl-pdf/scripts/test'}, declared):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'tools').mkdir()
                (root / 'tools/run_skill_tests.py').write_bytes((ROOT / 'tools/run_skill_tests.py').read_bytes())
                (root / 'tests/pptx').mkdir(parents=True)
                for filename in (*RUNNER.HANDOFF_TESTS, RUNNER.MODEL_DELIVERY_TEST, 'test_example.py'):
                    (root / 'tests' / filename).write_text(self.PASSING_TEST, encoding='utf-8')
                for path in (declared - missing) | {'tools/artifact_lifecycle/scripts/test', 'tests/pptx'}:
                    (root / path).mkdir(parents=True, exist_ok=True)
                    (root / path / 'test_example.py').write_text(self.PASSING_TEST, encoding='utf-8')
                for jobs in ('1', '4'):
                    for flags in (['--layer', 'tl'], ['--include-tl']):
                        with self.subTest(missing=missing, jobs=jobs, flags=flags), patch.object(RUNNER, 'ROOT', root), \
                                patch.dict(RUNNER.os.environ, TLL_XLSX_TEST_PYTHON=RUNNER.sys.executable), \
                                patch.object(RUNNER, '_has_modules', return_value=True), patch.object(RUNNER, '_has_xlsx_runtime', return_value=True), \
                                contextlib.redirect_stdout(io.StringIO()) as output:
                            self.assertEqual(RUNNER.main([*flags, '--jobs', jobs]), 1)
                            report = json.loads(output.getvalue().splitlines()[-1])
                            self.assertFalse(report['ok'])
                            suites = {s['suite']: s for s in report['suites'] if s['layer'] == 'tl'}
                            self.assertEqual(set(suites), declared | handoffs)
                            for name, item in suites.items():
                                if name in missing:
                                    self.assertEqual(item['status'], 'failed')
                                    self.assertIn(name, item['reason'])
                                    self.assertEqual(item['tests_executed'], 0)
                                else:
                                    self.assertEqual(item['status'], 'passed')
                                    self.assertEqual(item['tests_executed'], 1)

    def test_parallel_reports_remain_in_serial_plan_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('a', 'b', 'c'):
                (root / 'skills' / name / 'scripts/test').mkdir(parents=True)
            (root / 'tools/artifact_lifecycle/scripts/test').mkdir(parents=True)
            (root / 'tests/pptx').mkdir(parents=True)
            lock = threading.Lock()
            parallel_started = threading.Event()
            active = []
            maximum = []

            def fake_run(_python, _isolated, directory, **kwargs):
                name = kwargs.get('suite_name') or directory.relative_to(root).as_posix()
                if kwargs.get('quiet', False):
                    with lock:
                        active.append(name)
                        maximum.append(len(active))
                        if len(active) >= 3:
                            parallel_started.set()
                    parallel_started.wait(2)
                if '/a/' in name:
                    time.sleep(0.05)
                if kwargs.get('quiet', False):
                    with lock:
                        active.remove(name)
                item = {'suite': name, 'layer': kwargs.get('layer', 'stdlib'), 'status': 'passed',
                        'exit_code': 0, 'tests': 1, 'tests_run': 1, 'tests_executed': 1,
                        'skipped': 0, 'seconds': 0.0}
                if not kwargs.get('quiet', False):
                    print(json.dumps(item))
                return item

            results = []
            for jobs in (1, 4):
                with patch.object(RUNNER, 'ROOT', root), patch.object(RUNNER, '_run_suite', side_effect=fake_run), \
                        patch.object(RUNNER, '_has_xlsx_runtime', return_value=False), contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(RUNNER.main(['--jobs', str(jobs)]), 0)
                results.append(json.loads(output.getvalue().splitlines()[-1]))
            self.assertEqual(results[0]['suites'], results[1]['suites'])
            self.assertTrue(results[1]['ok'])
            self.assertGreaterEqual(max(maximum), 3)
            self.assertEqual([x['suite'] for x in results[1]['suites'][:3]],
                             ['skills/a/scripts/test', 'skills/b/scripts/test', 'skills/c/scripts/test'])

    def test_rejects_zero_jobs(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            RUNNER.main(['--jobs', '0'])
        self.assertEqual(raised.exception.code, 2)

    def test_include_runtime_rejects_interpreter_inside_repo(self):
        """Fail fast when --include-runtime uses an interpreter inside the repo root."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inside_python = root / '.uv-python/bin/python'
            inside_python.parent.mkdir(parents=True)
            inside_python.write_text('', encoding='utf-8')
            stderr = io.StringIO()
            with patch.object(RUNNER, 'ROOT', root), contextlib.redirect_stderr(stderr):
                code = RUNNER.main(['--include-runtime', '--tl-python', str(inside_python)])
            self.assertEqual(code, 2)
            self.assertIn('inside the repository', stderr.getvalue())

    def test_runtime_rejects_symlinked_venv_and_xlsx_override(self):
        """The venv owns its Python entry even if its final executable is external."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / 'repo'
            entry = root / '.venv/bin/python'
            entry.parent.mkdir(parents=True)
            entry.symlink_to(sys.executable)
            alias = root.parent / 'alias'
            alias.symlink_to(entry.parent, target_is_directory=True)
            for interpreter, override in ((entry, ''), (alias / 'python', ''), (sys.executable, str(entry))):
                with self.subTest(interpreter=interpreter), patch.object(RUNNER, 'ROOT', root), \
                        patch.dict(os.environ, TLL_XLSX_TEST_PYTHON=override), patch.object(RUNNER, '_run_suite') as run, \
                        contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(RUNNER.main(['--layer', 'runtime', '--tl-python', str(interpreter)]), 2)
                    self.assertIn('inside the repository', errors.getvalue())
                    run.assert_not_called()

    def test_runtime_checks_external_interpreter_active_prefix_and_import_paths(self):
        """Include the active environment when a launcher lives outside the checkout."""
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, TLL_XLSX_TEST_PYTHON=''):
            root = Path(directory).resolve()
            (root / 'tools').mkdir()
            (root / 'tools/run_skill_tests.py').write_bytes((ROOT / 'tools/run_skill_tests.py').read_bytes())
            (root / 'tests').mkdir()
            for filename in RUNNER.RUNTIME_TESTS:
                (root / 'tests' / filename).write_text(self.PASSING_TEST, encoding='utf-8')
            with patch.object(RUNNER, 'ROOT', root), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(RUNNER.main(['--layer', 'runtime']), 0)
            inside = root / 'env'
            for paths in ([sys.executable, str(inside)], [sys.executable, sys.prefix, str(inside)]):
                result = subprocess.CompletedProcess([], 0, stdout=json.dumps(paths))
                with patch.object(RUNNER, 'ROOT', root), patch.object(RUNNER.subprocess, 'run', return_value=result), \
                        contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(RUNNER.main(['--layer', 'runtime']), 2)
                    self.assertIn(str(inside), errors.getvalue())

    def test_runtime_probe_failure_stops_before_suites(self):
        """An unavailable interpreter cannot be treated as verified external."""
        with tempfile.TemporaryDirectory() as directory, patch.object(RUNNER, '_run_suite') as run, \
                contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as caught:
            RUNNER.main(['--layer', 'runtime', '--tl-python', str(Path(directory) / 'missing')])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('cannot verify runtime interpreter', errors.getvalue())
        run.assert_not_called()

    def test_rejects_python_below_3_10(self):
        """Exit cleanly with code 2 when invoked with Python older than 3.10."""
        stderr = io.StringIO()
        with patch.object(RUNNER.sys, 'version_info', (3, 9, 6)), contextlib.redirect_stderr(stderr):
            code = RUNNER.main([])
        self.assertEqual(code, 2)
        self.assertIn('requires Python >=3.10', stderr.getvalue())

    def test_layer_selection_isolates_stdlib_and_tl_suites(self):
        """Select only stdlib or TL suites when --layer is specified."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'skills/wps/scripts/test').mkdir(parents=True)
            (root / 'skills/et/scripts/test').mkdir(parents=True)
            (root / 'tools/artifact_lifecycle/scripts/test').mkdir(parents=True)
            (root / 'tests/pptx').mkdir(parents=True)

            def fake_run(_python, _isolated, suite_dir, **kwargs):
                name = kwargs.get('suite_name') or suite_dir.relative_to(root).as_posix()
                item = {'suite': name, 'layer': kwargs.get('layer', 'stdlib'), 'status': 'passed',
                        'exit_code': 0, 'tests': 1, 'tests_run': 1, 'tests_executed': 1,
                        'skipped': 0, 'seconds': 0.0}
                print(json.dumps(item))
                return item

            with patch.object(RUNNER, 'ROOT', root), patch.object(RUNNER, '_run_suite', side_effect=fake_run), \
                    contextlib.redirect_stdout(io.StringIO()) as stdlib_out:
                self.assertEqual(RUNNER.main(['--layer', 'stdlib']), 0)
            stdlib_report = json.loads(stdlib_out.getvalue().splitlines()[-1])
            self.assertEqual({item['layer'] for item in stdlib_report['suites']}, {'stdlib'})

            with patch.object(RUNNER, 'ROOT', root), patch.object(RUNNER, '_run_suite', side_effect=fake_run), \
                    patch.object(RUNNER, '_has_xlsx_runtime', return_value=False), \
                    patch.object(RUNNER, '_has_modules', return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()) as tl_out:
                self.assertEqual(RUNNER.main(['--layer', 'tl']), 1)
            tl_report = json.loads(tl_out.getvalue().splitlines()[-1])
            self.assertEqual({item['layer'] for item in tl_report['suites']}, {'tl'})
            self.assertEqual(tl_report['not_run'], [])


if __name__ == '__main__':
    unittest.main()
