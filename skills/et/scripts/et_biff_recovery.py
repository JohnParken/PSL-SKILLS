# SPDX-License-Identifier: MIT
"""Conservative BIFF8 worksheet-boundary recovery helpers."""
from wps_biff8_records import bof

BOF = 0x0809
EOF = 0x000A
WORKSHEET = 0x0010
VALID_SUBSTREAM_TYPES = {0x0005, WORKSHEET, 0x0020, 0x0040, 0x0100}


def _substream_type(record):
    """Return a validated BIFF8 BOF substream type, or ``None``."""
    if record[1] != BOF or len(record[2]) != 16:
        return None
    substream_type = int.from_bytes(record[2][2:4], 'little')
    if substream_type not in VALID_SUBSTREAM_TYPES:
        return None
    try:
        bof(record, substream_type)
    except ValueError:
        return None
    return substream_type


def _scan_segment(records, start):
    """Return one balanced framed BIFF8 substream's exclusive end."""
    if not 0 <= start < len(records):
        return None
    substream_type = _substream_type(records[start])
    if substream_type is None:
        return None
    depth = 1
    nested = False
    legal = True
    for index in range(start + 1, len(records)):
        _offset, kind, payload = records[index]
        if kind == BOF:
            if _substream_type(records[index]) is None:
                return None
            nested = True
            depth += 1
        elif kind == EOF:
            if payload:
                legal = False
            depth -= 1
            if depth == 0:
                return {'start': start, 'end': index + 1,
                        'type': substream_type, 'nested': nested,
                        'legal': legal}
    return None


def _top_level_segments(records, start=0):
    """List complete top-level BIFF8 substreams in a framed slice."""
    segments = []
    index = start
    while index < len(records):
        if records[index][1] != BOF:
            index += 1
            continue
        segment = _scan_segment(records, index)
        if segment is None:
            break
        segments.append(segment)
        index = segment['end']
    return segments


def _worksheet_segments(records, start=0):
    """List complete top-level worksheet substreams in a framed slice."""
    return [segment for segment in _top_level_segments(records, start)
            if segment['type'] == WORKSHEET and segment['legal']
            and not segment['nested']]


def _overlaps_binding(records, candidate, owner, bounds, offset_index,
                      segments_by_start):
    """Reject candidates that conflict with any other declared binding."""
    start = candidate['start']
    end = candidate['end']
    first_offset = records[start][0]
    _last_offset, _last_kind, last_payload = records[end - 1]
    end_offset = records[end - 1][0] + 4 + len(last_payload)
    for other in bounds:
        if other is owner:
            continue
        raw_offset = other['offset']
        if first_offset <= raw_offset < end_offset:
            return True
        other_index = offset_index.get(raw_offset)
        if other_index is None:
            continue
        if start <= other_index < end:
            return True
        if other_index < start:
            previous = segments_by_start.get(other_index)
            if (previous is None or not previous['legal']
                    or previous['end'] > start):
                return True
    return False


def bound_positions(records, bounds):
    """Only declared offsets and their immediate recovery candidates can be bound."""
    targets = {item['offset'] + delta for item in bounds for delta in (-1, 0, 1)}
    offsets = getattr(records, 'offsets', None)
    if offsets is None:
        offsets = (record[0] for record in records)
    return {offset: index for index, offset in enumerate(offsets) if offset in targets}


def recover_worksheet_offsets(records, bounds, global_end, offsets=None):
    """Return unique ``id(bound) -> byte offset`` matches one byte away."""
    if offsets is None:
        offsets = bound_positions(records, bounds)
    counts = {}
    for bound in bounds:
        counts[bound['offset']] = counts.get(bound['offset'], 0) + 1
    aliases = {offset for offset, count in counts.items() if count > 1}
    first_sheet = min(global_end, len(records))
    segments = _top_level_segments(records, first_sheet)
    candidates = {records[segment['start']][0]: segment for segment in segments
                  if segment['type'] == WORKSHEET and segment['legal']
                  and not segment['nested']}
    segments_by_start = {segment['start']: segment for segment in segments}
    recovered = {}
    for bound in bounds:
        declared = bound['offset']
        if (bound.get('substream_type', 'worksheet') != 'worksheet'
                or declared in aliases or declared in offsets):
            continue
        matches = [offset for offset in (declared - 1, declared + 1) if offset in candidates]
        if len(matches) != 1:
            continue
        actual = matches[0]
        # Count all competing declarations, including aliases and non-worksheet types.
        if counts.get(actual - 1, 0) + counts.get(actual + 1, 0) != 1:
            continue
        if _overlaps_binding(records, candidates[actual], bound, bounds, offsets,
                             segments_by_start):
            continue
        recovered[id(bound)] = actual
    return recovered


def isolated_worksheet_segments(records):
    """Return complete, independently framed ordinary worksheets only."""
    return [(segment['start'], segment['end'])
            for segment in _worksheet_segments(records)]
