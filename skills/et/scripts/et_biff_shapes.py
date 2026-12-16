# SPDX-License-Identifier: MIT
"""Exact passive BIFF8 Obj layouts and bounded text-box text decoding."""
import struct

OBJ_TYPE_NAMES = {
    0: 'group',
    1: 'line',
    2: 'rectangle',
    3: 'oval',
    4: 'arc',
    6: 'text_box',
    7: 'button',
    8: 'picture',
    9: 'polygon',
    11: 'checkbox',
    12: 'radio_button',
    13: 'edit_box',
    14: 'label',
    15: 'dialog_box',
    16: 'spin_control',
    17: 'scrollbar',
    18: 'list',
    19: 'group_box',
    20: 'dropdown_list',
    25: 'note',
    30: 'officeart',
}

TEXT_OBJECT_TYPE = 6
TXO_RECORD = 0x01B6
CONTINUE_RECORD = 0x003C
TEXT_BOX_LIMIT = 128


def object_shape_kind(object_type):
    """Return a known human-readable BIFF Obj kind without guessing unknowns."""
    return OBJ_TYPE_NAMES.get(object_type)


def _subrecord_shape(report):
    """Return a valid fixed-size FtCmo header and object identity."""
    if not report['complete'] or report['issues']:
        return None
    subrecords = report['subrecords']
    if not subrecords or subrecords[0]['ft_raw'] != 0x0015:
        return None
    if subrecords[0]['offset'] != 0 or subrecords[0]['size'] != 18:
        return None
    if report['object_type_raw'] is None or report['object_id_raw'] is None:
        return None
    return subrecords


def passive_object_layout(report, payload):
    """Validate only exact passive Obj subrecord layouts with no formula part."""
    subrecords = _subrecord_shape(report)
    if (subrecords is None or report['executable_subrecords']
            or len(payload) < 22):
        return False
    object_type = report['object_type_raw']
    endings = (0x0000, 0)
    if (len(subrecords) == 2
            and (subrecords[1]['ft_raw'], subrecords[1]['size']) == endings):
        return True
    layouts = {
        0: ((0x0006, 2),),
        8: ((0x0007, 2), (0x0008, 2)),
        17: ((0x000C, 20),),
    }
    expected = layouts.get(object_type)
    if expected is None or len(subrecords) != len(expected) + 2:
        return False
    if (subrecords[-1]['ft_raw'], subrecords[-1]['size']) != endings:
        return False
    for observed, wanted in zip(subrecords[1:-1], expected):
        if (observed['ft_raw'], observed['size']) != wanted:
            return False
    if object_type == 8:
        flags = struct.unpack_from('<H', payload, subrecords[2]['offset'] + 4)[0]
        return flags == 0
    if object_type == 17:
        return _valid_scrollbar(payload, subrecords[1]['offset'])
    return True


def _valid_scrollbar(payload, offset):
    """Check bounded FtSbs values without applying or executing the control."""
    start = offset + 4 + 4
    values = struct.unpack_from('<7hH', payload, start)
    current, minimum, maximum, increment, page, horizontal, width, _flags = values
    return (minimum <= current <= maximum and minimum <= maximum
            and increment >= 0 and page >= 0 and horizontal in (0, 1)
            and width >= 0)


def text_box_object_layout(report, payload):
    """Require an exact, formula-free text Obj with one common subrecord."""
    subrecords = _subrecord_shape(report)
    return bool(subrecords is not None
                and not report['executable_subrecords']
                and report['object_type_raw'] == TEXT_OBJECT_TYPE
                and len(subrecords) == 2
                and subrecords[1]['ft_raw'] == 0
                and subrecords[1]['size'] == 0
                and len(payload) == 26)


def decode_text_box(records, object_index, *, continue_limit):
    """Decode one immediate Obj, fixed TxO and exact contiguous Continue chain."""
    if object_index + 1 >= len(records):
        raise ValueError('Text Obj is not immediately followed by TxO')
    txo = records[object_index + 1]
    if txo[1] != TXO_RECORD or len(txo[2]) != 18 or txo[2][16:] != bytes(2):
        raise ValueError('Text Obj requires one fixed, standalone TxO record')
    text_units, run_bytes = struct.unpack_from('<2H', txo[2], 10)
    empty = text_units == 0 and run_bytes == 0
    if not empty and (text_units == 0 or run_bytes < 16 or run_bytes % 8):
        raise ValueError('Invalid TxO text or formatting-run lengths')
    cursor = object_index + 2
    continue_count = 0
    remaining_units = text_units
    encoded_text = bytearray()
    while remaining_units:
        continuation = _take_continue(records, cursor, continue_limit,
                                      continue_count)
        cursor += 1
        continue_count += 1
        payload = continuation[2]
        if len(payload) < 2 or payload[0] not in (0, 1):
            raise ValueError('Invalid TxO text continuation header')
        width = 2 if payload[0] else 1
        if (len(payload) - 1) % width:
            raise ValueError('TxO continuation splits a UTF-16 unit')
        units = (len(payload) - 1) // width
        if not 0 < units <= remaining_units:
            raise ValueError('TxO continuation exceeds declared text length')
        text_bytes = payload[1:]
        if width == 1:
            text_bytes = b''.join(bytes((value, 0)) for value in text_bytes)
        encoded_text.extend(text_bytes)
        remaining_units -= units
    try:
        text = encoded_text.decode('utf-16le')
    except UnicodeDecodeError as error:
        raise ValueError('Invalid TxO Unicode text: ' + error.reason) from error
    remaining_runs = run_bytes
    while remaining_runs:
        continuation = _take_continue(records, cursor, continue_limit,
                                      continue_count)
        cursor += 1
        continue_count += 1
        size = len(continuation[2])
        if not 0 < size <= remaining_runs:
            raise ValueError('TxO run continuation exceeds declared boundary')
        remaining_runs -= size
    return cursor, text, txo[0]


def _take_continue(records, index, continue_limit, continue_count):
    """Read exactly one required Continue record under the existing chain cap."""
    if (continue_count >= continue_limit or index >= len(records)
            or records[index][1] != CONTINUE_RECORD):
        raise ValueError('Incomplete or over-budget TxO Continue chain')
    return records[index]
