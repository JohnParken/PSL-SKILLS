"""Task-root access and public delivery filename validation."""
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stderr, redirect_stdout
from contextvars import ContextVar
from functools import wraps
from io import StringIO
import json
import hashlib
import os
from pathlib import Path
import runpy
import stat
import sys
import tempfile
import secrets

ACTIVE = ContextVar('wps_task_paths', default=None)
WRITES = ContextVar('wps_candidate_writes', default=None)
CLEANUP_SCOPE = ContextVar('wps_deferred_cleanup', default=None)


def invoke_task_entry(entry, arguments):
    """Run a bundled WPS CLI and capture its two channels in the task process."""
    argv, search_path = sys.argv, sys.path[:]
    stdout, stderr = StringIO(), StringIO()
    code = 0
    try:
        sys.argv = [str(entry), *arguments]
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_path(str(entry), run_name='__main__')
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
                if exc.code is not None and not isinstance(exc.code, int):
                    print(exc.code, file=sys.stderr)
            except Exception:
                code = 1
                print('Producer failed', file=sys.stderr)
    finally:
        sys.argv = argv
        sys.path[:] = search_path
    return code % 256, stdout.getvalue(), stderr.getvalue()


class DeferredCleanup:
    """Hold verified task-owned cleanup callbacks until delivery has been archived."""

    def __init__(self):
        self._resources = ExitStack()
        self._states = []
        self._closed = False

    def defer_stack(self, resources, state):
        self._states.append(state)

        def close_resources():
            try:
                resources.close()
            except Exception as exc:
                state['cleanup_complete'] = False
                state.setdefault('cleanup_issues', []).append({'reason': str(exc)})

        self._resources.callback(close_resources)

    def defer(self, callback, state):
        self._states.append(state)

        def cleanup():
            try:
                callback()
            except Exception as exc:
                state['cleanup_complete'] = False
                state.setdefault('cleanup_issues', []).append({'reason': str(exc)})

        self._resources.callback(cleanup)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._resources.close()

    def report(self):
        issues = []
        for state in self._states:
            issues.extend(state.get('cleanup_issues') or [])
        return {
            'cleanup_complete': all(state.get('cleanup_complete') is True for state in self._states),
            'cleanup_issues': issues,
        }


@contextmanager
def deferred_cleanup_scope():
    """Defer only cleanup explicitly registered for a verified publication."""
    scope = DeferredCleanup()
    token = CLEANUP_SCOPE.set(scope)
    try:
        yield scope
    finally:
        CLEANUP_SCOPE.reset(token)
        scope.close()


def defer_cleanup(callback, state):
    """Register one task-owned cleanup callback; return false outside a CLI scope."""
    scope = CLEANUP_SCOPE.get()
    if scope is None:
        return False
    scope.defer(callback, state)
    return True


class TaskTemporaryDirectory:
    """Temporary workspace that can be retained through CLI archival."""

    def __init__(self, *, prefix, directory):
        self.state = {'cleanup_complete': False, 'cleanup_issues': []}
        self._access = ACTIVE.get()
        self._temporary = None
        self._parent = None
        self._root = None
        self._name = None
        self._parent_identity = None
        self._root_identity = None
        self._keep = False
        self._done = False
        self._registered = False
        if CLEANUP_SCOPE.get() is not None and self._access is not None:
            try:
                required = (os.mkdir, os.open, os.stat, os.unlink, os.rmdir)
                if (not all(call in os.supports_dir_fd for call in required)
                        or os.stat not in os.supports_follow_symlinks or os.listdir not in os.supports_fd):
                    raise ValueError('Descriptor-based temporary workspace cleanup unavailable')
                self._name = prefix + secrets.token_hex(16)
                self.path = self._access.root / self._name
                self._parent = os.dup(self._access.descriptor)
                parent_info = os.fstat(self._parent)
                access_info = os.fstat(self._access.descriptor)
                if (parent_info.st_dev, parent_info.st_ino) != (access_info.st_dev, access_info.st_ino):
                    raise ValueError('Task directory changed before temporary workspace registration')
                self._parent_identity = (parent_info.st_dev, parent_info.st_ino)
                # Register ownership before making the private directory name live.
                self._registered = defer_cleanup(self._cleanup_deferred, self.state)
                os.mkdir(self._name, mode=0o700, dir_fd=self._parent)
                self._root = os.open(self._name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self._parent)
                root_info = os.fstat(self._root)
                named = os.stat(self._name, dir_fd=self._parent, follow_symlinks=False)
                if (not stat.S_ISDIR(named.st_mode)
                        or (root_info.st_dev, root_info.st_ino) != (named.st_dev, named.st_ino)):
                    raise ValueError('Temporary workspace identity could not be confirmed')
                self._root_identity = (root_info.st_dev, root_info.st_ino)
                self._device = root_info.st_dev
            except (OSError, ValueError):
                self._done = True
                self.state['cleanup_complete'] = False
                self.state['cleanup_issues'].append({'reason': 'Temporary workspace setup could not be verified',
                                                     'temporary': self._name})
                self._close_pinned_descriptors()
                raise
        else:
            self._temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=directory)
            self.path = Path(self._temporary.name).absolute()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if not self._keep or exc_type is not None:
            self.cleanup()
            if not self._registered and self.state.get('cleanup_complete') is not True:
                issue = (self.state.get('cleanup_issues') or [{'reason': 'Temporary workspace cleanup failed'}])[0]
                raise OSError(issue.get('reason', 'Temporary workspace cleanup failed'))

    def retain_for_archive(self, result):
        """Hold only a verified successful publication across the archive call."""
        self._keep = bool(
            self._registered
            and isinstance(result, dict)
            and result.get('status') in ('success', 'partial')
            and result.get('output_written') is True
            and result.get('publication_verification') == 'identity_and_bytes_verified'
        )
        return self._keep

    def _close_pinned_descriptors(self):
        for attr in ('_root', '_parent'):
            descriptor = getattr(self, attr)
            if descriptor is None:
                continue
            setattr(self, attr, None)
            try:
                os.close(descriptor)
            except OSError as exc:
                self.state['cleanup_complete'] = False
                self.state['cleanup_issues'].append({'reason': str(exc), 'temporary': str(self.path)})

    def _cleanup_deferred(self):
        self.cleanup()

    def cleanup(self):
        if self._done:
            return
        self._done = True
        try:
            if self._registered:
                def live():
                    parent_info = os.fstat(self._parent)
                    named = os.stat(self._name, dir_fd=self._parent, follow_symlinks=False)
                    root_info = os.fstat(self._root)
                    if ((parent_info.st_dev, parent_info.st_ino) != self._parent_identity
                            or not stat.S_ISDIR(named.st_mode)
                            or (named.st_dev, named.st_ino) != self._root_identity
                            or (root_info.st_dev, root_info.st_ino) != self._root_identity):
                        raise ValueError('Temporary workspace identity changed; unknown entry retained')

                live()
                _empty_task_workspace(self._root, live, self._device)
                live()
                try:
                    current = os.stat(self._name, dir_fd=self._parent, follow_symlinks=False)
                except FileNotFoundError:
                    raise ValueError('Temporary workspace disappeared before final removal')
                if (current.st_dev, current.st_ino) != self._root_identity:
                    raise ValueError('Temporary workspace changed before final removal')
                os.rmdir(self._name, dir_fd=self._parent)
            else:
                self._temporary.cleanup()
            self.state['cleanup_complete'] = True
        except (OSError, ValueError, RecursionError) as exc:
            self.state['cleanup_complete'] = False
            self.state['cleanup_issues'].append({'reason': str(exc), 'temporary': str(self.path)})
        finally:
            self._close_pinned_descriptors()


def _empty_task_workspace(descriptor, live, device):
    """Remove only ordinary, single-link files under a pinned workspace root."""
    # A previously opened overlayfs directory can omit entries created after open.
    listing = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
    try:
        names = os.listdir(listing)
    finally:
        os.close(listing)
    for name in names:
        live()
        info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            # Overlayfs can report a different device for regular files.
            if info.st_dev != device:
                raise OSError('Unexpected mounted filesystem; temporary workspace retained')
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            try:
                if not os.path.samestat(info, os.fstat(child)):
                    raise OSError('Temporary subdirectory changed')

                def child_live():
                    live()
                    named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    if not os.path.samestat(named, os.fstat(child)):
                        raise OSError('Temporary subdirectory changed')

                _empty_task_workspace(child, child_live, device)
                child_live()
                os.rmdir(name, dir_fd=descriptor)
            finally:
                os.close(child)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            live()
            current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if not os.path.samestat(info, current):
                raise OSError('Temporary file changed')
            os.unlink(name, dir_fd=descriptor)
        else:
            raise OSError('Unexpected link or special entry; temporary workspace retained')


class TaskPaths:
    def __init__(self, root=None):
        if sys.version_info < (3, 10):
            raise ValueError('Python >=3.10 required')
        needed = (os.open, os.stat)
        if (not all(call in os.supports_dir_fd for call in needed)
                or os.stat not in os.supports_follow_symlinks
                or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY')):
            raise ValueError('Safe task-relative file operations unavailable')
        self.root = Path.cwd() if root is None else Path(root)
        self.descriptor = os.open('.' if root is None else self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.read_stats = {}

    def parts(self, path, *, argument=False):
        value = os.fspath(path)
        if '\0' in value or '\\' in value or '..' in Path(value).parts:
            raise ValueError('Task paths must not contain parent components or backslashes')
        path = Path(value)
        if path.is_absolute():
            if argument:
                raise ValueError('CLI data paths must be relative to the task directory')
            try:
                path = path.relative_to(self.root)
            except ValueError as exc:
                raise ValueError('Data path is outside the task directory') from exc
        if not path.parts:
            return ()
        return path.parts

    @contextmanager
    def parent(self, path, *, create=False):
        parts = self.parts(path)
        if not parts:
            raise ValueError('A task filename is required')
        descriptor = os.dup(self.descriptor)
        try:
            for component in parts[:-1]:
                if create:
                    try:
                        os.mkdir(component, mode=0o700, dir_fd=descriptor)
                    except FileExistsError:
                        pass
                next_descriptor = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = next_descriptor
            yield descriptor, parts[-1]
        finally:
            os.close(descriptor)

    def validate(self, path, *, output=False):
        if output:
            write_capabilities()
        self.parts(path, argument=True)
        try:
            with self.parent(path) as (parent, name):
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            if output:
                return
            raise
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            from wps_access import ParseError
            raise ParseError('unsupported', {'stage': 'input'}, 'Task data must be a non-linked regular file')
        if output:
            from _wps_artifact_runtime.archive_delivery import active_edit
            candidate_path = Path(path)
            rel = (candidate_path.relative_to(Path.cwd())
                   if candidate_path.is_absolute() and candidate_path.is_relative_to(Path.cwd())
                   else candidate_path)
            if active_edit(rel) is None:
                raise ValueError('CLI output already exists; choose an unused filename')

    def read(self, path, maximum):
        from wps_access import ParseError
        with self.parent(path) as (parent, name):
            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), dir_fd=parent)
        with os.fdopen(descriptor, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ParseError('unsupported', {'stage': 'input'}, 'Task input must be a non-linked regular file')
            if before.st_size > maximum:
                raise ParseError('resource_limit', {'stage': 'input'}, 'Task input exceeds the byte budget')
            data = stream.read(before.st_size + 1)
            after = os.fstat(stream.fileno())
            if (len(data) != before.st_size or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                raise ParseError('io_error', {'stage': 'input'}, 'Task input changed during read')
            self.read_stats[tuple(self.parts(path))] = after
        return data


def cli_boundary(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        arguments = args[0] if args and isinstance(args[0], (list, tuple)) else sys.argv[1:]
        kind = Path(function.__globals__.get('__file__', '')).name
        options = arguments[:arguments.index('--')] if '--' in arguments else arguments
        if ((kind == 'read_wps.py' and '--check' in options)
                or (kind in ('run_wps_task.py', 'export_wps.py') and arguments and arguments[0] == 'check')):
            # Keep each existing self-check's version, channels and exit codes.
            return function(*args, **kwargs)
        access = None
        token = None
        try:
            access = TaskPaths()
            token = ACTIVE.set(access)
            return function(*args, **kwargs)
        except (OSError, ValueError) as exc:
            kind = Path(function.__globals__.get('__file__', '')).name
            if kind == 'read_wps.py':
                payload = function.__globals__['failure'](getattr(exc, 'status', 'io_error'), {'stage': 'input'}, str(exc))
                print(json.dumps(payload, ensure_ascii=False))
            elif kind == 'wps_cfb.py':
                print(json.dumps({'status': 'invalid_or_unsupported', 'support_level': 'none', 'message': str(exc),
                                  'biff_parsed': False, 'native_et_ett_parsed': False, 'cells_decoded': False}, ensure_ascii=False))
            elif kind == 'verify_wps_sample.py':
                report = function.__globals__['_make_report']()
                print(json.dumps(function.__globals__['_failure'](report, 'task_boundary_failed'), ensure_ascii=False))
            else:
                print(json.dumps({'status': 'failed', 'error': str(exc)}, ensure_ascii=False),
                      file=sys.stdout if kind == 'export_wps.py' else sys.stderr)
            return 1
        finally:
            if token is not None:
                ACTIVE.reset(token)
            if access is not None:
                os.close(access.descriptor)
    return guarded


def delivery_filename(value):
    """Validate caller spelling before Path can discard a leading './'."""
    raw = os.fspath(value)
    if (not isinstance(raw, str) or not raw or raw in ('.', '..')
            or any(character in raw for character in ('/', '\\', ':', '\0'))):
        raise ValueError('Output must be a bare filename in the task working directory')
    path = Path(raw)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Output must not be a symbolic link, hard link or non-regular file')
    return path


def validate_argument(path, *, output=False):
    if output:
        delivery_filename(path)
    access = ACTIVE.get()
    if access is not None:
        access.validate(path, output=output)


def write_capabilities():
    if (not all(call in os.supports_dir_fd for call in (os.mkdir, os.link, os.unlink))
            or os.link not in os.supports_follow_symlinks):
        raise ValueError('Safe exclusive task publication unavailable')


def _verify_published(path, identity, expected, *, parent=None, candidate=False):
    """Verify the immutable snapshot and return its confirmed SHA-256 digest."""
    from _wps_artifact_runtime.archive_delivery import ArchiveDigestMismatch, ArchiveEvidenceError

    options = {} if parent is None else {'dir_fd': parent}
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0), **options)
    with os.fdopen(descriptor, 'rb') as stream:
        before = os.fstat(stream.fileno())
        size, digest = expected
        mismatch = ('Candidate bytes changed; publication stopped' if candidate
                    else 'Published file differs from validated candidate; inspect before retry')
        if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != identity or before.st_size != size:
            raise ArchiveEvidenceError(mismatch, 'publication_type_or_size_changed')
        if hashlib.sha256(stream.read(size + 1)).hexdigest() != digest:
            raise ArchiveDigestMismatch(mismatch)
        after = os.fstat(stream.fileno())
        named = os.stat(path, follow_symlinks=False, **options)
        if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or (named.st_dev, named.st_ino) != identity):
            raise ArchiveEvidenceError('Published file changed during verification; inspect before retry', 'archive_source_changed')
    return digest


def verify_delivery_output(path, receipt):
    """Verify the published inode and bytes, even if that inode has another name."""
    from _wps_artifact_runtime.archive_delivery import ArchiveEvidenceError
    from wps_cfb import MAX_FILE_BYTES

    target = Path(receipt.get('publication_target') or '')
    if target.absolute() != path.absolute():
        raise ArchiveEvidenceError('Delivery filename differs from verified publication', 'publication_name_mismatch')
    identity = receipt.get('published_identity')
    size = receipt.get('file_size')
    digest = receipt.get('published_sha256')
    if not identity or type(size) is not int or not 0 <= size <= MAX_FILE_BYTES or not digest:
        raise ArchiveEvidenceError('Verified publication evidence is unavailable', 'publication_evidence_missing')
    if not hasattr(os, 'O_NOFOLLOW'):
        raise ArchiveEvidenceError('Safe publication verification requires O_NOFOLLOW', 'archive_safe_io_unavailable')
    access = ACTIVE.get()
    parent_context = access.parent(path) if access is not None else nullcontext((None, path))
    with parent_context as (parent, name):
        _verify_published(name, tuple(identity), (size, digest), parent=parent)


@contextmanager
def output_candidate(target, *, prefix='.tmp_wps_', exclusive=False):
    """Own a candidate; preserve publication and cleanup as independent outcomes."""
    from _wps_artifact_runtime.archive_delivery import active_edit, authorize_stage

    access = ACTIVE.get()
    state = {'output_written': False, 'publication_target': str(target), 'publication_outcome': 'not_attempted',
             'publication_verification': 'not_run', 'cleanup_complete': False, 'cleanup_issues': []}
    target_path = Path(target)
    rel_target = (target_path.relative_to(Path.cwd())
                  if target_path.is_absolute() and target_path.is_relative_to(Path.cwd())
                  else target_path)
    base = active_edit(rel_target)
    replace_identity = base[2] if base else None
    if access is None:
        parent_context = nullcontext((None, target))
    else:
        write_capabilities()
        parent_context = access.parent(target, create=True)
    with ExitStack() as resources:
        parent, target_name = resources.enter_context(parent_context)
        parent_identity = None
        if parent is None:
            parent_path = Path(target).parent
            parent_path.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix=prefix, suffix='.rtf', dir=parent_path)
            candidate = Path(temporary)
        else:
            parent_info = os.fstat(parent)
            parent_identity = (parent_info.st_dev, parent_info.st_ino)
            temporary = prefix + secrets.token_hex(16) + '.rtf'
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            candidate = Path(target).parent / temporary
        # Keep the original inode allocated until cleanup finishes, even if
        # another writer unlinks the candidate and recreates its name.
        resources.callback(os.close, descriptor)
        owned = os.fstat(descriptor)
        identity = (owned.st_dev, owned.st_ino)
        key = str(candidate.absolute())
        registration = {'identity': identity, 'expected': None}
        registry = dict(WRITES.get() or {})
        registry[key] = registration
        token = WRITES.set(registry)
        options = {} if parent is None else {'dir_fd': parent}

        def publish():
            expected = registration['expected']
            if expected is None:
                raise ValueError('Candidate payload has not been registered')
            verified_digest = _verify_published(temporary, identity, expected, parent=parent, candidate=True)
            current_context = nullcontext((None, target_name)) if access is None else access.parent(target)
            with current_context as (current, current_name):
                if current is not None:
                    now = os.fstat(current)
                    if (now.st_dev, now.st_ino) != parent_identity:
                        raise ValueError('Output parent changed; publication stopped')
                state.update(output_written=None, publication_outcome='publication_uncertain')
                try:
                    if replace_identity is not None:
                        stat_kwargs = {'follow_symlinks': False} if current is None else {'dir_fd': current, 'follow_symlinks': False}
                        stat_target = target if current is None else current_name
                        existing = os.stat(stat_target, **stat_kwargs)
                        if (not stat.S_ISREG(existing.st_mode)
                                or (existing.st_dev, existing.st_ino) != replace_identity):
                            raise FileExistsError('Output changed before same-turn replacement')
                        authorize_stage(base, identity, verified_digest)
                        if current is None:
                            os.replace(candidate, target)
                        else:
                            os.replace(temporary, current_name, src_dir_fd=parent, dst_dir_fd=current)
                    elif current is None:
                        _plain_publish(candidate, target, exclusive)
                    else:
                        os.link(temporary, current_name, src_dir_fd=parent, dst_dir_fd=current, follow_symlinks=False)
                except FileExistsError:
                    state.update(output_written=False, publication_outcome='not_published_existing_name')
                    raise
                state.update(output_written=True, publication_outcome='published_unverified')
                try:
                    published_digest = _verify_published(current_name, identity, expected, parent=current)
                except (OSError, ValueError):
                    state.update(publication_outcome='published_verification_failed', publication_verification='failed')
                    raise
                state.update(publication_outcome='published_verified', publication_verification='identity_and_bytes_verified')
                state['published_sha256'] = published_digest
                state['published_identity'] = identity
            return state

        publish.receipt = state
        primary = None
        cleanup_error = None

        def cleanup_candidate():
            nonlocal cleanup_error
            try:
                remaining = os.stat(temporary, follow_symlinks=False, **options)
                if (remaining.st_dev, remaining.st_ino) != identity:
                    raise ValueError('Candidate replaced; unknown file retained')
                os.unlink(temporary, **options)
                state['cleanup_complete'] = True
            except FileNotFoundError:
                state['cleanup_complete'] = True
            except (OSError, ValueError) as exc:
                cleanup_error = exc
                state['cleanup_issues'].append({'reason': str(exc), 'temporary': str(candidate)})
            finally:
                WRITES.reset(token)

        try:
            yield candidate, publish
        except BaseException as exc:
            primary = exc
            raise
        finally:
            cleanup_scope = CLEANUP_SCOPE.get()
            if (primary is None and cleanup_scope is not None
                    and state.get('publication_verification') == 'identity_and_bytes_verified'):
                state['cleanup_deferred'] = True
                resources.callback(cleanup_candidate)
                cleanup_scope.defer_stack(resources.pop_all(), state)
            else:
                cleanup_candidate()
            if primary is not None:
                primary.publication = dict(state)
            elif cleanup_error is not None:
                cleanup_error.publication = dict(state)
                raise cleanup_error


def write_candidate(path, data):
    access = ACTIVE.get()
    registration = (WRITES.get() or {}).get(str(Path(path).absolute()))
    if registration is None:
        raise ValueError('Candidate ownership was not registered')
    flags = os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    if access is None:
        descriptor = os.open(path, flags)
    else:
        with access.parent(path) as (parent, name):
            descriptor = os.open(name, flags, dir_fd=parent)
    with os.fdopen(descriptor, 'wb') as stream:
        info = os.fstat(stream.fileno())
        if info.st_nlink != 1 or (info.st_dev, info.st_ino) != registration['identity']:
            raise ValueError('Candidate ownership changed')
        stream.write(data)
    registration['expected'] = (len(data), hashlib.sha256(data).hexdigest())


def _plain_publish(candidate, target, exclusive):
    if exclusive:
        os.link(candidate, target)
    else:
        os.replace(candidate, target)
