"""Opt-in snapshot-bound cell views; never replace the legacy full read schema."""
import base64
import hashlib
import json
import os
import re
import stat
import unicodedata

MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_CHARS = 2 * 1024 * 1024
# Bump when projection ordering or interpretation changes; legacy cursors fail closed.
PROJECTION_REVISION = 3
MAX_OUTPUT_BYTES = 64 * 1024 * 1024


class WorksheetSelectionError(ValueError):
    """Return bounded exact labels from the workbook already open for reading."""

    def __init__(self, requested, sheet_names):
        display = ''.join(char if char.isprintable() else '�' for char in requested[:40])
        if len(requested) > 40:
            display += '…'
        super().__init__('Unknown worksheet: ' + display)
        self.requested = requested
        self.names = tuple(sheet_names)

    def receipt(self, *, max_chars=4096, max_bytes=4096):
        def comparable(name):
            return unicodedata.normalize('NFKC', name).strip().casefold()

        def without_suffix(name):
            return name.removesuffix('工作表') if name.endswith('工作表') else name.removesuffix('表')

        labels = [name for name in self.names if 1 <= len(name) <= 31 and name.isprintable()]
        match = comparable(self.requested)
        exact = [name for name in labels if comparable(name) == match]
        stem = without_suffix(match)
        related = [name for name in labels if stem and without_suffix(comparable(name)) == stem]
        suggestions = labels if len(self.names) == 1 else (exact or related)
        suggested = suggestions[0] if len(suggestions) == 1 else None
        result = {'status': 'failed', 'error_code': 'unknown_worksheet', 'output_written': False,
                  'message': str(self), 'available_sheets': [], 'available_sheets_omitted': len(self.names)}

        def fits():
            encoded = encode(result) + '\n'
            return len(encoded) <= max_chars and len(encoded.encode('utf-8')) <= max_bytes

        if suggested is not None:
            result['suggested_sheet'] = suggested
            if not fits():
                del result['suggested_sheet']
            labels = [suggested, *(name for name in labels if name != suggested)]
        for name in labels[:8]:
            result['available_sheets'].append(name)
            result['available_sheets_omitted'] -= 1
            if not fits():
                result['available_sheets'].pop()
                result['available_sheets_omitted'] += 1
        return result


def snapshot(path):
    """Read one bounded regular-file snapshot for both parsing and fingerprinting."""
    with open(path, 'rb') as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_SOURCE_BYTES:
            raise ValueError('Read view requires a regular file within 128 MiB')
        data = handle.read(before.st_size + 1)
        after = os.fstat(handle.fileno())
    if len(data) != before.st_size or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('Input changed during snapshot read')
    return data


def coordinates(ref):
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', ref)
    if not match:
        raise ValueError('Expected uppercase A1 cell reference')
    col = 0
    for char in match[1]:
        col = col * 26 + ord(char) - 64
    row = int(match[2])
    if col > 16384 or row > 1048576:
        raise ValueError('Cell reference outside XLSX limits')
    return row, col


def bounds(value):
    if value is None:
        return None
    parts = value.split(':')
    if len(parts) not in (1, 2):
        raise ValueError('Range requires A1 or A1:B2')
    top, left = coordinates(parts[0])
    bottom, right = coordinates(parts[-1])
    if top > bottom or left > right:
        raise ValueError('Range endpoints are reversed')
    return top, left, bottom, right


def encode(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False, separators=(',', ':'))


def read_view(book, data, *, summary=False, sheet=None, cell_range=None, page_size=200, cursor=None,
              max_chars=12000, max_bytes=None):
    """Return a valid bounded JSON projection in deterministic sheet/row/column order."""
    if (not 1 <= page_size <= 10000 or not 512 <= max_chars <= MAX_OUTPUT_CHARS
            or (max_bytes is not None and (type(max_bytes) is not int or not 512 <= max_bytes <= MAX_OUTPUT_BYTES))):
        raise ValueError('page-size must be 1..10000; max-output-chars must be 512..2097152 and max-output-bytes must be 512..67108864')
    if summary and (cell_range or cursor):
        raise ValueError('summary cannot be combined with range or cursor')
    if cell_range and sheet is None:
        raise ValueError('range requires an explicit sheet')
    area = bounds(cell_range)
    sheets = book.inspect()['sheets']
    if sheet is not None and not any(item['name'] == sheet for item in sheets):
        raise WorksheetSelectionError(sheet, (item['name'] for item in sheets))
    selected = [item for item in sheets if sheet is None or item['name'] == sheet]
    digest = hashlib.sha256(data).hexdigest()
    scope = {'sheet': sheet, 'range': cell_range, 'page_size': page_size, 'max_bytes': max_bytes}
    binding = hashlib.sha256(encode(scope).encode()).hexdigest()
    start = 0
    if cursor is not None:
        try:
            if len(cursor) > 1024:
                raise ValueError()
            token = json.loads(base64.b64decode(cursor.encode('ascii'), altchars=b'-_', validate=True))
            if (set(token) != {'sha256', 'scope', 'next', 'revision'} or type(token['revision']) is not int
                    or token['revision'] != PROJECTION_REVISION
                    or token['sha256'] != digest or token['scope'] != binding):
                raise ValueError()
            start = token['next']
            if type(start) is not int or start < 0:
                raise ValueError()
        except (ValueError, TypeError, UnicodeError, KeyError) as exc:
            raise ValueError('Invalid or legacy cursor, or source/options/projection changed; restart the read') from exc
    result = {'schema_version': 'xlsx_read_view_v1', 'status': 'ok', 'mode': 'summary' if summary else 'cells',
              'source_sha256': digest, 'projection_revision': PROJECTION_REVISION, 'scope': scope, 'date_system': book.inspect()['date_system'],
              'formula_caches': 'stored and unverified; no calculation', 'implicit_cells': 'not materialized',
              'sheets': [{'name': item['name'], 'stored_cells': len(item['cells'])} for item in selected]}
    if summary:
        result.update(coverage='overview_only_no_cell_values', truncated=False, next_cursor=None)
        text = encode(result) + '\n'
        if len(text) > max_chars or (max_bytes is not None and len(text.encode('utf-8')) > max_bytes):
            raise ValueError('Summary exceeds output budget; select one sheet or increase max-output-chars/max-output-bytes')
        return result
    entries = []
    for item in selected:
        for ref in sorted(item['cells'], key=coordinates):
            row, col = coordinates(ref)
            if area and not (area[0] <= row <= area[2] and area[1] <= col <= area[3]):
                continue
            entries.append({'sheet': item['name'], 'cell': ref, 'data': item['cells'][ref]})
    if start > len(entries):
        raise ValueError('Cursor exceeds selected stored cells')
    result.update(coverage='selected_stored_cells_only', total_items=len(entries), start=start, items=[])
    def finish(end):
        more = end < len(entries)
        result.update(returned_items=end - start, truncated=more, next_cursor=None)
        if more:
            raw = encode({'sha256': digest, 'scope': binding, 'next': end, 'revision': PROJECTION_REVISION}).encode()
            result['next_cursor'] = base64.urlsafe_b64encode(raw).decode()
    def variable_size():
        # Cursor is generated URL-safe ASCII, so JSON adds exactly two quotes.
        token_chars = 4 if result['next_cursor'] is None else len(result['next_cursor']) + 2
        return len(str(result['returned_items'])) + (4 if result['truncated'] else 5) + token_chars
    finish(start)
    initial_size = len(encode(result)) + 1
    fixed_size = initial_size - variable_size()
    initial_bytes = len((encode(result) + '\n').encode('utf-8'))
    fixed_bytes = initial_bytes - variable_size()
    if initial_size > max_chars or (max_bytes is not None and initial_bytes > max_bytes):
        raise ValueError('View metadata exceeds output budget')
    item_size = item_bytes = 0
    for index in range(start, min(len(entries), start + page_size)):
        entry = entries[index]
        encoded_entry = encode(entry)
        encoded_size = len(encoded_entry)
        encoded_bytes = len(encoded_entry.encode('utf-8'))
        finish(index + 1)
        count = index + 1 - start
        projected_size = fixed_size + variable_size() + item_size + encoded_size + max(0, count - 1)
        projected_bytes = fixed_bytes + variable_size() + item_bytes + encoded_bytes + max(0, count - 1)
        if projected_size > max_chars or (max_bytes is not None and projected_bytes > max_bytes):
            finish(index)
            if index == start:
                raise ValueError('Single cell exceeds output budget; increase max-output-chars/max-output-bytes or narrow range')
            break
        result['items'].append(entry)
        item_size += encoded_size
        item_bytes += encoded_bytes
    # The actual canonical encoder remains the authoritative final budget check.
    text = encode(result) + '\n'
    if len(text) > max_chars or (max_bytes is not None and len(text.encode('utf-8')) > max_bytes):
        raise ValueError('Final view exceeds output budget')
    return result
