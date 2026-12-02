"""Assemble bounded create JSON across separate calls in the task directory."""

from contextlib import contextmanager
import fcntl
import os
import re
import stat
import sys
from zipfile import BadZipFile

from tl_contract import MAX_SPEC, ContractError, failure
from tl_io import check_platform, fingerprint
from tl_recovery import entry


def draft_name(draft_id):
    """Derive the exact private path before creating or opening anything."""
    if not re.fullmatch(r'[0-9a-f]{32}', draft_id):
        raise ValueError('Draft ID must contain 32 lowercase hexadecimal digits')
    return f'.tl-docx-{draft_id}.draft.json'


def ownership_record(root, name, info):
    """Bind the first record to this exact path, directory, and file."""
    directory = os.fstat(root)
    return f'tl-docx-draft-v1 {name} {directory.st_dev}:{directory.st_ino} {info.st_dev}:{info.st_ino}\n'.encode('ascii')


def current(root, name, expected):
    """Reject replaced, linked, or modified draft files before using them."""
    info = entry(root, name)
    if (info is None or not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_nlink != 1 or fingerprint(info) != fingerprint(expected)):
        raise ValueError('Draft file identity or access changed')


def remove_draft(root, name, expected):
    """Unlink only the original private draft."""
    current(root, name, expected)
    os.unlink(name, dir_fd=root)
    os.fsync(root)


def start(root, name):
    """Register and create a new draft; an occupied name is left alone."""
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
    with os.fdopen(fd, 'wb') as stream:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            os.fchmod(fd, 0o600)
            stream.write(ownership_record(root, name, os.fstat(fd)))
            stream.flush()
            os.fsync(fd)
            os.fsync(root)
        except OSError:
            remove_draft(root, name, os.fstat(fd))
            raise


@contextmanager
def locked_draft(root, name):
    """Serialize access to the original draft through its open descriptor."""
    fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    with os.fdopen(fd, 'r+b') as stream:
        current(root, name, os.fstat(fd))
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ContractError('draft_busy', 'Another operation holds this draft.',
                                {'action': 'verify_previous_draft_operation'}) from exc
        expected = os.fstat(fd)
        current(root, name, expected)
        record = ownership_record(root, name, expected)
        if stream.read(len(record)) != record:
            raise ValueError('The original draft ownership record is unavailable')
        yield stream, expected, len(record)


def append(root, name, draft, offset):
    """Append a bounded byte chunk, accepting an identical most recent replay."""
    stream, expected, header_size = draft
    chunk = sys.stdin.buffer.read(MAX_SPEC + 1)
    if not chunk or offset < 0 or offset + len(chunk) > MAX_SPEC:
        raise ValueError('Draft append needs a nonempty chunk within the 16 MiB specification limit')
    size = expected.st_size - header_size
    if size > MAX_SPEC or offset > size or size - offset > len(chunk):
        raise ValueError('Draft append offset does not match the saved bytes')
    stream.seek(header_size + offset)
    if stream.read(size - offset) != chunk[:size - offset]:
        raise ValueError('Draft append replay differs from the saved bytes')
    current(root, name, expected)
    remaining = chunk[size - offset:]
    if remaining:
        stream.seek(expected.st_size)
        stream.write(remaining)
        stream.flush()
    os.fsync(stream.fileno())
    return offset + len(chunk)


def consume(root, name, draft, args, writer):
    """Run create and archive before attempting independent draft cleanup."""
    stream, expected, header_size = draft
    try:
        size = expected.st_size - header_size
        if not 0 < size <= MAX_SPEC or size != args.draft_bytes:
            raise ValueError('Draft size does not match the expected final byte count or exceeds 16 MiB')
        payload = stream.read(size + 1)
        current(root, name, expected)
        if len(payload) != size:
            raise ValueError('Draft changed during the read')
        result, status = writer(root, args, None, payload=payload)
    except (ImportError, OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, SyntaxError, OverflowError, BadZipFile) as exc:
        result, status = failure(exc, 'create'), 1
        print(f"tl-docx create: {result['error']}", file=sys.stderr)

    cleanup = result.setdefault('cleanup', {})
    try:
        remove_draft(root, name, expected)
    except (OSError, ValueError):
        cleanup.update(draft_removed=False, cleanup_complete=False)
        if result.get('task_status') != 'recovery_pending':
            result['task_status'] = 'cleanup_incomplete'
        result['draft_id'] = args.draft
        print('tl-docx create: Could not safely remove the original draft.', file=sys.stderr)
    else:
        cleanup['draft_removed'] = True
        cleanup.setdefault('cleanup_complete', True)
    return result, status


def run_draft(root, args, writer):
    """Dispatch preparation, cancellation, or final consumption of one draft."""
    check_platform(write=True)
    draft_id = args.draft if args.action == 'create' else args.draft_id
    name = draft_name(draft_id)
    if args.action == 'draft' and args.draft_action == 'start':
        start(root, name)
        return {'status': 'draft_open', 'draft_id': draft_id, 'bytes': 0}, 0
    with locked_draft(root, name) as draft:
        if args.action == 'create':
            return consume(root, name, draft, args, writer)
        if args.draft_action == 'discard':
            remove_draft(root, name, draft[1])
            return {'status': 'draft_discarded', 'draft_id': draft_id}, 0
        size = append(root, name, draft, args.offset)
        return {'status': 'draft_open', 'draft_id': draft_id, 'bytes': size}, 0
