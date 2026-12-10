"""MS-DOC PRL framing and shared review units, colors and borders."""
from wps_binary_fib import require
from wps_binary_tables import skipped_operand_end

FIXED_WIDTH = (1, 1, 2, 4, 2, 2, None, 3)
PALETTE = (None, '000000', '0000FF', '00FFFF', '00FF00', 'FF00FF', 'FF0000', 'FFFF00', 'FFFFFF',
           '000080', '008080', '008000', '800080', '800080', '808000', '808080', 'C0C0C0')
BORDER_TYPES = {
    0: 'none', 1: 'single', 3: 'double', 5: 'hairline', 6: 'dotted', 7: 'dashed', 8: 'dot_dash',
    9: 'dot_dot_dash', 10: 'triple', 11: 'thin_thick_small_gap', 12: 'thick_thin_small_gap',
    13: 'thin_thick_thin_small_gap', 14: 'thin_thick_medium_gap', 15: 'thick_thin_medium_gap',
    16: 'thin_thick_thin_medium_gap', 17: 'thick_thin_large_gap', 18: 'thin_thick_large_gap',
    19: 'thin_thick_thin_large_gap', 20: 'wave', 21: 'double_wave', 22: 'small_dash',
    23: 'dash_dot_stroked', 24: 'emboss', 25: 'engrave', 26: 'outset', 27: 'inset',
}


def iter_prls(region, *, on_trailing_zero=None):
    """Walk a bounded grpprl. Operands exclude their optional size prefixes."""
    cursor = 0
    stop = len(region.data)
    while cursor < stop:
        if on_trailing_zero is not None and 0 < cursor == stop - 1 and not region.number(cursor, 1):
            on_trailing_zero(region.location(cursor))
            return
        sprm = region.number(cursor, 2)
        cursor += 2
        end = skipped_operand_end(sprm, region, cursor, stop)
        prefix = 2 if sprm == 0xD608 else int(FIXED_WIDTH[sprm >> 13] is None)
        yield sprm, region.region(cursor + prefix, end - cursor - prefix)
        cursor = end


def signed(region, offset=0, width=2):
    """Read a little-endian signed number within its enclosing region."""
    return int.from_bytes(region.view(offset, width), 'little', signed=True)


def twips(value):
    """Expose both physical units and the stored integer."""
    return {'twips': value, 'pt': value / 20, 'mm': round(value * 25.4 / 1440, 5)}


def bool8(operand):
    """Read a standard MS-DOC Bool8."""
    value = operand.number(0, 1)
    require(value in (0, 1), operand.location(), 'Invalid Bool8 operand')
    return bool(value)


def indexed_color(value, location):
    """Read an MS-DOC Ico color."""
    require(value < len(PALETTE), location, 'Invalid indexed color')
    return {'mode': 'indexed' if value else 'auto', 'rgb': '#' + PALETTE[value] if value else None, 'index': value}


def rgb_color(operand):
    """Read an MS-DOC COLORREF in red, green, blue and auto byte order."""
    raw = bytes(operand.view(0, 4))
    require(raw[3] in (0, 255), operand.location(3), 'Invalid COLORREF flag')
    return {'mode': 'auto' if raw[3] else 'rgb', 'rgb': None if raw[3] else '#' + raw[:3].hex().upper(), 'raw_hex': raw.hex()}


def decode_border(operand):
    """Decode Brc80/Brc and their explicit nil representations."""
    size = len(operand.data)
    require(size in (4, 8), operand.location(), 'Invalid border operand length')
    raw = bytes(operand.data)
    if raw[-4:] == b'\xff' * 4:
        return {'line_type': 'none', 'width_pt': 0, 'color': None, 'nil': True, 'raw_hex': raw.hex()}
    field_offset = 0 if size == 4 else 4
    width, kind = raw[field_offset:field_offset + 2]
    require(kind in BORDER_TYPES and (size == 8 or kind < 26), operand.location(field_offset + 1), 'Invalid border type')
    color = indexed_color(raw[2], operand.location(2)) if size == 4 else rgb_color(operand)
    flags = raw[3 if size == 4 else 6]
    return {'line_type': BORDER_TYPES[kind], 'width_pt': max(width, 2) / 8 if kind else 0,
            'color': color, 'spacing_pt': flags & 31, 'shadow': bool(flags & 32), 'frame': bool(flags & 64),
            'raw_hex': raw.hex()}
