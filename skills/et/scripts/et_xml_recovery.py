# SPDX-License-Identifier: MIT
"""Conservative SpreadsheetML repair plans. All reconstructed bytes require normal validation."""
from dataclasses import dataclass, replace
import re
from xml.parsers import expat

from wps_ooxml import MAX_XML_BYTES, MAX_XML_DEPTH, is_security_error

NO_ELEMENTS = 3  # Expat XML_ERROR_NO_ELEMENTS
INVALID_TOKEN = 4  # Expat XML_ERROR_INVALID_TOKEN
MAX_SCALAR_REPAIRS = 8
MAX_REPARSE_BYTES = MAX_XML_BYTES * (MAX_SCALAR_REPAIRS * 2 + 1)
SCALAR_REPAIR_ACTIONS = frozenset(('xml_scalar_isolated', 'xml_scalars_isolated'))
_FORBIDDEN = re.compile(br'<!\s*(?:DOCTYPE|ENTITY)', re.IGNORECASE)
_ENCODING = re.compile(br'^\s*<\?xml\s+[^?]*\bencoding\s*=\s*["\']([^"\']+)', re.IGNORECASE)


class ReparseBudget:
    """Bound all Expat location and verification passes for one damaged XML part."""

    def __init__(self):
        """Start an empty per-part reparse byte budget."""
        self.bytes_used = 0

    def can_charge(self, amount, reserve=0):
        """Return whether a pass and its reserved fallback fit the byte limit."""
        return amount + reserve <= MAX_REPARSE_BYTES - self.bytes_used

    def charge(self, data):
        """Charge one full XML pass and report whether it fit."""
        amount = len(data)
        if not self.can_charge(amount):
            return False
        self.bytes_used += amount
        return True


@dataclass(frozen=True)
class Repair:
    """Only a closed section or individually isolated bad scalar can narrow risk."""

    data: bytes
    action: str
    lost_cell: str = ''
    lost_string: int = -1
    prefix_end: int = -1
    prefix_suffix: bytes = b''
    lost_scalars: tuple = ()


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
    return Repair(
        raw[:tag_end + 1] + raw[closing:], 'xml_scalar_isolated', ref,
        ordinal if not ref else -1,
        lost_scalars=((ref, -1),) if ref else (('', ordinal),))


def repair_xml(raw, failure, root, *, reparse_budget=None):
    """Locate complete records with Expat. Never search for tags in untrusted text."""
    if not isinstance(failure.__cause__, expat.ExpatError) or len(raw) > MAX_XML_BYTES:
        return None
    if reparse_budget is not None and not reparse_budget.charge(raw):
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


def _prefix_repair(repair):
    if repair.prefix_end < 0:
        return None
    return Repair(repair.data[:repair.prefix_end] + repair.prefix_suffix,
                  'xml_complete_prefix')


def _merge_scalar_repairs(first, following, count):
    lost = tuple(dict.fromkeys(first.lost_scalars + following.lost_scalars))
    cells = tuple(cell for cell, _index in lost if cell)
    strings = tuple(index for _cell, index in lost if index >= 0)
    action = 'xml_scalar_isolated' if count == 1 else 'xml_scalars_isolated'
    return replace(
        following, action=action, lost_cell=cells[0] if cells else '',
        lost_string=strings[0] if strings else -1, lost_scalars=lost,
        prefix_end=first.prefix_end,
        prefix_suffix=first.prefix_suffix)


def validate_repair(repair, budget, parse, *, root=None, reparse_budget=None):
    """Verify repairs; fall back before the first loss if a later scalar is unsafe."""
    reparse_budget = reparse_budget or ReparseBudget()
    prefix = _prefix_repair(repair)
    current = repair
    scalar_count = 1 if repair.action == 'xml_scalar_isolated' else 0

    while True:
        reserve = len(prefix.data) if prefix is not None else 0
        if not reparse_budget.can_charge(len(current.data), reserve):
            if prefix is None:
                raise ValueError('XML repair reparse byte limit exceeded')
            if not reparse_budget.charge(prefix.data):
                raise ValueError('XML repair reparse byte limit exceeded')
            return parse(prefix.data, budget=budget), prefix
        reparse_budget.charge(current.data)
        try:
            return parse(current.data, budget=budget), current
        except ValueError as exc:
            if is_security_error(exc) or 'limit' in str(exc).lower():
                raise
            if root is None or scalar_count >= MAX_SCALAR_REPAIRS:
                if prefix is None:
                    raise
                if not reparse_budget.charge(prefix.data):
                    raise ValueError('XML repair reparse byte limit exceeded') from exc
                return parse(prefix.data, budget=budget), prefix
            # Reserve both the next Expat locator pass and its parse, plus the
            # original prefix fallback, before spending bytes on another pass.
            next_passes = 2 * len(current.data) + reserve
            if not reparse_budget.can_charge(next_passes):
                if prefix is None:
                    raise ValueError('XML repair reparse byte limit exceeded') from exc
                if not reparse_budget.charge(prefix.data):
                    raise ValueError('XML repair reparse byte limit exceeded') from exc
                return parse(prefix.data, budget=budget), prefix
            following = repair_xml(
                current.data, exc, root, reparse_budget=reparse_budget)
            if following is None or following.action != 'xml_scalar_isolated':
                if prefix is None:
                    raise
                if not reparse_budget.charge(prefix.data):
                    raise ValueError('XML repair reparse byte limit exceeded') from exc
                return parse(prefix.data, budget=budget), prefix
            scalar_count += 1
            current = _merge_scalar_repairs(current, following, scalar_count)


def recover_strings(raw, exc, budget, parse):
    """Return only a revalidated, position-preserving shared string tree."""
    if is_security_error(exc) or 'limit' in str(exc).lower():
        raise exc
    reparse_budget = ReparseBudget()
    repair = repair_xml(raw, exc, 'sst', reparse_budget=reparse_budget)
    if repair is None:
        return None, None
    try:
        return validate_repair(
            repair, budget, parse, root='sst', reparse_budget=reparse_budget)
    except ValueError as retry:
        if is_security_error(retry) or 'limit' in str(retry).lower():
            raise
        return None, None
