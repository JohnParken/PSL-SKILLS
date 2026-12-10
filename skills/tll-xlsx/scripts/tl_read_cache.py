# SPDX-License-Identifier: MIT
"""Task-local cache of the ordinary TLL-XLSX parsed content projection."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
from dataclasses import dataclass

from tl_content_page import PROJECTION_REVISION
from xlsx_runtime_profile import SKILL_NAME

MAX_BYTES = 16 * 1024 * 1024
# The cache envelope version is independent of the projection in its binding.
CACHE_VERSION = 'tlx1'
TOKEN_PATTERN = re.compile(r'tlx1\.([a-f0-9]{32})\.([a-f0-9]{64})')
_PREFIX = f'.{SKILL_NAME}-read-'


class CacheError(ValueError):
    """A cache token or an existing cached snapshot failed validation."""


@dataclass(frozen=True)
class Entry:
    """Retain the identity of a cache file created or validated by this invocation."""

    name: str
    identity: tuple


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _private(info):
    return (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_nlink == 1 and info.st_uid == os.geteuid())


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def workbook_binding(data, input_name, *, visible_only):
    """Bind reusable content to source bytes, input name and parse options, not a selection."""
    return hashlib.sha256(_json([
        hashlib.sha256(data).hexdigest(), Path(input_name).as_posix(), visible_only, PROJECTION_REVISION,
    ]).encode('utf-8')).hexdigest()


class ReadCache:
    """Only access private, token-named snapshots relative to a pinned task root."""

    def __init__(self):
        self.root = None
        self.pending = None

    def _open_root(self):
        if self.root is None:
            if (not all(hasattr(os, field) for field in ('O_NOFOLLOW', 'O_DIRECTORY', 'O_NONBLOCK', 'geteuid', 'fchmod'))
                    or any(op not in os.supports_dir_fd for op in (os.open, os.stat, os.unlink))
                    or os.stat not in os.supports_follow_symlinks):
                raise CacheError('Safe task-local read cache is unavailable on this platform')
            self.root = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        return self.root

    def _registration(self, info, binding):
        root = os.fstat(self._open_root())
        return [CACHE_VERSION, root.st_dev, root.st_ino, info.st_dev, info.st_ino, binding]

    def store(self, binding, content):
        """Provision a private bounded snapshot until stdout hands its token off."""
        # Bound the work buffer while encoding; no string coercion of values.
        payload = io.BytesIO()
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        try:
            for fragment in encoder.iterencode(content):
                if len(fragment) >= MAX_BYTES - payload.tell():
                    return None
                encoded = fragment.encode('utf-8')
                if len(encoded) >= MAX_BYTES - payload.tell():
                    return None
                payload.write(encoded)
        except (TypeError, ValueError, RecursionError):
            return None
        payload = payload.getvalue()
        try:
            root = self._open_root()
            nonce = secrets.token_hex(16)
            name = _PREFIX + nonce + '.cache'
            descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=root)
        except (CacheError, OSError):
            return None
        try:
            os.fchmod(descriptor, 0o600)
            info = os.fstat(descriptor)
            header = _json(self._registration(info, binding)).encode('ascii') + b'\n'
            if len(header) + len(payload) > MAX_BYTES:
                return None
            with os.fdopen(descriptor, 'wb', closefd=False) as stream:
                stream.write(header)
                stream.write(payload)
                stream.flush()
            info = os.fstat(descriptor)
            if not _private(info) or info.st_size != len(header) + len(payload):
                raise CacheError('Cache identity or size changed while writing')
            self.pending = Entry(name, _identity(info))
            digest = hashlib.sha256(header)
            digest.update(payload)
            return f'{CACHE_VERSION}.{nonce}.{digest.hexdigest()}'
        except OSError:
            return None
        finally:
            try:
                if self.pending is None:
                    self.remove(Entry(name, _identity(os.fstat(descriptor))))
            finally:
                os.close(descriptor)

    def read(self, token, *, binding=None, content_required=True):
        """Return verified data, or None for an already absent snapshot."""
        match = TOKEN_PATTERN.fullmatch(token)
        if match is None:
            raise CacheError('Invalid TLL-XLSX read-cache token')
        name = _PREFIX + match[1] + '.cache'
        root = self._open_root()
        try:
            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise CacheError('Cannot safely open TLL-XLSX read cache; it was retained') from exc
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not _private(info) or not 0 < info.st_size <= MAX_BYTES:
                raise CacheError('Read cache is not a bounded private file; it was retained')
            raw = stream.read(info.st_size + 1)
            identity = _identity(info)
            if (len(raw) != info.st_size or _identity(os.fstat(stream.fileno())) != identity
                    or hashlib.sha256(raw).hexdigest() != match[2]):
                raise CacheError('Read cache contents or identity changed; it was retained')
        header, separator, payload = raw.partition(b'\n')
        try:
            registration = json.loads(header) if separator and len(header) <= 512 else None
            if (not isinstance(registration, list) or len(registration) != 6
                    or registration != self._registration(info, registration[-1])):
                raise CacheError('Read cache belongs to a different task or version; it was retained')
            if binding is not None and registration[-1] != binding:
                raise CacheError('Read cache source or reading options changed; restart the read')
            content = json.loads(payload) if content_required else None
            if content_required and (not isinstance(content, dict) or content.get('schema_version') != 'tl_xlsx_content_v1'
                                     or content.get('status') not in ('ok', 'partial') or not isinstance(content.get('sheets'), list)):
                raise CacheError('Invalid cached workbook projection; it was retained')
        except CacheError:
            raise
        except (ValueError, RecursionError) as exc:
            raise CacheError('Invalid read cache JSON; it was retained') from exc
        return Entry(name, identity), content

    def remove(self, entry):
        """Remove only the exact file verified or created in this invocation."""
        root = self._open_root()
        try:
            current = os.stat(entry.name, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if _identity(current) != entry.identity or not stat.S_ISREG(current.st_mode):
            raise CacheError('Read cache identity changed; it was retained')
        try:
            os.unlink(entry.name, dir_fd=root)
        except FileNotFoundError:
            return False
        return True

    def discard(self):
        """Discard an undelivered candidate, retaining changed files."""
        if self.pending is not None:
            entry, self.pending = self.pending, None
            self.remove(entry)

    def handoff(self):
        """Transfer ownership only after the response was written to stdout."""
        self.pending = None

    def close(self):
        """Release the pinned descriptor and any snapshot not handed to callers."""
        try:
            self.discard()
        finally:
            if self.root is not None:
                os.close(self.root)
                self.root = None
