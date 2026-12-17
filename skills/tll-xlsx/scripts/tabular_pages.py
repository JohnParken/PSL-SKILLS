# SPDX-License-Identifier: MIT
"""Digest-bound, registered calculation pages with bounded JSON lines and a complete summary."""
from contextlib import contextmanager
import hashlib
import json
import os
import secrets
import stat
from tempfile import TemporaryFile

from tabular_compute_query import require
from tabular_result_input import RESULT_SCHEMA, bare_name, unique_object

SCHEMA = 'tabular_group_pages_v1'
DIFF_SCHEMA = 'tabular_difference_pages_v1'
DIFF_RESULT = 'tabular_difference_result_v1'
LEDGER_RESULT = 'tabular_ledger_result_v1'
LEDGER_SCHEMA = 'tabular_ledger_pages_v1'
MAX_BYTES = 1024**3
MAX_ROW = 24576
MAX_HEADER = 2*1024**2


def line(value):
    """Encode one self-contained strict JSON record."""
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)+'\n').encode()


class PageWriter:
    """Keep small output inline and promote larger results to private temporary storage."""

    def __init__(self, resources):
        self.resources = resources
        self.stream = None
        self.rows = []
        self.size = 0
        self.count = 0

    def add(self, row):
        """Bound the largest individual row so every record can be paged."""
        data = line(row)
        require(len(data) <= MAX_ROW, 'One result row exceeds the 24 KiB page limit; reduce selected metrics')
        self.size += len(data)
        require(self.size <= MAX_BYTES, 'Paged result exceeds 1 GiB')
        self.count += 1
        if self.stream is None and self.size > 24000:
            self.stream = self.resources.enter_context(TemporaryFile(dir='.', prefix='compute_page_'))
            self.stream.writelines(line(item) for item in self.rows)
            self.rows.clear()
        if self.stream is None:
            self.rows.append(row)
        else:
            self.stream.write(data)

    def chunks(self, header):
        """Write the verified header only after global controls have passed."""
        data = line({'schema_version': {LEDGER_RESULT: LEDGER_SCHEMA, DIFF_RESULT: DIFF_SCHEMA}.get(header['schema_version'], SCHEMA), 'summary': header})
        require(len(data) <= MAX_HEADER and self.size + len(data) <= MAX_BYTES, 'Paged result header or file too large')
        yield data
        if self.stream is None:
            yield from map(line, self.rows)
        else:
            self.stream.seek(0)
            yield from iter(lambda: self.stream.read(262144), b'')


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink


def _reject(_value):
    raise ValueError('Nonfinite calculation record')


def parse(data):
    """Decode one record and reject ambiguous JSON."""
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=_reject)


@contextmanager
def verified_pages(name, expected):
    """Verify the complete byte stream before exposing any row, and recheck identity on exit."""
    require(bare_name(name).endswith('.jsonl') and isinstance(expected, str) and len(expected) == 64, 'Expected .jsonl and original SHA-256')
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= MAX_BYTES, 'Invalid paged result file')
        header = stream.readline(MAX_HEADER+1)
        require(len(header) <= MAX_HEADER and header.endswith(b'\n'), 'Invalid calculation header')
        digest = hashlib.sha256(header)
        count = 0
        for data in iter(lambda: stream.readline(MAX_ROW+1), b''):
            require(data.endswith(b'\n') and len(data) <= MAX_ROW, 'Incomplete or oversized calculation record')
            digest.update(data)
            count += 1
        require(digest.hexdigest() == expected, 'Calculation SHA-256 mismatch')
        envelope = parse(header)
        schema = envelope['schema_version']
        require(schema in (SCHEMA, DIFF_SCHEMA, LEDGER_SCHEMA), 'Invalid paged calculation schema')
        meta = envelope['summary']
        expected_schema = {LEDGER_SCHEMA: LEDGER_RESULT, DIFF_SCHEMA: DIFF_RESULT}.get(schema, RESULT_SCHEMA)
        require(meta['schema_version'] == expected_schema and type(meta['group_count']) is int and meta['group_count'] == count,
                'Calculation row count mismatch')
        stream.seek(len(header))
        yield meta, stream
        require(_identity(info) == _identity(os.fstat(fd)) == _identity(os.lstat(name)), 'Calculation changed during read')


def read_page(name, expected, start, limit):
    """Use zero-based physical group offsets and never mark a page as a full handoff."""
    require(0 <= start and 1 <= limit <= 500, 'Invalid page start or size')
    with verified_pages(name, expected) as (meta, stream):
        require(start < meta['group_count'] or start == 0, 'Page beyond calculation result')
        rows = []
        used = 0
        for index, data in enumerate(stream):
            if index < start:
                continue
            if len(rows) == limit:
                break
            row = parse(data)
            if meta['schema_version'] == LEDGER_RESULT and len(meta['sources']) == 1:
                row['source'].setdefault('file', next(iter(meta['sources'])))
                data = line(row)
            if used + len(data) > 26000:
                require(rows, 'One row exceeds the page budget')
                break
            rows.append(row)
            used += len(data)
        end = start + len(rows)
        more = end < meta['group_count']
        report = meta['schema_version'] in (DIFF_RESULT, LEDGER_RESULT)
        page = 'tabular_ledger_page_v1' if meta['schema_version'] == LEDGER_RESULT else 'tabular_difference_page_v1'
        return {'schema_version': page if report else 'tabular_group_page_v1', 'status': meta['status'], 'partial': meta['partial'],
                'review_required': meta['review_required'], 'safe_for_automatic_handoff': False,
                ('difference_count' if report else 'group_count'): meta['group_count'], 'matched_rows': meta['matched_rows'], 'start': start,
                ('differences' if report else 'groups'): rows,
                'sha256': expected, 'has_more': more,
                'next_arguments': ['--read-page', name, '--expected-sha256', expected, '--start', str(end), '--limit', str(limit)] if more else None}


def publish_pages(name, writer, summary, protected, cleanup):
    """Register ownership before exclusive creation; never clean a replacement file."""
    require(bare_name(name).endswith('.jsonl') and name not in protected, 'Use a new .jsonl task filename')
    require(summary['group_count'] == writer.count, 'Missing calculation output records')
    manifest = 'compute_cleanup_' + secrets.token_hex(12) + '.json'
    cleanup.plan_cleanup(manifest, files=(name,), protected=protected)
    opened = None
    digest = hashlib.sha256()
    try:
        with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
            opened = os.fstat(stream.fileno())
            for chunk in writer.chunks(summary):
                stream.write(chunk)
                digest.update(chunk)
            stream.flush()
            opened = os.fstat(stream.fileno())
        with verified_pages(name, digest.hexdigest()) as (_, stream):
            require(_identity(os.fstat(stream.fileno())) == _identity(opened), 'Paged calculation replaced')
        cleanup.seal_cleanup(manifest, outcome='stopped', verified=True, archive_status='not_required')
    except (ValueError, TypeError, RuntimeError, OSError):
        if opened is None:
            cleanup.seal_cleanup(manifest, outcome='failed', retain={name: 'exclusive creation failed'})
            cleanup.finalize_cleanup(manifest)
        elif os.path.lexists(name) and os.path.samestat(opened, os.lstat(name)) and os.lstat(name).st_nlink == 1:
            cleanup.finalize_failed_cleanup(manifest)
        else:
            raise ValueError('Uncertain page ownership; retain manifest '+manifest) from None
        raise
    if summary['schema_version'] in (DIFF_RESULT, LEDGER_RESULT):
        ledger = summary['schema_version'] == LEDGER_RESULT
        return {'schema_version': 'tabular_ledger_receipt_v1' if ledger else 'tabular_difference_receipt_v1',
                'result_schema': LEDGER_SCHEMA if ledger else DIFF_SCHEMA, 'result_file': name,
                'sha256': digest.hexdigest(), 'bytes': opened.st_size, 'cleanup_manifest': manifest, 'archive_status': 'not_required',
                'status': 'ok', 'partial': False, 'review_required': True, 'safe_for_automatic_handoff': False,
                'review_reasons': summary['review_reasons'], 'difference_count': writer.count, 'totals': summary['totals'],
                'next_arguments': ['--read-page', name, '--expected-sha256', digest.hexdigest()]}
    fields = ('status', 'partial', 'review_required', 'safe_for_automatic_handoff', 'review_reasons', 'matched_rows', 'group_count')
    return {'schema_version': 'tabular_group_receipt_v1', 'result_schema': SCHEMA, 'result_file': name,
            'sha256': digest.hexdigest(), 'bytes': opened.st_size, 'cleanup_manifest': manifest, 'archive_status': 'not_required',
            'reconciliation_status': summary['reconciliation']['status'], 'groups_checked': summary['reconciliation']['groups_checked'],
            'next_arguments': ['--read-page', name, '--expected-sha256', digest.hexdigest()],
            **{field: summary[field] for field in fields}}
