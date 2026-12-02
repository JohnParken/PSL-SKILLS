"""Compact JSON encoding and stateless continuation of page content."""
import base64
import binascii
from dataclasses import dataclass
import hashlib
import json
import re

REVISION = 3
MIN_BUDGET = 4096
MAX_BUDGET = 32768
DEFAULT_BUDGET = MAX_BUDGET
MAX_PAGES = 2000
PAGE_WORK = 8
CURSOR_LIMIT = 160


class RequestError(Exception):
    """An invalid selection, budget, or cursor."""


@dataclass(frozen=True)
class Position:
    document: int = 0
    page: int = 0
    block: int = 0
    offset: int = 0

    def next_page(self):
        return Position(self.document, self.page + 1)

    def next_document(self):
        return Position(self.document + 1)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'


def parse_ranges(value):
    if value is None:
        return ()
    if not re.fullmatch(r'[0-9,-]{1,128}', value):
        raise RequestError('invalid_page_range')
    pages = set()
    for token in value.split(','):
        if not re.fullmatch(r'[1-9][0-9]{0,3}(?:-[1-9][0-9]{0,3})?', token):
            raise RequestError('invalid_page_range')
        start, _, end = token.partition('-')
        first, last = int(start), int(end or start)
        if not first <= last <= MAX_PAGES:
            raise RequestError('invalid_page_range')
        pages.update(range(first, last + 1))
    return tuple(sorted(pages))


def cursor_for(fingerprint, position):
    data = [fingerprint, position.document, position.page, position.block, position.offset]
    return base64.urlsafe_b64encode(encode(data)).decode('ascii').rstrip('=')


def view_fingerprint(fingerprint, view):
    """Keep the revision-3 standard scope stable and isolate other projections."""
    if view == 'standard':
        return fingerprint
    return hashlib.sha256(encode([fingerprint, view])).hexdigest()


def read_cursor(cursor, fingerprint, documents):
    if cursor is None:
        return Position()
    if not re.fullmatch(rf'[A-Za-z0-9_-]{{1,{CURSOR_LIMIT}}}', cursor):
        raise RequestError('invalid_cursor')
    try:
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
    except (ValueError, binascii.Error) as exc:
        raise RequestError('invalid_cursor') from exc
    if (not isinstance(value, list) or len(value) != 5 or not isinstance(value[0], str)
            or not all(type(number) is int and 0 <= number <= 100000 for number in value[1:])
            or value[1] >= documents):
        raise RequestError('invalid_cursor')
    if value[0] != fingerprint:
        raise RequestError('cursor_scope_changed')
    position = Position(*value[1:])
    if cursor != cursor_for(fingerprint, position):
        raise RequestError('invalid_cursor')
    return position


def envelope(items, cursor=None):
    gaps = sum(bool(item.get('issues') or item.get('issue')) for item in items)
    failures = sum('issue' in item for item in items)
    status = 'partial' if gaps else 'ok'
    if items and failures == len(items):
        status = 'error'
    return {'status': status, 'items': items, 'next_cursor': cursor}


def fits(items, budget):
    # Reserve the longest token, plus the longest status spelling.
    trial = {'status': 'partial', 'items': items, 'next_cursor': 'x' * CURSOR_LIMIT}
    return len(encode(trial)) <= budget


def add_fragment(items, page, blocks, position, budget, view='standard'):
    """Return a fitted page fragment and the exact next position."""
    start, offset = position.block, position.offset
    if (start > len(blocks) or (start == len(blocks) and (offset or start))
            or (start < len(blocks) and offset >= len(blocks[start]))):
        raise RequestError('invalid_cursor')
    part = dict(page)
    part['content'] = []
    if start or offset:
        part['continued'] = True
    if offset and isinstance(blocks[start], str):
        part['text_continued'] = True
    if not fits([*items, part], budget):
        return None, position

    table = sum(isinstance(block, list) for block in blocks[:start])
    for block_index in range(start, len(blocks)):
        block = blocks[block_index]
        if isinstance(block, list):
            table += 1
        taken = fit_block(items, part, block, table, offset, budget, view)
        if taken < len(block) - offset:
            if not part['content']:
                return None, position
            return part, Position(position.document, position.page, block_index, offset + taken)
        offset = 0
    return part, position.next_page()


def fit_block(items, part, block, table, offset, budget, view='standard'):
    sparse_block = sparse_rows_for(block) if view == 'compact' and isinstance(block, list) else None

    def fragment(size):
        value = block[offset:offset + size]
        if isinstance(value, str):
            return value
        table_fragment = {'table': table, 'row': offset + 1, 'rows': value}
        if sparse_block is not None:
            sparse = sparse_block[offset:offset + size]
            if len(encode(sparse)) + len('sparse_rows') < len(encode(value)) + len('rows'):
                table_fragment = {'table': table, 'row': offset + 1, 'sparse_rows': sparse}
        return table_fragment

    content = part['content']
    content.append(fragment(len(block) - offset))
    if fits([*items, part], budget):
        return len(block) - offset

    low, high = 0, len(block) - offset - 1
    while low < high:
        middle = (low + high + 1) // 2
        content[-1] = fragment(middle)
        if fits([*items, part], budget):
            low = middle
        else:
            high = middle - 1
    if low:
        content[-1] = fragment(low)
    else:
        content.pop()
    return low


def sparse_rows_for(rows):
    """Encode row text and a position mask that distinguishes null and empty cells."""
    sparse = []
    for row in rows:
        mask = []
        values = []
        for value in row:
            if value is None:
                mask.append('-')
            elif value == '':
                mask.append('e')
            else:
                mask.append('v')
                values.append(value)
        sparse.append([''.join(mask), *values])
    return sparse
