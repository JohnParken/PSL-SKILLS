# SPDX-License-Identifier: MIT
"""Locate conservative, address-preserving quarantine boundaries with Expat."""
import re
from xml.parsers import expat

from tabular_sumrefs import _parse_cell

MAX_BYTES = 16 * 1024 * 1024
MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
CELL = ('worksheet', 'sheetData', 'row', 'c')
PLAIN = re.compile(br'<c\s+(?:[rst]=(?:"[^"<>]*"|\'[^\'<>]*\')\s*)+>')
BAD = re.compile(br'[\x01-\x08\x0b\x0c\x0e-\x1f]')


def _reject(*_args):
    raise ValueError('DTD/entity declarations are not supported')


def _ordinary(raw, start, stop):
    """Never remove extension nodes, formula groups, markup declarations or other records."""
    head = PLAIN.match(raw, start, stop)
    return head and stop-start <= 65536 and re.fullmatch(
        br'(?:[^<]|</?(?:v|is|t)>)*', raw[head.end():stop])


def _locate(raw, *, stream):
    parser = expat.ParserCreate(namespace_separator='}')
    parser.StartDoctypeDeclHandler = _reject
    parser.EntityDeclHandler = _reject
    parser.ExternalEntityRefHandler = _reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    stack = []
    opened = []
    candidates = []
    edits = []
    previous = (-1, -1, None)
    nodes = 0

    def start(name, attrs):
        nonlocal nodes
        nodes += 1
        if len(stack) >= 128 or nodes > 2000000 or len(attrs) > 128:
            raise ValueError('XML isolation scan limits exceeded')
        tag = name[len(MAIN):] if name.startswith(MAIN) else None
        pos = parser.CurrentByteIndex
        if tag == 'c' and tuple(stack) in (CELL, CELL+('v',)):
            begin, ref = opened[3]
            first, second = _parse_cell(ref), _parse_cell(attrs.get('r', ''))
            if (first and second and first[2] == second[2] and first[1] < second[1]
                    and str(first[2]) == opened[2][1] and _ordinary(raw, begin, pos)):
                candidates.append((begin, pos, ref))
        stack.append(tag)
        opened.append((pos, attrs.get('r', '')))

    def end(_name):
        nonlocal previous
        if stream and len(stack) == 4 and tuple(stack) == CELL:
            pos = parser.CurrentByteIndex
            begin, ref = opened[-1]
            stop = pos+4 if raw.startswith(b'</c>', pos) else pos
            current = (begin, stop, ref)
            if (previous[2] == ref and _parse_cell(ref) and not raw[previous[1]:begin].strip()
                    and _ordinary(raw, begin, stop-4) and _ordinary(raw, previous[0], previous[1]-4)):
                if raw[previous[0]:previous[1]] == raw[begin:stop]:
                    edits.append((begin, stop, ref, 'identical'))
                else:
                    edits.append((previous[0], stop, ref, 'conflict'))
            previous = current
        stack.pop()
        opened.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as error:
        pos = parser.ErrorByteIndex
        path = tuple(stack)
        if error.code == 7 and raw.startswith(b'</row>', pos-2) and len(candidates) == 1 and path in (CELL, CELL+('v',)):
            return [(*candidates[0], 'unclosed')]
        if path[:4] != CELL or candidates or path[4:] not in ((), ('v',), ('is', 't')):
            return []
        begin, ref = opened[3]
        location = _parse_cell(ref)
        if not location or str(location[2]) != opened[2][1] or ref != location[0]+str(location[2]):
            return []
        if error.code == 7 and raw.startswith(b'</c>', pos-2):
            stop = pos+2
        elif error.code == 7 and raw.startswith(b'</row>', pos-2):
            stop = pos-2
        elif stream and error.code == 4 and BAD.match(raw, pos) and path[4:]:
            # Only consume a complete scalar with the exact closing sequence.
            closing = b'</v></c>' if path[-1] == 'v' else b'</t></is></c>'
            last = raw.find(b'<', pos)
            if last < 0 or not raw.startswith(closing, last):
                return []
            stop = last+len(closing)
        else:
            return []
        if _ordinary(raw, begin, stop-4 if raw.startswith(b'</c>', stop-4) else stop):
            return [(begin, stop, ref, 'unclosed' if error.code == 7 else 'damaged_scalar')]
        return []
    return edits


def isolate(raw, *, stream=False):
    """Replace a proven bad record with an error slot, then require normal parser validation."""
    if len(raw) > MAX_BYTES or b'\0' in raw or re.search(br'<!\s*(?:DOCTYPE|ENTITY)', raw, re.I):
        return raw, []
    if raw.lstrip(b'\xef\xbb\xbf').startswith(b'<?xml'):
        declaration = raw[:raw.find(b'?>')+2]
        if b'encoding' in declaration and not re.search(br"""encoding\s*=\s*["'](?:utf-8|us-ascii)["']""", declaration, re.I):
            return raw, []
    current = raw
    notes = []
    for _ in range(8):
        plans = _locate(current, stream=stream)
        if not plans:
            break
        if len(plans) > 1024:
            return raw, []
        chunks = []
        cursor = 0
        for start, stop, ref, kind in plans:
            if start < cursor or not re.fullmatch('[A-Z]{1,3}[1-9][0-9]{0,6}', ref):
                return raw, []
            chunks.append(current[cursor:start])
            if kind != 'identical':
                chunks.append(f'<c r="{ref}" t="e"><v>#VALUE!</v></c>'.encode())
            notes.append((ref, kind))
            cursor = stop
        current = b''.join(chunks) + current[cursor:]
        if len(current) > MAX_BYTES:
            return raw, []
        if plans[0][-1] in ('identical', 'conflict'):
            break
    return current, notes
