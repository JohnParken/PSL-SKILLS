# SPDX-License-Identifier: MIT
"""Tolerant BIFF8 drawing, object and embedded-chart handling.

Drawings, objects and charts are retained as bounded opaque evidence so later
worksheet cells are still read. Nothing is decoded semantically, rendered,
evaluated or executed; macro/link/executable object subrecords are explicitly
detected and reported as not executed.
"""
import struct

from wps_biff8_charts import (DRAWING_ROOTS, OBJ_CHART_TYPE, OBJ_NOTE_TYPE,
                              DRAWING_CONTAINERS, MAX_DRAWING_DEPTH,
                              MAX_DRAWING_RECORDS, chart_records_end,
                              drawing_frame_report, obj_subrecords,
                              officeart_fragments, officeart_root)
from wps_biff8_drawing_notes import DrawingResourceLimit, note_drawing_group
from wps_biff8_retain import NOTE_RECORD_NAMES, OBJ_NOTE_PREFIX, retain
from et_biff_shapes import (TEXT_BOX_LIMIT, decode_text_box,
                            object_shape_kind, passive_object_layout,
                            text_box_object_layout)

SPGR_CONTAINER = 0xF003
SP_CONTAINER = 0xF004
WORKSHEET_VALUE_RECORDS = frozenset((
    0x0006, 0x0201, 0x0203, 0x0204, 0x0205, 0x00D6, 0x00FD, 0x027E,
    0x00BD, 0x00BE))


def _is_note_object(records, index):
    """True when the record at ``index`` is an Obj with object type 25 (note)."""
    if index >= len(records) or records[index][1] != 0x005D:
        return False
    payload = records[index][2]
    if not payload.startswith(OBJ_NOTE_PREFIX):
        return False
    return obj_subrecords(payload)['object_type_raw'] == OBJ_NOTE_TYPE


def _shape_issue_offset(data, target):
    """Identify an OfficeArt issue located within a validated SpContainer."""
    if not isinstance(target, int) or not 8 <= target < len(data):
        return False
    visited = [0]

    def visit(start, end, depth, in_shape_group):
        if depth > MAX_DRAWING_DEPTH:
            return False
        while start < end:
            if end - start < 8 or visited[0] >= MAX_DRAWING_RECORDS:
                return False
            flags, kind, size = struct.unpack_from('<HHI', data, start)
            stop = start + 8 + size
            visited[0] += 1
            if start == target:
                return in_shape_group and kind == SP_CONTAINER
            if start + 8 <= target < min(stop, end):
                if in_shape_group and kind == SP_CONTAINER:
                    return True
                if (kind not in DRAWING_CONTAINERS or flags & 15 != 15
                        or stop > end):
                    return False
                return visit(start + 8, stop, depth + 1,
                             in_shape_group or kind == SPGR_CONTAINER)
            if stop > end:
                return False
            start = stop
        return False

    return visit(8, len(data), 1, False)


def _has_only_shape_issues(data, report):
    """Require every issue to be local to a bounded shape property subtree."""
    if not report['issues'] or report['unknown']:
        return False
    for issue in report['issues']:
        message = issue['message']
        if message in ('Drawing nesting exceeds 16',
                       'Drawing record count exceeds frame bounds'):
            return False
        if not _shape_issue_offset(data, issue.get('record_offset')):
            return False
    return True


def _drawing_payload_is_isolated(reader, state, records, start, next_index,
                                 fragments, fragment_issues, joined, report,
                                 raw_retained):
    """Prove a malformed shape payload is separate from stored cell records."""
    if (not reader.drawing_group_seen or state.object_ids
            or state.chart_pending is not None or fragment_issues
            or not raw_retained or not fragments
            or len(fragments) > MAX_DRAWING_RECORDS
            or next_index != start + len(fragments)
            or records[start:next_index] != fragments
            or any(item[1] != 0x00EC for item in fragments)
            or joined != b''.join(item[2] for item in fragments)
            or len(joined) < 8):
        return False
    for previous, current in zip(fragments, fragments[1:]):
        if previous[0] + 4 + len(previous[2]) != current[0]:
            return False
    flags, root, size = struct.unpack_from('<HHI', joined)
    if flags != 15 or root != 0xF002 or size != len(joined) - 8:
        return False
    if next_index >= len(records):
        return False
    following = records[next_index]
    last = fragments[-1]
    if last[0] + 4 + len(last[2]) != following[0]:
        return False
    if following[1] == 0x000A:
        if following[2]:
            return False
    elif following[1] not in WORKSHEET_VALUE_RECORDS:
        return False
    return _has_only_shape_issues(joined, report)


def _safe_unknown_object(report, state, payload):
    """Validate opaque Obj framing, identity and non-executable subrecords."""
    identity = report['object_id_raw']
    object_type = report['object_type_raw']
    if object_type == 6 or not passive_object_layout(report, payload):
        return False
    return (object_type is not None and object_type >= 0
            and identity is not None
            and 0 < identity <= 0xFFFF
            and identity not in state.object_ids)


def _record_opaque_object(reader, state, record, report, *, safe_override=None,
                          text_extracted=False):
    """Report an opaque Obj after its raw BIFF record has been retained."""
    name = state.bound['name']
    object_type = report['object_type_raw']
    identity = report['object_id_raw']
    safe = (_safe_unknown_object(report, state, record[2])
            if safe_override is None else safe_override)
    if identity is not None:
        if identity in state.object_ids:
            safe = False
            reader.issue({'code': 'duplicate_drawing_object_id',
                          'sheet': name, 'record_offset': record[0],
                          'object_type_raw': object_type,
                          'object_id': identity,
                          'message': 'Duplicate drawing object ID; the '
                                     'following object is retained raw.'})
        elif 0 < identity <= 0xFFFF:
            state.object_ids.add(identity)
        else:
            reader.issue({'code': 'drawing_object_identity_invalid',
                          'sheet': name, 'record_offset': record[0],
                          'object_type_raw': object_type,
                          'object_id': identity,
                          'message': 'Unknown object ID is invalid; the '
                                     'object remains opaque.'})
    elif report['complete']:
        safe = False
        reader.issue({'code': 'drawing_object_identity_invalid',
                      'sheet': name, 'record_offset': record[0],
                      'object_type_raw': object_type,
                      'message': 'Unknown object has no validated object '
                                 'ID; the object remains opaque.'})
    if safe:
        reader.value_gaps.note('drawing_metadata_preserved', name)
    else:
        reader.salvage_data_uncertain = True
    opaque = {'sheet': name, 'record_offset': record[0],
              'object_id': identity, 'object_type_raw': object_type}
    kind = object_shape_kind(object_type)
    if kind is not None:
        opaque['shape_kind'] = kind
    reader.opaque_objects.append(opaque)
    reader.issue({'code': 'unknown_drawing_object', 'sheet': name,
                  'record_offset': record[0],
                  'object_type_raw': object_type,
                  'object_id': identity,
                  'cell_value_impact': (
                      'none_within_stored_values' if safe else 'unknown'),
                  'text_extracted': text_extracted,
                  'message': (
                      'Object retained raw and not executed; '
                      + ('bounded text is returned separately; '
                         if text_extracted else '')
                      + 'value impact is '
                      + ('none within stored values.' if safe else
                         'unknown because subrecords, identity, or '
                         'execution/link risks are unresolved.'))})


def _retain_unknown_object(reader, state, record, report, *,
                           safe_override=None):
    """Retain an unknown Obj and report whether its value effect is bounded."""
    retain(reader, record, 'ObjOpaque', state.bound['name'])
    _record_opaque_object(reader, state, record, report,
                          safe_override=safe_override)


def _handle_text_object(reader, state, records, index, report):
    """Read only a complete passive text Obj/TxO/Continue chain."""
    record = records[index]
    name = state.bound['name']
    identity = report['object_id_raw']
    if not text_box_object_layout(report, record[2]):
        _retain_unknown_object(reader, state, record, report,
                               safe_override=False)
        return index + 1
    if (identity is None or identity == 0 or identity in state.object_ids):
        _retain_unknown_object(reader, state, record, report,
                               safe_override=False)
        return index + 1
    if len(state.text_boxes) >= TEXT_BOX_LIMIT:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'drawing_text_box_limit', 'sheet': name,
                      'record_offset': record[0],
                      'cell_value_impact': 'unknown',
                      'message': 'Text box extraction limit reached; later '
                                 'objects remain opaque.'})
        _retain_unknown_object(reader, state, record, report,
                               safe_override=False)
        return index + 1
    try:
        stop, text, text_offset = decode_text_box(
            records, index,
            continue_limit=reader.limits['max_continue_chain'])
    except ValueError as exc:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'drawing_text_box_validation_failed',
                      'sheet': name, 'record_offset': record[0],
                      'cell_value_impact': 'unknown',
                      'message': str(exc)})
        _retain_unknown_object(reader, state, record, report,
                               safe_override=False)
        return index + 1
    retained = retain(reader, record, 'ObjTextBoxOpaque', name) is not None
    for component in records[index + 1:stop]:
        label = ('TxOTextBoxOpaque' if component[1] == 0x01B6 else
                 'TxOTextBoxContinuationOpaque')
        if retain(reader, component, label, name) is None:
            retained = False
    if not retained:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'drawing_text_box_raw_budget', 'sheet': name,
                      'record_offset': record[0],
                      'cell_value_impact': 'unknown',
                      'message': 'Validated text box raw records could not '
                                 'all be retained within metadata limits.'})
        _record_opaque_object(reader, state, record, report,
                              safe_override=False)
        return stop
    if reader.reserve_display_text(text):
        state.text_boxes.append({
            'text': text,
            'source': {'record_offset': text_offset,
                       'object_id': identity},
        })
        reader.value_gaps.note('drawing_text_extracted', name)
        text_extracted = True
    else:
        text_extracted = False
    _record_opaque_object(reader, state, record, report,
                          safe_override=True,
                          text_extracted=text_extracted)
    return stop


def _handle_note_drawing(reader, state, records, start):
    """Try the exact note-drawing chain; return next index or ``None``."""
    location = reader.current_location
    try:
        stop, details, identities, report = note_drawing_group(
            records, start,
            byte_budget=max(0, reader.limits['max_metadata_bytes']
                            - reader.metadata_bytes),
            record_budget=max(0, reader.limits['max_metadata_entries']
                              - len(reader.metadata)),
            existing_ids=state.object_ids)
    except DrawingResourceLimit as exc:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'note_drawing_metadata_budget',
                      'sheet': state.bound['name'],
                      'record_offset': location.get('record_offset'),
                      'cell_value_impact': 'unknown',
                      'message': str(exc)})
        return None
    except ValueError as exc:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'note_drawing_validation_failed',
                      'sheet': state.bound['name'],
                      'record_offset': location.get('record_offset'),
                      'cell_value_impact': 'unknown',
                      'message': str(exc)})
        return None
    for component in records[start:stop]:
        index = reader.metadata_record(component, NOTE_RECORD_NAMES,
                                       state.bound['name'])
        if index is not None and component[0] in details:
            reader.metadata[index]['structure'] = details[component[0]]
    state.object_ids.update(identities)
    comments = report.get('comments') or []
    accepted = []
    for comment in comments:
        if not reader.reserve_display_text(comment.get('text', ''),
                                           comment.get('author', '')):
            comment['text'] = ''
            comment['author'] = ''
            comment['display_text_omitted'] = True
        accepted.append(comment)
    state.comments.extend(accepted)
    reported = {key: value for key, value in report.items()
                if key != 'comments'}
    reader.note_drawings.append({**reported, 'sheet': state.bound['name']})
    if report.get('unknown_officeart_records'):
        reader.issue({'code': 'unknown_officeart_atoms',
                      'sheet': state.bound['name'],
                      'record_offset': location.get('record_offset'),
                      'records': report['unknown_officeart_records'][:256],
                      'cell_value_impact': 'none_within_stored_values',
                      'message': 'Unknown OfficeArt records retained raw in '
                                 'a fully validated note drawing; their '
                                 'semantics are not interpreted.'})
    reader.issue({'code': 'note_drawing_retained_opaque',
                  'sheet': state.bound['name'],
                  'record_offset': location.get('record_offset'),
                  'object_count': report['object_count'],
                  'comment_count': len(accepted),
                  'cell_value_impact': 'none_within_stored_values',
                  'message': 'Framed note objects retained raw; unknown '
                             'OfficeArt records, when present, are listed in '
                             'note_drawings. Decoded comment text and author '
                             'are returned in sheets[].comments and are not '
                             'written into cell values. No formulas or '
                             'external content executed.'})
    return stop


def _handle_object(reader, state, records, index):
    """Retain one Obj record and return the next index."""
    record = records[index]
    name = state.bound['name']
    report = obj_subrecords(record[2])
    if report['issues']:
        reader.salvage_data_uncertain = True
    for issue in report['issues']:
        reader.issue({'code': issue['code'], 'sheet': name,
                      'record_offset': record[0],
                      'record_id': hex(record[1]),
                      'message': issue['message']})
    for executable in report['executable_subrecords']:
        reader.issue({'code': 'object_macro_or_link_not_executed',
                      'sheet': name, 'record_offset': record[0],
                      'record_id': hex(record[1]),
                      'subrecord_name': executable,
                      'message': 'Executable/link object subrecord retained '
                                 'raw; never loaded, resolved or executed.'})
    object_type = report['object_type_raw']
    identity = report['object_id_raw']
    if object_type == OBJ_CHART_TYPE:
        if not identity or identity in state.object_ids:
            reader.salvage_data_uncertain = True
            reader.issue({'code': 'duplicate_drawing_object_id',
                          'sheet': name, 'record_offset': record[0],
                          'object_type_raw': object_type,
                          'object_id': identity,
                          'message': 'Duplicate/invalid chart object ID; the '
                                     'following chart is retained raw only.'})
        else:
            state.object_ids.add(identity)
            state.chart_pending = identity
        retain(reader, record, 'ObjChartOpaque', name)
        return index + 1
    if object_type == 6:
        return _handle_text_object(reader, state, records, index, report)
    retain(reader, record, 'ObjOpaque', name)
    if object_type == OBJ_NOTE_TYPE:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'note_object_without_drawing', 'sheet': name,
                      'record_offset': record[0],
                      'object_type_raw': object_type,
                      'cell_value_impact': 'unknown',
                      'message': 'Note object outside a validated note '
                                 'drawing retained raw; not interpreted.'})
        if identity is not None and identity not in state.object_ids:
            state.object_ids.add(identity)
    else:
        _retain_unknown_object(reader, state, record, report)
    return index + 1


def _handle_drawing(reader, state, records, start):
    """Consume one MsoDrawing group plus its optional Obj record."""
    name = state.bound['name']
    if not reader.drawing_group_seen:
        reader.salvage_data_uncertain = True
        reader.issue({'code': 'drawing_without_group', 'sheet': name,
                      'record_offset': records[start][0],
                      'message': 'Worksheet drawing reached without a '
                                 'validated MsoDrawingGroup; retained raw.'})
    if reader.drawing_group_seen and _is_note_object(records, start + 1):
        stop = _handle_note_drawing(reader, state, records, start)
        if stop is not None:
            return stop
    next_index, joined, fragments, issues = officeart_fragments(records,
                                                                start)
    for issue in issues:
        reader.issue({**issue, 'sheet': name})
    if issues:
        reader.salvage_data_uncertain = True
    raw_retained = True
    for ordinal, fragment in enumerate(fragments):
        label = 'MsoDrawingOpaque' if ordinal == 0 \
            else 'MsoDrawingContinuationOpaque'
        if retain(reader, fragment, label, name) is None:
            raw_retained = False
    if joined:
        root = officeart_root(joined)
        expected_root = root if root in DRAWING_ROOTS else 0xF002
        report = drawing_frame_report(joined, expected_root)
        isolated = _drawing_payload_is_isolated(
            reader, state, records, start, next_index, fragments, issues,
            joined, report, raw_retained)
        for issue in report['issues']:
            reader.issue({'code': issue['code'], 'sheet': name,
                          'record_offset': records[start][0],
                          'message': issue['message']})
        if not report['complete'] and not isolated:
            reader.salvage_data_uncertain = True
        if isolated:
            reader.value_gaps.note('drawing_payload_isolated', name)
            reader.issue({'code': 'drawing_payload_isolated',
                          'sheet': name,
                          'record_offset': records[start][0],
                          'cell_value_impact':
                              'none_within_stored_values',
                          'message': 'Internal shape structure is malformed, '
                                     'but its verified DgContainer and BIFF '
                                     'record boundary isolate it from stored '
                                     'worksheet values.'})
        if report['unknown']:
            verified = (reader.drawing_group_seen and report['complete']
                        and not issues)
            if verified:
                reader.value_gaps.note('drawing_metadata_preserved', name)
            reader.issue({'code': 'unknown_officeart_atoms', 'sheet': name,
                          'record_offset': records[start][0],
                          'records': report['unknown'][:256],
                          'cell_value_impact': (
                              'none_within_stored_values' if verified else
                              'unknown'),
                          'message': (
                              'Unknown OfficeArt records retained raw; '
                              + ('their bounded structure is validated, '
                                 'but semantics are not interpreted.'
                                 if verified else
                                 'the structure is not fully validated.'))})
    if next_index < len(records) and records[next_index][1] == 0x005D:
        return _handle_object(reader, state, records, next_index)
    return next_index


def _handle_chart(reader, state, records, start):
    """Retain an embedded chart body; never decode caches or execute."""
    name = state.bound['name']
    stop, report, issues = chart_records_end(records, start)
    if any(issue['code'] == 'embedded_chart_invalid' for issue in issues):
        reader.salvage_data_uncertain = True
    if report is None and stop <= start:
        for issue in issues:
            reader.issue({**issue, 'sheet': name})
        state.chart_pending = None
        return None
    for component in records[start:stop]:
        retain(reader, component, 'EmbeddedChartRecordOpaque', name)
    for issue in issues:
        reader.issue({**issue, 'sheet': name})
    if len(reader.embedded_charts) >= reader.limits['max_charts']:
        reader.issue({'code': 'embedded_chart_budget_exceeded', 'sheet': name,
                      'record_offset': records[start][0],
                      'message': 'Embedded chart count budget exhausted; '
                                 'remaining chart bytes retained raw only.'})
    else:
        if report is not None:
            report.update(sheet=name, object_id=state.chart_pending)
            reader.embedded_charts.append(report)
        reader.issue({'code': 'embedded_chart_retained_opaque', 'sheet': name,
                      'record_offset': records[start][0],
                      'payload_issue_count':
                          len(report.get('payload_issues', ()))
                          if report else 0,
                      'message': 'Chart/drawing bytes retained; chart '
                                 'semantics, caches and rendering are not '
                                 'decoded or verified'})
    state.chart_pending = None
    return stop
