# SPDX-License-Identifier: MIT
"""BIFF8 record framing and the reader's metadata allowlists.

Framing stays bounded: an oversized (``> 8224``) record payload or an encryption
FILEPASS record is a hard refusal. An unframable tail is not fatal: the bytes
that cannot form a complete record are returned separately so the tolerant
reader can retain them with an explicit diagnostic instead of aborting the
whole workbook.
"""
from array import array
import math
import operator
import struct

from wps_biff8_errors import EncryptedError, ResourceLimitError, require

MAX_RECORD_PAYLOAD = 8224
MAX_LAZY_RECORDS = 2_000_000
LAZY_FIXED_RECORD_SIZES = {0x0203: 14, 0x027E: 10,
                           0x00FD: 10, 0x0201: 6}

ERRORS = {0: '#NULL!', 7: '#DIV/0!', 15: '#VALUE!', 23: '#REF!',
          29: '#NAME?', 36: '#NUM!', 42: '#N/A', 43: '#GETTING_DATA'}
GLOBAL_METADATA = {0x0042: 'CodePage', 0x003D: 'Window1', 0x0031: 'Font',
                   0x0293: 'Style'}
SHEET_METADATA = {0x0200: 'Dimensions', 0x0208: 'Row', 0x020B: 'Index',
                  0x00D7: 'DBCell', 0x023E: 'Window2'}
# MS-XLS 2.3.2 record IDs. Raw retention only; never semantic decoding.
LEGACY_GLOBAL_METADATA = {
    0x00E1: 'InterfaceHdr', 0x00C1: 'Mms', 0x00E2: 'InterfaceEnd',
    0x005C: 'WriteAccess', 0x0161: 'DSF', 0x01C0: 'Excel9File',
    0x013D: 'RRTabId', 0x0019: 'WinProtect', 0x0012: 'Protect',
    0x0013: 'Password', 0x01AF: 'Prot4Rev', 0x01BC: 'Prot4RevPass',
    0x0040: 'Backup', 0x008D: 'HideObj', 0x000E: 'CalcPrecision',
    0x01B7: 'RefreshAll', 0x00DA: 'BookBool', 0x087C: 'XFCRC',
    0x087D: 'XFExt', 0x0892: 'StyleExt', 0x0863: 'BookExt', 0x0896: 'Theme',
    0x088C: 'Compat12', 0x088E: 'TableStyles', 0x0160: 'UsesELFs',
    0x089A: 'MTRSettings', 0x008C: 'Country', 0x01C1: 'RecalcId',
    0x00FF: 'ExtSST',
}
LEGACY_SHEET_METADATA = {
    0x000D: 'CalcMode', 0x000C: 'CalcCount', 0x000F: 'CalcRefMode',
    0x0011: 'CalcIter', 0x0010: 'CalcDelta', 0x005F: 'CalcSaveRecalc',
    0x002A: 'PrintRowCol', 0x002B: 'PrintGrid', 0x0082: 'GridSet',
    0x0080: 'Guts', 0x0225: 'DefaultRowHeight', 0x0014: 'Header',
    0x0015: 'Footer', 0x0083: 'HCenter', 0x0084: 'VCenter',
    0x0026: 'LeftMargin', 0x0027: 'RightMargin', 0x0028: 'TopMargin',
    0x0029: 'BottomMargin', 0x00A1: 'Setup', 0x089C: 'HeaderFooter',
    0x0055: 'DefColWidth', 0x007D: 'ColInfo', 0x088B: 'PLV',
    0x001D: 'Selection', 0x0099: 'DxGCol', 0x0867: 'FeatHdr',
    0x0012: 'Protect', 0x0013: 'Password', 0x00DD: 'ScenarioProtect',
    0x0063: 'ObjProtect', 0x00A0: 'Scl', 0x0862: 'SheetExt',
}
# These records have bounded local framing checks before their original bytes
# are retained. Their values are not applied to worksheet presentation.
LEGACY_VALIDATED_GLOBAL_METADATA = {0x0092: 'Palette'}
LEGACY_VALIDATED_SHEET_METADATA = {0x0041: 'Pane',
                                   0x001B: 'HorizontalPageBreaks',
                                   0x001A: 'VerticalPageBreaks'}
# Recognized BIFF8 structure/value/control record IDs. The tolerant reader uses
# the set only to describe a record that reached a generic fallback path; it is
# never a hard-failure allowlist.
KNOWN_BIFF8_RECORDS = frozenset({
    0x000A, 0x0809, 0x002F, 0x003C, 0x00FC, 0x00FD, 0x0204, 0x0207,
    0x0006, 0x0201, 0x0203, 0x0205, 0x027E, 0x00BD, 0x00BE,
    0x04BC, 0x0221, 0x0085, 0x00E0, 0x041E, 0x00E5, 0x0022,
    0x0001, 0x0002, 0x0003, 0x0004, 0x0005, 0x0007, 0x0202,
    0x0009, 0x0209, 0x0409, 0x0206, 0x0406, 0x00D6, 0x0236, 0x0081,
    0x0017, 0x0018, 0x0023, 0x0059, 0x005A, 0x01AE, 0x00D3, 0x00EB,
    0x00EC, 0x005D, 0x005E, 0x0086, 0x01B0, 0x01B1, 0x01B2, 0x01BE,
    0x01B6, 0x01B8, 0x0800, 0x088D, 0x088F, 0x0890,
})


class RecordList(list):
    """Framed record list with a separately retained unframable tail."""

    def __init__(self, items=(), *, tail=b'', tail_offset=0):
        super().__init__(items)
        self.tail = tail
        self.tail_offset = tail_offset


class LazyRecordList:
    """Sequence of framed records backed by the source bytes and offsets."""

    def __init__(self, data):
        self.data = data
        self.offsets = array('I')
        if self.offsets.itemsize != 4:
            raise ResourceLimitError(
                'Lazy BIFF framing requires 32-bit array("I") offsets')
        self.fixed_count = 0
        self.tail = b''
        self.tail_offset = 0

    def __len__(self):
        return len(self.offsets)

    def __iter__(self):
        for index in range(len(self.offsets)):
            yield self[index]

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[item] for item in range(*index.indices(len(self)))]
        index = operator.index(index)
        if index < 0:
            index += len(self.offsets)
        if index < 0 or index >= len(self.offsets):
            raise IndexError('record index out of range')
        offset = self.offsets[index]
        kind, size = struct.unpack_from('<HH', self.data, offset)
        return (offset, kind, self.data[offset + 4:offset + 4 + size])


def _record_error(error_type, message, offset, kind=None):
    error = error_type(message)
    error.location = {'record_offset': offset}
    if kind is not None:
        error.location['record_id'] = hex(kind)
    raise error


def simple_numeric_formula(data, offset, size):
    """Accept only a standalone numeric Formula with one exact constant token."""
    if size < 25:
        return False
    if struct.unpack_from('<H', data, offset + 2)[0] >= 256:
        return False
    cache_offset = offset + 6
    if struct.unpack_from('<H', data, cache_offset + 6)[0] == 0xFFFF:
        return False
    if struct.unpack_from('<H', data, offset + 14)[0] != 0:
        return False
    if data[offset + 16:offset + 20] != bytes(4):
        return False
    token_count = struct.unpack_from('<H', data, offset + 20)[0]
    if size != 22 + token_count:
        return False
    cached = struct.unpack_from('<d', data, cache_offset)[0]
    if not math.isfinite(cached):
        return False
    token_offset = offset + 22
    if token_count == 3 and data[token_offset] == 0x1E:
        literal = struct.unpack_from('<H', data, token_offset + 1)[0]
        return cached == literal
    if token_count == 9 and data[token_offset] == 0x1F:
        return data[token_offset + 1:token_offset + 9] == data[cache_offset:cache_offset + 8]
    return False


def _lazy_fixed_record(data, offset, kind, size):
    """Return whether a complete record is a well-formed fixed cell record."""
    expected = LAZY_FIXED_RECORD_SIZES.get(kind)
    if kind == 0x0006:
        return simple_numeric_formula(data, offset + 4, size)
    if expected is not None:
        if size != expected:
            return False
        _row, column = struct.unpack_from('<HH', data, offset + 4)
        return column < 256
    if kind not in (0x00BD, 0x00BE) or size < 6:
        return False
    _row, first = struct.unpack_from('<HH', data, offset + 4)
    last = struct.unpack_from('<H', data, offset + 4 + size - 2)[0]
    width = 6 if kind == 0x00BD else 2
    if not (first < last < 256
            and size == 6 + (last - first + 1) * width):
        return False
    return True


def _lazy_frame_records(data, *, max_records):
    output = LazyRecordList(data)
    offset = 0
    other_count = 0
    while offset < len(data):
        if len(data) - offset < 4:
            if other_count >= max_records:
                _record_error(ResourceLimitError,
                              'BIFF record count limit exceeded', offset)
            output.tail = data[offset:]
            output.tail_offset = offset
            break
        kind, size = struct.unpack_from('<HH', data, offset)
        fixed_record = False
        if (size <= MAX_RECORD_PAYLOAD
                and offset + 4 + size <= len(data)):
            fixed_record = _lazy_fixed_record(data, offset, kind, size)
        if not fixed_record and other_count >= max_records:
            _record_error(ResourceLimitError,
                          'BIFF record count limit exceeded', offset)
        if size > MAX_RECORD_PAYLOAD:
            _record_error(ValueError,
                          'Unsupported/oversized BIFF record payload',
                          offset, kind)
        if offset + 4 + size > len(data):
            output.tail = data[offset:]
            output.tail_offset = offset
            break
        if kind == 0x002F:
            _record_error(EncryptedError,
                          'Encrypted BIFF FILEPASS unsupported; no decryption '
                          'attempted', offset, kind)
        if offset > 0xFFFFFFFF:
            _record_error(ResourceLimitError,
                          'BIFF record offset exceeds lazy framing range',
                          offset, kind)
        if len(output) >= MAX_LAZY_RECORDS:
            _record_error(ResourceLimitError,
                          'BIFF lazy record count limit exceeded', offset, kind)
        output.offsets.append(offset)
        if fixed_record:
            output.fixed_count += 1
        else:
            other_count += 1
        offset += 4 + size
    require(output and output[0][1] == 0x0809,
            'Stream must start with BIFF8 BOF, not a filename hint')
    return output


def frame_records(data, *, max_stream_bytes, max_records, lazy=False):
    """Split a bounded BIFF8 stream into offset, type, and payload records.

    A declared payload larger than 8224 bytes is a hard structural refusal. A
    short tail (incomplete header or payload beyond the physical end) is stored
    on the returned ``RecordList`` instead of raising, so the caller can retain
    it as opaque evidence and report partial coverage.
    """
    require(isinstance(data, bytes), 'BIFF stream must be bytes')
    if len(data) > max_stream_bytes:
        raise ResourceLimitError(f'BIFF stream exceeds configured limit of {max_stream_bytes} bytes')
    if lazy:
        return _lazy_frame_records(data, max_records=max_records)
    output = RecordList()
    offset = 0
    while offset < len(data):
        if len(output) >= max_records:
            _record_error(ResourceLimitError, 'BIFF record count limit exceeded',
                          offset)
        if len(data) - offset < 4:
            output.tail = data[offset:]
            output.tail_offset = offset
            break
        kind, size = struct.unpack_from('<HH', data, offset)
        if size > MAX_RECORD_PAYLOAD:
            _record_error(ValueError,
                          'Unsupported/oversized BIFF record payload',
                          offset, kind)
        if offset + 4 + size > len(data):
            output.tail = data[offset:]
            output.tail_offset = offset
            break
        if kind == 0x002F:
            _record_error(EncryptedError,
                          'Encrypted BIFF FILEPASS unsupported; no decryption '
                          'attempted', offset, kind)
        output.append((offset, kind, data[offset + 4:offset + 4 + size]))
        offset += 4 + size
    require(output and output[0][1] == 0x0809,
            'Stream must start with BIFF8 BOF, not a filename hint')
    return output


def bof(record, expected):
    """Validate a workbook or worksheet BOF and return its payload in hex."""
    offset, kind, data = record
    require(kind == 0x0809 and len(data) == 16,
            'Expected 16-byte BIFF8 BOF at ' + str(offset))
    version, substream = struct.unpack_from('<HH', data)
    require(version == 0x0600 and substream == expected,
            'Unsupported BIFF version/substream; only BIFF8 globals and '
            'worksheets')
    return data.hex()
