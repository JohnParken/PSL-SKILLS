"""Resolve the comparison for the current GitHub push or pull request."""
import os
import re
import subprocess
import sys


def _git(*args, input_data=None):
    return subprocess.run(['git', *args], input=input_data, capture_output=True, check=False)


def _revision(expression):
    result = _git('rev-parse', '--verify', '--quiet', expression)
    return result.stdout.decode('ascii').strip() if not result.returncode else None


def _merge_base(reference):
    result = _git('merge-base', reference, 'HEAD')
    return result.stdout.decode('ascii').strip() if not result.returncode else None


def _empty_tree():
    result = _git('hash-object', '-w', '-t', 'tree', '--stdin', input_data=b'')
    result.check_returncode()
    return result.stdout.decode('ascii').strip()


def _event_commit(sha):
    if not re.fullmatch(r'[a-f0-9]{40}', sha):
        return None
    expression = sha + '^{commit}'
    commit = _revision(expression)
    if not commit:
        _git('fetch', '--no-tags', '--no-write-fetch-head', 'origin', sha)
        commit = _revision(expression)
    return commit


def _head_parents():
    result = _git('cat-file', 'commit', 'HEAD')
    result.check_returncode()
    headers = result.stdout.split(b'\n\n', 1)[0]
    return [line[7:].decode('ascii') for line in headers.splitlines() if line.startswith(b'parent ')]


def select_base(event, before, ref, default_branch):
    """Return (lint scope, whitespace baseline, diagnostic) for the checkout."""
    if event == 'pull_request':
        if re.fullmatch(r'refs/pull/[0-9]+/merge', ref):
            parents = _head_parents()
            if len(parents) >= 2:
                base = _event_commit(parents[0])
                return ('diff', base, 'first parent of the checked-out PR merge') if base else ('all', None, 'PR merge parent unavailable')
        commit = _event_commit(before)
        base = _merge_base(commit) if commit else None
        return ('diff', base, 'PR merge base') if base else ('all', None, 'PR baseline unavailable')

    if event != 'push':
        raise ValueError('Unsupported CI event: ' + event)
    created = before == '0' * 40
    default_ref = 'refs/heads/' + default_branch
    if created and (ref == default_ref or not _head_parents()):
        return 'diff', _empty_tree(), 'first push without an existing branch baseline'
    if not created:
        commit = _event_commit(before)
        if commit:
            return 'diff', commit, 'pre-push commit'

    # On the default branch the post-push remote ref points to HEAD and cannot
    # supply an independent baseline when the previous object is gone.
    remote = 'refs/remotes/origin/' + default_branch
    remote_tip = _revision(remote + '^{commit}') if ref != default_ref and default_branch else None
    if remote_tip:
        base = _merge_base(remote_tip)
        if base:
            if created:
                return 'diff', base, 'new branch merge base with the default branch'
            return 'all', base, 'previous push commit unavailable; using the default branch merge base'
        if created and _git('rev-parse', '--is-shallow-repository').stdout.strip() == b'false':
            return 'diff', _empty_tree(), 'new branch with unrelated history'
    return 'all', None, 'no verifiable whitespace baseline; linting all tracked Python'


def main():
    """Print shell-readable scope and revision, with the reason on stderr."""
    try:
        if _revision('HEAD^{commit}') is None:
            raise ValueError('No checked-out commit')
        scope, base, reason = select_base(*(os.environ.get(key, '') for key in
                                          ('CI_EVENT', 'CI_BEFORE', 'CI_REF', 'CI_DEFAULT_BRANCH')))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'CI baseline selection failed: {exc}', file=sys.stderr)
        return 1
    print(f'CI baseline: {reason}', file=sys.stderr)
    print(scope, base or '-')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
