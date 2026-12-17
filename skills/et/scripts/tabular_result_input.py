"""Read a versioned tabular handoff with exact business keys and file identity."""
import hashlib
import json
import os
import re
import stat

MAX_RESULT_BYTES = 16 * 1024 * 1024
RESULT_SCHEMA = 'tabular_compute_result_v1'


def diagnostic_name(value):
    """Display only bounded labels, without paths, markup or control characters."""
    if (isinstance(value, str) and 1 <= len(value) <= 64 and value.strip()
            and all(char.isalnum() or char in ' _-.' for char in value)):
        return repr(value)
    return '<redacted>'


def encode_key(values):
    """Encode a business key without losing its field order or leading zeros."""
    components = list(values)
    if not all(value is None or type(value) in (str, int, bool) for value in components):
        raise ValueError('Invalid business key component')
    return json.dumps(components, ensure_ascii=False, separators=(',', ':'))


def unique_object(items):
    """Refuse duplicate keys in machine-readable inputs."""
    result = {}
    for name, value in items:
        if name in result:
            raise ValueError('Duplicate JSON member')
        result[name] = value
    return result


def bare_name(name):
    """Accept a single task-directory filename."""
    if (not isinstance(name, str) or not name or name in ('.', '..')
            or any(char in name for char in '/\\:\0') or any(ord(char) < 32 for char in name)):
        raise ValueError('Expected a bare task filename')
    return name


def require_handoff(result):
    """Block review-only results, including earlier v1 results with nested flags."""
    checks = result.get('reconciliation', {})
    quality = result.get('business_quality', {})
    if (not isinstance(checks, dict) or not isinstance(quality, dict)
            or result.get('safe_for_automatic_handoff', True) is not True
            or result.get('review_required', False) is not False or result.get('review_reasons')
            or checks.get('status', 'balanced') != 'balanced'
            or checks.get('review_required', False) is not False
            or quality.get('review_required', False) is not False
            or any(quality.get(key) for key in ('key_blank_rows', 'key_unknown_rows', 'required_blank_rows',
                                               'required_unknown_rows', 'filter_unknown_rows', 'group_unknown_rows'))):
        raise ValueError('Business review required before automatic handoff. Check the source fields and recompute')


def load_result(filename, expected_sha256):
    """Read and validate a complete handoff before planning document changes."""
    if not isinstance(expected_sha256, str) or not re.fullmatch('[a-f0-9]{64}', expected_sha256):
        raise ValueError('A valid calculation result SHA-256 is required')
    try:
        fd = os.open(bare_name(filename), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise OSError(exc.errno, 'Cannot open result_file safely. Check the bare filename in the task directory') from None
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_RESULT_BYTES:
            raise ValueError('Expected a bounded regular single-link calculation result')
        raw = stream.read(MAX_RESULT_BYTES + 1)
        after = os.fstat(stream.fileno())
    if (len(raw) != before.st_size or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns
            or hashlib.sha256(raw).hexdigest() != expected_sha256):
        raise ValueError('Calculation result SHA-256 or file identity mismatch')
    try:
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
    except RecursionError:
        raise ValueError('Calculation result nesting exceeds supported bounds') from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError('result_file must contain valid UTF-8 JSON. Export the calculation result again') from None
    if not isinstance(result, dict) or result.get('schema_version') != RESULT_SCHEMA:
        raise ValueError(f'Expected schema_version={RESULT_SCHEMA}. Use the original compute result JSON')
    status = result.get('status')
    if status == 'partial' or result.get('partial') is True:
        raise ValueError(
            'Calculation result is partial (source coverage or formula caches may be incomplete). '
            'Stop automatic fill and publication. Check sources and unavailable, then report the gaps to the user'
        )
    if status != 'ok':
        label = repr(status) if status in ('error', 'failed', 'rejected', 'incomplete') else (
            'missing' if 'status' not in result else '<unrecognized>')
        raise ValueError(f'Calculation result status is {label}. Obtain an ok compute result before filling')
    if result.get('partial', False) is not False:
        raise ValueError('Calculation result partial must be false when supplied. Use the original compute result JSON')
    require_handoff(result)
    names, records = result.get('key_fields'), result.get('by_key')
    if (not isinstance(names, list) or not 1 <= len(names) <= 16
            or not all(isinstance(name, str) and name for name in names)
            or len(set(names)) != len(names) or not isinstance(records, dict) or len(records) > 10000):
        raise ValueError('Expected a valid business key index')
    for key, record in records.items():
        try:
            components = json.loads(key)
        except (ValueError, RecursionError) as exc:
            raise ValueError('Invalid business key encoding') from exc
        if not isinstance(components, list) or len(components) != len(names) or encode_key(components) != key:
            raise ValueError('Invalid business key encoding')
        values = record.get('values') if isinstance(record, dict) else None
        if not isinstance(values, dict):
            raise ValueError('Invalid keyed calculation record')
        for metric in values.values():
            if (not isinstance(metric, dict) or set(metric) != {'raw', 'display'}
                    or type(metric['raw']) not in (str, int, bool, type(None))
                    or type(metric['display']) not in (str, type(None))):
                raise ValueError('Invalid calculation metric value')
    return result
