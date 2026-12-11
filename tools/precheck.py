"""Run change-driven repository checks without modifying tracked files."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git_changes(root):
    """Read NUL-delimited porcelain records, including both sides of renames."""
    result = subprocess.run(['git', 'status', '--porcelain=v1', '-z', '--untracked-files=all'],
                            cwd=root, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError('git status failed: ' + os.fsdecode(result.stderr).strip())
    records = result.stdout.split(b'\0')
    paths = set()
    index = 0
    while index < len(records) and records[index]:
        record = records[index]
        if len(record) < 4 or record[2:3] != b' ':
            raise ValueError('Invalid git status record')
        status = record[:2]
        paths.add(os.fsdecode(record[3:]).replace(os.sep, '/'))
        index += 1
        if b'R' in status or b'C' in status:
            if index >= len(records) or not records[index]:
                raise ValueError('Incomplete git rename record')
            paths.add(os.fsdecode(records[index]).replace(os.sep, '/'))
            index += 1
    return sorted(paths)


def select_changes(root, paths):
    """Map changed paths to existing Skill directories and existing Python files."""
    skills = set()
    python_files = []
    for name in paths:
        relative = PurePosixPath(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Unsafe git path: ' + name)
        if len(relative.parts) >= 2 and relative.parts[0] == 'skills':
            skill = root / 'skills' / relative.parts[1]
            if (skill / 'SKILL.md').is_file():
                skills.add(relative.parts[1])
        if relative.suffix == '.py' and (root / Path(*relative.parts)).is_file():
            python_files.append(name)
    return sorted(skills), sorted(set(python_files))


def run_command(label, command, root):
    """Capture a check and preserve its actual result and diagnostic output."""
    try:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, errors='replace', check=False)
    except OSError as exc:
        return {'name': label, 'status': 'failed', 'exit_code': None, 'detail': str(exc)}
    return {'name': label, 'status': 'passed' if result.returncode == 0 else 'failed',
            'exit_code': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr}


def lint_files(root, files):
    """Run full Pylint and enforce project E/F and named convention rules."""
    if not files:
        return {'name': 'pylint', 'status': 'skipped', 'reason': 'No changed Python files'}
    runner = [sys.executable, '-I', '-B', '-m', 'pylint']
    probe = run_command('pylint probe', [*runner, '--version'], root)
    if probe['status'] != 'passed':
        if 'No module named pylint' not in probe.get('stderr', ''):
            return {'name': 'pylint', 'status': 'failed', 'reason': 'Pylint probe failed',
                    'stderr': probe.get('stderr', ''), 'exit_code': probe['exit_code']}
        executable = shutil.which('pylint')
        if executable is None:
            return {'name': 'pylint', 'status': 'skipped', 'reason': 'Pylint unavailable for current interpreter and PATH'}
        runner = [executable]
        probe = run_command('pylint probe', [*runner, '--version'], root)
        if probe['status'] != 'passed':
            return {'name': 'pylint', 'status': 'failed', 'reason': 'Pylint executable could not run',
                    'stderr': probe.get('stderr', ''), 'exit_code': probe['exit_code']}
    # Project providers may contain same-named modules. Run each Skill independently.
    groups = {}
    for name in files:
        parts = PurePosixPath(name).parts
        group = '/'.join(parts[:2]) if parts[0] == 'skills' and len(parts) > 2 else parts[0]
        groups.setdefault(group, []).append(name)
    diagnostics = []
    commands = []
    for group, paths in sorted(groups.items()):
        directories = [root / 'tests', root / 'tools']
        if group.startswith('skills/'):
            scripts = root / group / 'scripts'
            directories[:0] = [scripts, scripts / 'test', scripts / '_engine']
        elif group == 'tests':
            directories[:0] = [root / 'skills/et/scripts/test', root / 'skills/et/scripts']
        hook = 'import sys; sys.path[:0] = ' + repr([str(p) for p in directories if p.is_dir()])
        command = [*runner, '--persistent=n', '--max-line-length=200',
                   '--output-format=json', '--score=n', '--init-hook=' + hook, *paths]
        outcome = run_command('pylint', command, root)
        commands.append({'files': paths, 'exit_code': outcome['exit_code']})
        try:
            items = json.loads(outcome.get('stdout', ''))
            if not isinstance(items, list):
                raise ValueError('Expected a diagnostic list')
        except (ValueError, TypeError) as exc:
            return {'name': 'pylint', 'status': 'failed', 'reason': str(exc), 'commands': commands,
                    'stderr': outcome.get('stderr', '')}
        if outcome['exit_code'] is None or outcome['exit_code'] & 96:
            return {'name': 'pylint', 'status': 'failed', 'reason': 'Pylint invocation failed',
                    'commands': commands, 'stderr': outcome.get('stderr', '')}
        if outcome['exit_code'] & 3 and not any(item.get('type') in ('fatal', 'error') for item in items):
            return {'name': 'pylint', 'status': 'failed', 'reason': 'Pylint reported an error without diagnostics',
                    'commands': commands, 'stderr': outcome.get('stderr', '')}
        diagnostics.extend(items)
    required = [item for item in diagnostics if item['message-id'][0] in 'EF'
                or item['message-id'] in ('C0103', 'C0301', 'C0321')]
    return {'name': 'pylint', 'status': 'failed' if required else 'passed',
            'commands': commands, 'required': required, 'diagnostics': len(diagnostics),
            'version': probe['stdout'].strip()}


def main(argv=None):
    """Select changed Skills and run their checks in a predictable order."""
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--skills', nargs='+')
    selection.add_argument('--all', action='store_true')
    parser.add_argument('--with-tests', action='store_true')
    parser.add_argument('--json', action='store_true', help='Write a machine-readable JSON report to stdout')
    args = parser.parse_args(argv)
    try:
        paths = git_changes(ROOT)
        skills, files = select_changes(ROOT, paths)
        if args.all:
            skills = sorted(p.parent.name for p in (ROOT / 'skills').glob('*/SKILL.md'))
        elif args.skills:
            skills = sorted(set(args.skills))
            for name in skills:
                if not name or Path(name).name != name or not (ROOT / 'skills' / name / 'SKILL.md').is_file():
                    raise ValueError('Unknown Skill: ' + name)
        checks = []
        checker = ROOT / 'skills/skill-development-standards/scripts/check_skill.py'
        if skills:
            checks.append(run_command('skill strict', [sys.executable, '-I', '-S', '-B', str(checker),
                                                        *(str(ROOT / 'skills' / name) for name in skills), '--strict'], ROOT))
        else:
            checks.append({'name': 'skill strict', 'status': 'skipped', 'reason': 'No affected Skills'})
        checks.append(run_command('project docs', [sys.executable, '-I', '-S', '-B', str(ROOT / 'tools/check_project_docs.py')], ROOT))
        checks.append(run_command('vendored parity', [sys.executable, '-I', '-S', '-B',
                                                       str(ROOT / 'tools/check_vendored_parity.py'), '--check'], ROOT))
        checks.append(run_command('git diff', ['git', 'diff', '--check'], ROOT))
        checks.append(run_command('git staged diff', ['git', 'diff', '--cached', '--check'], ROOT))
        checks.append(lint_files(ROOT, files))
        if args.with_tests:
            for name in skills:
                directory = ROOT / 'skills' / name / 'scripts/test'
                if directory.is_dir():
                    # TL suites may require installed third-party packages; don't hide them with -S.
                    flags = ['-I', '-B'] if name.startswith('tl-') or name in ('et', 'tll-xlsx') else ['-I', '-S', '-B']
                    checks.append(run_command('tests: ' + name, [sys.executable, *flags, str(ROOT / 'tools/run_skill_tests.py'),
                                                                  str(directory)], ROOT))
                else:
                    checks.append({'name': 'tests: ' + name, 'status': 'skipped', 'reason': 'No test directory'})
        report = {'skills': skills, 'python_files': files, 'checks': checks,
                  'ok': all(item['status'] != 'failed' for item in checks)}
    except (OSError, ValueError, RuntimeError) as exc:
        report = {'skills': [], 'python_files': [], 'checks': [{'name': 'selection', 'status': 'failed', 'reason': str(exc)}], 'ok': False}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print('Affected Skills:', ', '.join(report['skills']) or '(none)')
        print('Changed Python files:', len(report['python_files']))
        for item in report['checks']:
            print(f"{item['status'].upper():7} {item['name']} {item.get('reason', '')}")
            if item['status'] == 'failed':
                print(item.get('detail', '') or item.get('stderr', '') or item.get('stdout', '') or str(item.get('required', '')))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
