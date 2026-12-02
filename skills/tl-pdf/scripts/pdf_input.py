"""Acquire immutable PDF snapshots from the current task directory."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import stat
import unicodedata

MAX_FILES = 8
MAX_FILE_BYTES = 48 * 1024 * 1024
MAX_BATCH_BYTES = 128 * 1024 * 1024


class InputError(Exception):
    """A stable, safe input diagnostic."""


@dataclass(frozen=True)
class Snapshot:
    """A confirmed input snapshot or its document-level failure code."""
    name: str
    data: bytes | None = None
    issue: str | None = None


def supports_safe_open():
    """Report required POSIX flags and directory-relative open support."""
    return hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY') and os.open in os.supports_dir_fd


def validate_names(names):
    """Enforce the task boundary without scanning any directories."""
    if not 1 <= len(names) <= MAX_FILES or len(set(names)) != len(names):
        raise InputError('file_count_or_duplicate')
    for name in names:
        if (not name.lower().endswith('.pdf') or len(name.encode('utf-8', 'replace')) > 180
                or any(char in '/\\:' or unicodedata.category(char) in {'Cc', 'Cf', 'Cs'} for char in name)):
            raise InputError('invalid_pdf_filename')


def file_identity(info):
    """Capture identity and mutable file state before and after a read."""
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink


def read_snapshot(directory, name, remaining):
    """Read the exact regular-file bytes accepted for this invocation."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return Snapshot(name, issue='file_missing')
    except OSError:
        return Snapshot(name, issue='unsafe_or_unreadable_file')
    try:
        with os.fdopen(fd, 'rb') as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                return Snapshot(name, issue='unsafe_or_unreadable_file')
            if before.st_size > MAX_FILE_BYTES:
                return Snapshot(name, issue='file_size_limit')
            if not source.read(8).startswith(b'%PDF-'):
                return Snapshot(name, issue='invalid_pdf_signature')
            if before.st_size > remaining:
                after_header = os.fstat(source.fileno())
                if file_identity(before) != file_identity(after_header):
                    return Snapshot(name, issue='input_changed')
                return Snapshot(name, issue='batch_size_limit')
            source.seek(0)
            data = source.read(before.st_size + 1)
            after = os.fstat(source.fileno())
            if (file_identity(before) != file_identity(after) or len(data) != before.st_size
                    or not data.startswith(b'%PDF-')):
                return Snapshot(name, issue='input_changed')
    except OSError:
        return Snapshot(name, issue='unsafe_or_unreadable_file')
    return Snapshot(name, data=data)


def read_batch(names):
    """Read requested inputs in user order while bounding aggregate bytes."""
    snapshots = []
    remaining = MAX_BATCH_BYTES
    directory = os.open('.', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in names:
            item = read_snapshot(directory, name, remaining)
            snapshots.append(item)
            if item.data is not None:
                remaining -= len(item.data)
    finally:
        os.close(directory)
    return snapshots


def batch_fingerprint(snapshots, ranges, revision):
    """Bind continuation to the data that will actually be parsed."""
    inputs = [(item.name, hashlib.sha256(item.data).hexdigest() if item.data is not None else item.issue)
              for item in snapshots]
    identity = json.dumps([revision, ranges, inputs], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()
