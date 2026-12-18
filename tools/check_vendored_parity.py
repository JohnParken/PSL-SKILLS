#!/usr/bin/env python3
"""Check or explicitly refresh the repository's whole-file runtime copies."""

import argparse
import ast
from contextlib import ExitStack, contextmanager
import ctypes
from dataclasses import dataclass
import errno
from difflib import unified_diff
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from typing import Optional


ROOT = Path(__file__).resolve().parents[1]
LIFECYCLE = Path('tools/artifact_lifecycle')
ARCHIVE_FILES = ('archive_diagnostics.py', 'archive_delivery.py', 'artifact_files.py', 'output_location.py', 'router_config.py')
CLEANUP_FILES = ('cleanup_task.py', 'controlled_cleanup.py')
LIFECYCLE_PACKAGES = ('tll-xlsx/scripts/_artifact_runtime', 'wps/scripts/_wps_artifact_runtime')
WRAPPERS = {Path('skills') / skill / 'scripts/archive_delivery.py' for skill in ('tll-xlsx', 'wps')}
CLI_WITHOUT_DESCRIPTION = {'archive_delivery.py', 'cleanup_task.py'}
PARSER_CALL = b'argparse.ArgumentParser(description=__doc__)'
COMPUTE_FILES = ('tabular_compute.py', 'tabular_compute_query.py', 'tabular_compute_result.py', 'tabular_quality.py',
                 'tabular_probe.py', 'tabular_preview.py', 'tabular_regions.py', 'tabular_batch.py',
                 'tabular_criteria.py', 'tabular_controls.py', 'tabular_keyindex.py', 'tabular_ledger.py',
                 'tabular_formula.py', 'tabular_xml_isolation.py', 'tabular_units.py',
                 'tabular_business.py',
                 'tabular_period.py',
                 'tabular_context.py',
                 'tabular_drawing.py',
                 'tabular_guidance.py',
                 'tabular_sumrefs.py', 'tabular_package.py', 'tabular_cell_values.py', 'tabular_sheet_rows.py', 'tabular_stream.py',
                 'tabular_store.py', 'tabular_joins.py', 'tabular_bulk.py', 'tabular_pages.py', 'tabular_diff_index.py', 'tabular_differences.py')
RESULT_INPUT = 'tabular_result_input.py'
DIFF_LINES = 36


@dataclass(frozen=True)
class Copy:
    """Repository-relative paths and the target's documented packaging rule."""

    source: Path
    target: Path
    packaged: bool = False


@dataclass(frozen=True)
class Drift:
    """A target snapshot and the bytes it should contain."""

    copy: Copy
    actual: Optional[bytes]
    expected: bytes
    info: Optional[os.stat_result]


@dataclass
class PreparedCopy:
    """A candidate held in its verified target directory until publication."""

    item: Drift
    parent: int
    name: str
    candidate: os.stat_result
    retain: bool = False
    cleanup_info: Optional[os.stat_result] = None


def _require_directory(path):
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError(f'Expected a real directory: {path}')


def _regular_file(root, relative, *, allow_missing=False):
    """Check each path component before reading or replacing a tracked file."""
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError(f'Invalid repository path: {relative}')
    directory = root
    for name in relative.parts[:-1]:
        directory /= name
        _require_directory(directory)
    path = root / relative
    try:
        info = path.lstat()
    except FileNotFoundError:
        if allow_missing:
            return path, None
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f'Expected a regular file with a single link: {relative}')
    return path, info


def declared_copies(root):
    """Inventory maintained copies using the lifecycle baseline's file declaration."""
    inventory_path, _ = _regular_file(root, LIFECYCLE / 'upstream.json')
    inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
    lifecycle_names = tuple(item['file'] for item in inventory['files'] if item['mode'] == 'exact')
    if set(lifecycle_names) != set(ARCHIVE_FILES + CLEANUP_FILES) or len(inventory['files']) != len(ARCHIVE_FILES + CLEANUP_FILES):
        raise ValueError('Unexpected lifecycle inventory in tools/artifact_lifecycle/upstream.json; review copy declarations')
    source = LIFECYCLE / 'scripts'
    skills = Path('skills')
    copies = [Copy(source / name, skills / skill / 'scripts' / name)
              for skill in ('et', 'pptx', 'tl-docx') for name in ARCHIVE_FILES]
    copies.extend(Copy(source / name, skills / 'tl-pptx/scripts' / name) for name in (*lifecycle_names, 'lifecycle.py'))
    copies.extend(Copy(source / name, skills / package / name, packaged=True)
                  for package in LIFECYCLE_PACKAGES for name in lifecycle_names)
    copies.append(Copy(source / 'controlled_cleanup.py', skills / 'et/scripts/controlled_cleanup.py', packaged=True))
    copies.extend(Copy(skills / 'tll-xlsx/scripts' / name, skills / 'et/scripts' / name) for name in COMPUTE_FILES)
    copies.extend(Copy(skills / 'tll-xlsx/scripts' / RESULT_INPUT, skills / skill / 'scripts' / RESULT_INPUT)
                  for skill in ('et', 'tl-docx', 'wps'))
    copies.append(Copy(skills / 'pptx/scripts/pptx_ai_notice.py', skills / 'tl-pptx/scripts/pptx_ai_notice.py'))
    return tuple(sorted(copies, key=lambda copy: copy.target.as_posix()))


def _raise_scan_error(error):
    raise error


def _reject_unknown_copies(root, copies):
    """Catch new copies of managed modules without taking ownership of other files."""
    known_paths = {copy.source for copy in copies} | {copy.target for copy in copies} | WRAPPERS
    names = {path.name for path in known_paths}
    unknown = []
    skills = root / 'skills'
    _require_directory(skills)
    for skill in sorted(skills.iterdir()):
        scripts = skill / 'scripts'
        if skill.name.startswith('.') or not stat.S_ISDIR(skill.lstat().st_mode):
            continue
        try:
            _require_directory(scripts)
        except FileNotFoundError:
            continue
        for directory, dirs, files in os.walk(scripts, onerror=_raise_scan_error):
            dirs[:] = sorted(name for name in dirs if not name.startswith('.') and name not in ('test', 'tests', '__pycache__'))
            for name in files:
                relative = (Path(directory) / name).relative_to(root)
                if (name in names or (name.startswith('tabular_compute') and name.endswith('.py'))) and relative not in known_paths:
                    unknown.append(relative.as_posix())
    if unknown:
        raise ValueError('Unknown vendored path(s): ' + ', '.join(sorted(unknown)))


def _package_imports(tree, lines, source):
    siblings = {Path(name).stem for name in ARCHIVE_FILES + CLEANUP_FILES}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(alias.name.split('.')[0] in siblings for alias in node.names):
            raise ValueError(f'Use a from-import for the package sibling in {source}:{node.lineno}')
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in siblings:
            index = node.lineno - 1
            offset = node.col_offset
            pattern = rb'from[ \t]+' + node.module.encode('ascii') + rb'\b'
            match = re.match(pattern, lines[index][offset:])
            if match is None:
                raise ValueError(f'Unsupported sibling import layout in {source}:{node.lineno}')
            position = offset + match.end() - len(node.module)
            lines[index] = lines[index][:position] + b'.' + lines[index][position:]


def _package_parser(tree, lines, source):
    matches = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.lineno == node.end_lineno:
            line = lines[node.lineno - 1]
            if line[node.col_offset:node.end_col_offset] == PARSER_CALL:
                matches.append(node)
    if len(matches) != 1:
        raise ValueError(f'Expected one recorded argparse description in {source}')
    node = matches[0]
    line = lines[node.lineno - 1]
    lines[node.lineno - 1] = line[:node.col_offset] + b'argparse.ArgumentParser()' + line[node.end_col_offset:]


def _package_variant(data, source):
    """Produce the documented package layout without tolerating target-side edits."""
    tree = ast.parse(data.decode('utf-8'), filename=source.as_posix())
    if ast.get_docstring(tree, clean=False) is None:
        raise ValueError(f'Expected a module docstring in {source}')
    lines = data.splitlines(keepends=True)
    if source.name in CLI_WITHOUT_DESCRIPTION:
        _package_parser(tree, lines, source)
    _package_imports(tree, lines, source)
    has_future = any(isinstance(node, ast.ImportFrom) and node.module == '__future__'
                     and any(name.name == 'annotations' for name in node.names) for node in tree.body)
    if not has_future:
        end = tree.body[0].end_lineno
        line = lines[end - 1]
        newline = line[len(line.rstrip(b'\r\n')):]
        if not newline:
            newline = b'\n'
            lines[end - 1] += newline
        lines.insert(end, b'from __future__ import annotations' + newline)
    return b''.join(lines)


def _target_state(root, relative):
    path, info = _regular_file(root, relative, allow_missing=True)
    return (path.read_bytes(), info) if info is not None else (None, None)


def _find_drift(root, copies, root_fd=None):
    expected = {}
    sources = {}
    drift = []
    for copy in copies:
        key = (copy.source, copy.packaged)
        if key not in expected:
            if copy.source not in sources:
                if root_fd is None:
                    path, _ = _regular_file(root, copy.source)
                    sources[copy.source] = path.read_bytes()
                else:
                    sources[copy.source], _ = _read_relative(root_fd, copy.source)
            data = sources[copy.source]
            expected[key] = _package_variant(data, copy.source) if copy.packaged else data
        if root_fd is None:
            actual, info = _target_state(root, copy.target)
        else:
            actual, info = _read_relative(root_fd, copy.target, allow_missing=True)
        if actual != expected[key]:
            drift.append(Drift(copy, actual, expected[key], info))
    return drift


def _report_drift(item):
    relative = item.copy.target.as_posix()
    source = item.copy.source.as_posix()
    if item.actual is None:
        print(f'MISSING {relative} (source: {source})')
        return
    actual_hash = hashlib.sha256(item.actual).hexdigest()[:12]
    expected_hash = hashlib.sha256(item.expected).hexdigest()[:12]
    print(f'DRIFT {relative} ({actual_hash} != {expected_hash})')
    before = item.actual.decode('utf-8', errors='backslashreplace')
    after = item.expected.decode('utf-8', errors='backslashreplace')
    lines = unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                         fromfile=relative, tofile=f'{relative} (expected from {source})', n=2)
    for line in islice(lines, DIFF_LINES):
        print(line.rstrip('\n'))
    if next(lines, None) is not None:
        print(f'... diff truncated after {DIFF_LINES} lines ...')


@contextmanager
def _open_parent(root_fd, relative):
    parent = os.dup(root_fd)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        yield parent
    finally:
        os.close(parent)


def _read_entry(parent, name, *, allow_missing=False):
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        if allow_missing:
            return None, None
        raise
    with os.fdopen(descriptor, 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f'Expected a regular file with a single link: {name}')
        return handle.read(), info


def _read_relative(root_fd, relative, *, allow_missing=False):
    with _open_parent(root_fd, relative) as parent:
        return _read_entry(parent, relative.name, allow_missing=allow_missing)


def _same_state(actual, info, expected, previous):
    if actual != expected:
        return False
    if info is None or previous is None:
        return info is previous
    return (os.path.samestat(info, previous) and info.st_mode == previous.st_mode
            and info.st_mtime_ns == previous.st_mtime_ns)


def _check_source(root_fd, item):
    data, info = _read_relative(root_fd, item.copy.source)
    expected = _package_variant(data, item.copy.source) if item.copy.packaged else data
    if expected != item.expected:
        raise ValueError(f'Source changed during sync: {item.copy.source}')
    return info


@contextmanager
def _prepare_copy(root_fd, item):
    relative = item.copy.target
    source = _check_source(root_fd, item)
    with _open_parent(root_fd, relative) as parent:
        name = f'.{relative.name}.sync-{secrets.token_hex(8)}'
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        cleanup_info = os.fstat(descriptor)
        prepared = None
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                os.fchmod(handle.fileno(), stat.S_IMODE((item.info or source).st_mode))
                handle.write(item.expected)
                handle.flush()
                candidate = os.fstat(handle.fileno())
            prepared = PreparedCopy(item, parent, name, candidate)
            yield prepared
        finally:
            if prepared is None or not prepared.retain:
                remove = prepared.cleanup_info if prepared and prepared.cleanup_info else cleanup_info
                try:
                    current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    current = None
                if current is not None and os.path.samestat(current, remove):
                    os.unlink(name, dir_fd=parent)


def _exchange_operation():
    """Require an atomic exchange that retains the actual displaced entry."""
    if sys.platform.startswith('linux'):
        symbol, flags = 'renameat2', 2  # RENAME_EXCHANGE
    elif sys.platform == 'darwin':
        symbol, flags = 'renameatx_np', 2  # RENAME_SWAP
    else:
        raise OSError('Safe vendored sync requires Linux or macOS atomic directory entry exchange')
    operation = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if operation is None:
        raise OSError(f'Safe vendored sync requires {symbol}')
    operation.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    operation.restype = ctypes.c_int

    def exchange(parent, left, right):
        if operation(parent, os.fsencode(left), parent, os.fsencode(right), flags) != 0:
            error = ctypes.get_errno() or errno.EIO
            raise OSError(error, os.strerror(error), right)

    return exchange


def _verify_prepared(root_fd, prepared):
    item = prepared.item
    relative = item.copy.target
    _check_source(root_fd, item)
    with _open_parent(root_fd, relative) as current:
        if not os.path.samestat(os.fstat(current), os.fstat(prepared.parent)):
            raise ValueError(f'Target parent changed during sync: {relative}')
    actual, info = _read_entry(prepared.parent, relative.name, allow_missing=True)
    if not _same_state(actual, info, item.actual, item.info):
        raise ValueError(f'Target changed during sync: {relative}')
    actual, info = _read_entry(prepared.parent, prepared.name)
    if not _same_state(actual, info, item.expected, prepared.candidate):
        raise ValueError(f'Prepared copy changed during sync: {relative}')


def _restore_displaced(prepared, exchange):
    """Restore a concurrently replaced entry if the installed candidate is still ours."""
    parent, name = prepared.parent, prepared.name
    item = prepared.item
    target = item.copy.target.name
    try:
        actual, info = _read_entry(parent, target)
        if _same_state(actual, info, item.expected, prepared.candidate):
            exchange(parent, name, target)
            actual, info = _read_entry(parent, name)
            prepared.retain = not _same_state(actual, info, item.expected, prepared.candidate)
    except (OSError, ValueError):
        # Keep both directory entries when recovery cannot be verified.
        pass
    if prepared.retain:
        recovery = item.copy.target.with_name(name)
        return f'displaced file retained as {recovery}'
    return 'displaced file restored'


def _publish_copy(root_fd, prepared, exchange):
    item = prepared.item
    relative = item.copy.target
    parent, name = prepared.parent, prepared.name
    _verify_prepared(root_fd, prepared)
    if item.info is None:
        os.link(name, relative.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        return
    exchange(parent, name, relative.name)
    prepared.retain = True
    try:
        actual, info = _read_entry(parent, name)
        if not _same_state(actual, info, item.actual, item.info):
            raise ValueError('Displaced file differs from the checked target')
    except (OSError, ValueError) as exc:
        recovery = _restore_displaced(prepared, exchange)
        raise ValueError(f'Target changed during sync: {relative} ({recovery})') from exc
    recovery = relative.with_name(name)
    try:
        actual, published = _read_entry(parent, relative.name)
        if not _same_state(actual, published, item.expected, prepared.candidate):
            raise ValueError('Published file differs from the prepared copy')
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot confirm published copy: {relative} (displaced file retained as {recovery})') from exc
    prepared.cleanup_info = info
    prepared.retain = False


def _sync_copies(root, selected):
    """Lock, stage and verify every selected change before publishing."""
    try:
        import fcntl
    except ImportError as exc:
        raise OSError('Safe vendored sync requires directory locking') from exc
    required = {os.open, os.stat, os.link, os.unlink}
    if not required.issubset(os.supports_dir_fd) or not hasattr(os, 'O_NOFOLLOW'):
        raise OSError('Safe vendored sync requires descriptor-relative file operations and O_NOFOLLOW')
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(root_fd, fcntl.LOCK_EX)
        drift = _find_drift(root, selected, root_fd)
        if not drift:
            return 0
        exchange = _exchange_operation()
        with ExitStack() as stack:
            prepared = [stack.enter_context(_prepare_copy(root_fd, item)) for item in drift]
            for entry in prepared:
                _verify_prepared(root_fd, entry)
            published = []
            try:
                for entry in prepared:
                    _publish_copy(root_fd, entry, exchange)
                    target = entry.item.copy.target.as_posix()
                    published.append(target)
                    print(f'SYNCED {target}')
            except (OSError, ValueError) as exc:
                pending = [entry.item.copy.target.as_posix() for entry in prepared[len(published):]]
                raise ValueError(f'{exc}; updated: {", ".join(published) or "(none)"}; pending: {", ".join(pending)}') from exc
        return len(drift)
    finally:
        os.close(root_fd)


def main(argv=None, *, root=ROOT):
    """Run the read-only check or replace only the declared targets selected for sync."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='check for drift (default)')
    mode.add_argument('--sync', action='store_true', help='replace the selected vendored copies from their sources')
    parser.add_argument('--target', action='append', default=[], help='restrict to a declared repository-relative target; repeatable')
    args = parser.parse_args(argv)
    try:
        root = root.resolve()
        copies = declared_copies(root)
        requested = set(args.target)
        unknown = requested - {copy.target.as_posix() for copy in copies}
        if unknown:
            raise ValueError('Unknown target(s): ' + ', '.join(sorted(unknown)))
        _reject_unknown_copies(root, copies)
        selected = tuple(copy for copy in copies if not requested or copy.target.as_posix() in requested)
        if args.sync:
            written = _sync_copies(root, selected)
            print(f'Synced {written} of {len(selected)} declared runtime copies.')
            return 0
        drift = _find_drift(root, selected)
        for item in drift:
            _report_drift(item)
        print(f'Checked {len(selected)} declared runtime copies; {len(drift)} differ.')
        return 1 if drift else 0
    except (OSError, ValueError, SyntaxError, KeyError, TypeError) as exc:
        print(f'Vendored runtime: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
