# SPDX-License-Identifier: MIT
"""Conservative SpreadsheetML repair plans. All reconstructed bytes require normal validation."""
from dataclasses import dataclass, replace
import re
from xml.parsers import expat

from wps_ooxml import MAX_XML_BYTES, MAX_XML_DEPTH, is_security_error

NO_ELEMENTS = 3  # Expat XML_ERROR_NO_ELEMENTS
INVALID_TOKEN = 4  # Expat XML_ERROR_INVALID_TOKEN
_FORBIDDEN = re.compile(br'<!\s*(?:DOCTYPE|ENTITY)', re.IGNORECASE)
_ENCODING = re.compile(br'^\s*<\?xml\s+[^?]*\bencoding\s*=\s*["\']([^"\']+)', re.IGNORECASE)


@dataclass(frozen=True)
class Repair:
    """Only a closed data section, or an individually isolated bad scalar, can narrow risk."""

    data: bytes
    action: str
    lost_cell: str = ''
    lost_string: int = -1
    prefix_end: int = -1
    prefix_suffix: bytes = b''


def _local(name):
    return name.rsplit(':', 1)[-1]


def _scalar(raw, stack, ordinal, position, root):
    """Quarantine an invalid character inside a single ordinary text node, never an attribute."""
    path = tuple(_local(name) for name, _, _ in stack)
    if root == 'sst':
        if path not in (('sst', 'si', 't'), ('sst', 'si', 'r', 't')):
            return None
        ref = ''
    else:
        if path[:4] != ('worksheet', 'sheetData', 'row', 'c') or path[4:] not in (('v',), ('is', 't'), ('is', 'r', 't')):
            return None
        ref = stack[3][2]
        if not re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,6}', ref):
            return None
    name, start, _ = stack[-1]
    tag_end = raw.find(b'>', start, position + 1)
    closing = raw.find(b'<', position)
    if tag_end < 0 or closing < 0 or b'<' in raw[tag_end + 1:position]:
        return None
    if not raw.startswith(b'</' + name.encode() + b'>', closing):
        return None
    # Never retain a damaged scalar as a new empty or partially cleaned business value.
    if not re.fullmatch(br'<[^<>\s]+(?:\s+xml:space=["\'](?:preserve|default)["\'])?\s*>', raw[start:tag_end + 1]):
        return None
    return Repair(raw[:tag_end + 1] + raw[closing:], 'xml_scalar_isolated', ref, ordinal if not ref else -1)


def repair_xml(raw, failure, root):
    """Locate complete records with Expat. Never search for tags in untrusted text."""
    if not isinstance(failure.__cause__, expat.ExpatError) or len(raw) > MAX_XML_BYTES:
        return None
    declaration = _ENCODING.match(raw.removeprefix(b'\xef\xbb\xbf'))
    if b'\0' in raw or _FORBIDDEN.search(raw) or (declaration and declaration[1].lower() not in (b'utf8', b'utf-8', b'us-ascii', b'ascii')):
        return None
    parser = expat.ParserCreate()
    stack = []
    checkpoint = (-1, [])
    ordinal = -1
    data_closed = False

    def reject(*_args):
        raise ValueError('DTD and entity declarations are forbidden')

    def start(name, attrs):
        nonlocal ordinal
        if len(stack) >= MAX_XML_DEPTH:
            raise ValueError('XML depth limit exceeded')
        if len(stack) == 1:
            ordinal += 1
        stack.append((name, parser.CurrentByteIndex, attrs.get('r', '')))

    def end(name):
        nonlocal checkpoint, data_closed
        if len(stack) <= 4:
            path = tuple(_local(item[0]) for item in stack)
            if path in (('sst', 'si'), ('worksheet', 'sheetData', 'row', 'c'),
                        ('worksheet', 'sheetData', 'row'), ('worksheet', 'sheetData')):
                pos = parser.CurrentByteIndex
                if raw.startswith(b'</' + name.encode(), pos):
                    pos = raw.index(b'>', pos) + 1
                checkpoint = (pos, [item[0] for item in stack[:-1]])
                data_closed = path == ('worksheet', 'sheetData')
        stack.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as error:
        if not stack or _local(stack[0][0]) != root:
            return None
        pos, parents = checkpoint
        suffix = b''.join(b'</' + name.encode() + b'>' for name in reversed(parents))
        if error.code == INVALID_TOKEN:
            isolated = _scalar(raw, stack, ordinal, parser.ErrorByteIndex, root)
            if isolated:
                return replace(isolated, prefix_end=pos, prefix_suffix=suffix)
        if pos < 0:
            return None
        if len(stack) == 1 and error.code == NO_ELEMENTS and parser.ErrorByteIndex == len(raw) and (root == 'sst' or data_closed):
            return Repair(raw + b'</' + stack[0][0].encode() + b'>', 'xml_root_closed')
        return Repair(raw[:pos] + suffix, 'xml_complete_prefix')
    return None


def validate_repair(repair, budget, parse):
    """On a second syntax error, keep only the already closed prefix preceding the first loss."""
    try:
        return parse(repair.data, budget=budget), repair
    except ValueError as exc:
        if repair.prefix_end < 0 or is_security_error(exc) or 'limit' in str(exc).lower():
            raise
    prefix = Repair(repair.data[:repair.prefix_end] + repair.prefix_suffix, 'xml_complete_prefix')
    return parse(prefix.data, budget=budget), prefix


def recover_strings(raw, exc, budget, parse):
    """Return only a revalidated, position-preserving shared string tree."""
    if is_security_error(exc) or 'limit' in str(exc).lower():
        raise exc
    repair = repair_xml(raw, exc, 'sst')
    if repair is None:
        return None, None
    try:
        return validate_repair(repair, budget, parse)
    except ValueError as retry:
        if is_security_error(retry) or 'limit' in str(retry).lower():
            raise
        return None, None
