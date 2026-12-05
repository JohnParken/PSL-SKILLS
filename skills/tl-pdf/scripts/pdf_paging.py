"""Compact JSON encoding and stateless continuation of page content."""
import base64
import binascii
from dataclasses import dataclass
import hashlib
import json
import re

REVISION = 7
MIN_BUDGET = 4096
MAX_BUDGET = 32768
DEFAULT_BUDGET = MAX_BUDGET
MAX_PAGES = 2000
PAGE_WORK = 8
CURSOR_LIMIT = 184


class RequestError(Exception):
    """An invalid selection, budget, or cursor."""


class ProjectedRows(list):
    """Table rows with independently bounded evidence for their layout."""

    def __init__(self, rows):
        super().__init__(rows)
        self.details = {}
        self.column_spans = ()


class AlignedRows(ProjectedRows):
    """Table rows inferred from text alignment."""


class OCRText(str):
    """Text recognized from the rasterized page."""


@dataclass(frozen=True)
class Position:
    """Position of the next document, page, and content fragment in a resumable read."""
    document: int = 0
    page: int = 0
    block: int = 0
    offset: int = 0
    result_digest: str = ''

    def next_page(self):
        """Return the position at the next page in the same document."""
        return Position(self.document, self.page + 1)

    def next_document(self):
        """Return the position at the first page of the next document."""
        return Position(self.document + 1)


def encode(value):
    """Serialize a value as compact UTF-8 JSON followed by a newline."""
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'


def parse_ranges(value):
    """Parse one-based physical page numbers and ranges into a sorted tuple."""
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
    """Encode a fingerprinted read position as an opaque URL-safe cursor."""
    data = [fingerprint, position.document, position.page, position.block, position.offset]
    if position.result_digest:
        data.append(position.result_digest)
    return base64.urlsafe_b64encode(encode(data)).decode('ascii').rstrip('=')


def view_fingerprint(fingerprint, view):
    """Keep the standard scope stable and isolate other projections."""
    if view == 'standard':
        return fingerprint
    return hashlib.sha256(encode([fingerprint, view])).hexdigest()


def read_cursor(cursor, fingerprint, documents):
    """Decode and validate a cursor against the request fingerprint and document count."""
    if cursor is None:
        return Position()
    if not re.fullmatch(rf'[A-Za-z0-9_-]{{1,{CURSOR_LIMIT}}}', cursor):
        raise RequestError('invalid_cursor')
    try:
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
    except (ValueError, binascii.Error) as exc:
        raise RequestError('invalid_cursor') from exc
    if not isinstance(value, list) or len(value) not in (5, 6):
        raise RequestError('invalid_cursor')
    numbers = value[1:5]
    if any(isinstance(number, bool) or not isinstance(number, int) or not 0 <= number <= 100000 for number in numbers):
        raise RequestError('invalid_cursor')
    if not isinstance(value[0], str) or numbers[0] >= documents:
        raise RequestError('invalid_cursor')
    if len(value) == 6:
        result_digest = value[5]
        if not isinstance(result_digest, str) or not re.fullmatch(r'[a-f0-9]{24}', result_digest):
            raise RequestError('invalid_cursor')
    if value[0] != fingerprint:
        raise RequestError('cursor_scope_changed')
    position = Position(*value[1:])
    if cursor != cursor_for(fingerprint, position):
        raise RequestError('invalid_cursor')
    return position


def envelope(items, cursor=None):
    """Build the response wrapper with status, items, and a continuation cursor."""
    gaps = sum(bool(item.get('issues') or item.get('issue')) for item in items)
    failures = sum('issue' in item for item in items)
    status = 'partial' if gaps else 'ok'
    if items and failures == len(items):
        status = 'error'
    return {'status': status, 'items': items, 'next_cursor': cursor}


def fits(items, budget):
    # Reserve the longest token, plus the longest status spelling.
    """Check the encoded response size with room for a maximum-length cursor."""
    trial = {'status': 'partial', 'items': items, 'next_cursor': 'x' * CURSOR_LIMIT}
    return len(encode(trial)) <= budget


def add_fragment(items, page, blocks, position, budget, view='standard'):
    """Return a fitted page fragment and the exact next position."""
    start, offset = position.block, position.offset
    if (start > len(blocks) or (start == len(blocks) and (offset or start))
            or (start < len(blocks) and offset >= block_length(blocks[start]))):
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
        if taken < block_length(block) - offset:
            if not part['content']:
                return None, position
            return part, Position(position.document, position.page, block_index, offset + taken)
        offset = 0
    return part, position.next_page()


def block_length(block):
    """Return the row count or the single-item count for a content block."""
    return 1 if isinstance(block, dict) else len(block)


def fit_block(items, part, block, table, offset, budget, view='standard'):
    """Append the largest content fragment that fits the response byte budget."""
    if isinstance(block, dict):
        part['content'].append(block)
        if fits([*items, part], budget):
            return 1
        part['content'].pop()
        return 0
    sparse_block = sparse_rows_for(block) if view == 'compact' and isinstance(block, list) else None

    def fragment(size):
        value = block[offset:offset + size]
        if isinstance(block, OCRText):
            return {'ocr': value}
        if isinstance(value, str):
            return value
        table_fragment = {'table': table, 'row': offset + 1, 'rows': value}
        if sparse_block is not None:
            sparse = sparse_block[offset:offset + size]
            if len(encode(sparse)) + len('sparse_rows') < len(encode(value)) + len('rows'):
                table_fragment = {'table': table, 'row': offset + 1, 'sparse_rows': sparse}
        if isinstance(block, AlignedRows):
            table_fragment['source'] = 'aligned_text'
        if offset == 0 and isinstance(block, ProjectedRows) and block.details:
            table_fragment.update(block.details)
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
