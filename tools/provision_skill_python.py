"""Attach an explicitly provisioned Python environment to installed stdlib Skills."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


STDLIB_SKILLS = ('dps', 'et', 'ofd', 'pptx', 'wps')


def provision(root, environment, skills):
    """Validate the complete selection before creating any installation links."""
    root = root.resolve(strict=True)
    environment = environment.resolve(strict=True)
    if not root.is_dir() or root == environment or root in environment.parents:
        raise ValueError('Supply an installed Skills directory and a separate provisioned Python environment')
    python = environment / 'bin' / 'python'
    if not python.is_file() or not os.access(python, os.X_OK):
        raise ValueError('The supplied environment has no executable bin/python')

    check = subprocess.run(
        [str(python), '-I', '-S', '-B', '-c',
         'import json, pyexpat, sys; '
         'print(json.dumps([list(sys.version_info[:3]), list(pyexpat.version_info), pyexpat.EXPAT_VERSION]))'],
        capture_output=True, check=True, text=True, timeout=15,
    )
    version, expat_version, expat = json.loads(check.stdout)
    if tuple(version) < (3, 10):
        raise ValueError('Provisioned Python must be at least 3.10')
    if tuple(expat_version) < (2, 6, 0):
        raise ValueError('Provisioned Python must provide Expat 2.6.0 or later')

    entries = {}
    for name in dict.fromkeys(skills):
        if name not in STDLIB_SKILLS:
            raise ValueError(f'Not a supported standard-library Skill: {name}')
        skill, scripts = root / name, root / name / 'scripts'
        entry = skill / 'SKILL.md'
        if skill.is_symlink() or scripts.is_symlink() or entry.is_symlink() or not entry.is_file() or not scripts.is_dir():
            raise ValueError(f'{name}: expected an unpacked Skill and its real scripts directory')
        slot = scripts / '.venv'
        if slot.is_symlink() and slot.resolve() == environment:
            entries[slot] = 'already_provisioned'
        elif slot.exists() or slot.is_symlink():
            raise ValueError(f'{name}: existing interpreter slot differs from the requested environment')
        else:
            entries[slot] = 'linked'

    linked = []
    try:
        for slot, state in entries.items():
            if state == 'linked':
                slot.symlink_to(environment, target_is_directory=True)
                linked.append(slot)
    except OSError:
        for slot in reversed(linked):
            if slot.is_symlink() and slot.readlink() == environment:
                slot.unlink()
        raise

    return {'python': '.'.join(map(str, version)), 'expat': expat,
            'skills': {slot.parent.parent.name: state for slot, state in entries.items()}}


def main():
    """Validate command-line paths and link a supplied Python environment to Skills."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skills-root', type=Path, required=True)
    parser.add_argument('--python-env', type=Path, required=True,
                        help='existing environment directory containing bin/python')
    parser.add_argument('skills', nargs='+', choices=STDLIB_SKILLS)
    args = parser.parse_args()
    try:
        result = provision(args.skills_root, args.python_env, args.skills)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
