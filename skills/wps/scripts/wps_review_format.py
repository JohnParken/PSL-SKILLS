"""Effective paragraph and character properties within the supported MS-DOC subset."""
from wps_binary_fib import require
from wps_binary_tables import LOGICAL_ALIGNMENT, PHYSICAL_ALIGNMENT
from wps_review_sprms import bool8, decode_border, indexed_color, rgb_color, signed, twips

PAR_BOOL = {0x2405: 'keep_lines_together', 0x2406: 'keep_with_next', 0x2407: 'page_break_before',
            0x2431: 'widow_orphan_control', 0x2441: 'right_to_left',
            0x245B: 'space_before_auto', 0x245C: 'space_after_auto'}
PAR_TWIPS = {0x840E: 'indent_right_physical', 0x840F: 'indent_left_physical', 0x8411: 'first_line_indent',
             0x845D: 'indent_right', 0x845E: 'indent_left', 0x8460: 'first_line_indent',
             0xA413: 'space_before', 0xA414: 'space_after'}
PAR_RELATIVE = {0x4455: ('indent_right', 'chars'), 0x4456: ('indent_left', 'chars'), 0x4457: ('first_line_indent', 'chars'),
                0x4458: ('space_before', 'lines'), 0x4459: ('space_after', 'lines')}
PAR_BORDERS = {code + index: 'border_' + edge for code in (0x6424, 0xC64E)
               for index, edge in enumerate(('top', 'left', 'bottom', 'right', 'between'))}
STRUCTURAL = {0x2416, 0x2417, 0x6649, 0x664A, 0x244B, 0x244C}
FONT_FIELDS = {0x4A4F: 'font_ascii', 0x4A50: 'font_east_asian', 0x4A51: 'font_other', 0x4A5E: 'font_complex_script'}
CHAR_TOGGLE = {0x0835: 'bold', 0x0836: 'italic', 0x083C: 'hidden', 0x0800: 'deleted_revision',
               0x0801: 'inserted_revision', 0x0802: 'field_hidden', 0x0811: 'web_hidden'}
RESET_PRESERVED = {'deleted_revision', 'inserted_revision', 'field_hidden', 'web_hidden'}
UNDERLINE = {
    0: 'none', 1: 'single', 2: 'words', 3: 'double', 4: 'dotted', 6: 'thick', 7: 'dash', 9: 'dot_dash',
    10: 'dot_dot_dash', 11: 'wavy', 20: 'heavy_dotted', 23: 'heavy_dash', 25: 'heavy_dot_dash',
    26: 'heavy_dot_dot_dash', 27: 'heavy_wavy', 39: 'long_dash', 43: 'double_wavy', 55: 'heavy_long_dash',
}
CHAR_OBJECTS = {0x6A03, 0x0806, 0x080A, 0x0856}
CHAR_NONFORMAT = {0x0855, 0x6815, 0x6816, 0x6817, 0x486D, 0x486E}


def property_value(value, source='default', operand=None, sprm=None, istd=None):
    """Pair a decoded value with its evidence."""
    item = {'value': value, 'source': source}
    if istd is not None:
        item['istd'] = istd
    if operand is not None:
        item.update(sprm=hex(sprm), location=operand.location(), operand_hex=bytes(operand.data).hex())
    return item


def line_spacing(operand):
    value, multiple = signed(operand), operand.number(2, 2)
    require(multiple in (0, 1) and abs(value) <= 31680, operand.location(), 'Invalid line spacing operand')
    if value < 0:
        return {'rule': 'exact', **twips(-value), 'raw_dya_line': value}
    if multiple:
        return {'rule': 'multiple', 'multiple': value / 240, 'raw_dya_line': value}
    return {'rule': 'at_least', **twips(value), 'raw_dya_line': value}


def paragraph_defaults():
    values = {name: False for name in PAR_BOOL.values()}
    values.update({name: twips(0) for name in PAR_TWIPS.values()})
    values.update({name: {'line_type': 'none', 'width_pt': 0, 'color': None} for name in PAR_BORDERS.values()})
    values.update(alignment='physical_left', line_spacing={'rule': 'multiple', 'multiple': 1, 'raw_dya_line': 240},
                  widow_orphan_control=True, outline_level=9, list_override_index=0, list_level=0)
    return {key: property_value(value) for key, value in values.items()}


def _paragraph_operand(sprm, operand):
    if sprm in PAR_BOOL:
        return PAR_BOOL[sprm], bool8(operand)
    if sprm in PAR_TWIPS:
        raw = operand.number(0, 2) if sprm in (0xA413, 0xA414) else signed(operand)
        return PAR_TWIPS[sprm], twips(raw)
    if sprm in PAR_RELATIVE:
        name, unit = PAR_RELATIVE[sprm]
        raw = signed(operand)
        return name, {unit: raw / 100, 'raw_hundredths': raw}
    if sprm in PAR_BORDERS:
        return PAR_BORDERS[sprm], decode_border(operand)
    if sprm in (0x2403, 0x2461):
        labels = PHYSICAL_ALIGNMENT if sprm == 0x2403 else LOGICAL_ALIGNMENT
        raw = operand.number(0, 1)
        require(raw < len(labels), operand.location(), 'Invalid paragraph justification')
        return 'alignment', labels[raw]
    if sprm == 0x6412:
        return 'line_spacing', line_spacing(operand)
    if sprm == 0x2640:
        level = operand.number(0, 1)
        require(level <= 9, operand.location(), 'Invalid outline level')
        return 'outline_level', level
    if sprm == 0x460B:
        value = signed(operand)
        require(-2047 <= value <= 2046, operand.location(), 'Invalid list override index')
        return 'list_override_index', value
    if sprm == 0x260A:
        level = operand.number(0, 1)
        require(level <= 8 or level == 12, operand.location(), 'Invalid list level')
        return 'list_level', level
    return None


def apply_paragraph(properties, prls, note, *, source, istd=None, preserve_indents=False):
    for sprm, operand in prls:
        if sprm in STRUCTURAL or sprm == 0x4600 or (sprm >> 10) & 7 == 5:
            continue
        decoded = _paragraph_operand(sprm, operand)
        if decoded is None:
            note('uninterpreted_sprm', operand.location(), group='PAPX', sprm=hex(sprm))
            continue
        key, value = decoded
        if preserve_indents and key in ('indent_left', 'indent_left_physical', 'first_line_indent'):
            continue
        if key == 'first_line_indent':
            raw = value.get('twips', value.get('raw_hundredths'))
            value['kind'] = 'hanging' if raw < 0 else 'first_line' if raw > 0 else 'none'
        properties[key] = property_value(value, source, operand, sprm, istd)


def _font(value, fonts, note, location):
    font = fonts[value] if 0 <= value < len(fonts) else None
    if font is None:
        note('unresolved_font_reference', location, ftc=value)
    return {'ftc': value, 'name': font['name'] if font else None, 'aliases': font['aliases'] if font else []}


def character_defaults(styles, fonts, note):
    values = {name: False for name in CHAR_TOGGLE.values()}
    values.update({name: None for name in FONT_FIELDS.values()})
    values.update(size={'pt': 10, 'raw_half_points': 20}, size_complex_script={'pt': 10, 'raw_half_points': 20},
                  underline='none', color={'mode': 'auto', 'rgb': None})
    for name, index in styles.fonts.items():
        values[name] = _font(index, fonts, note, {'stage': 'STSH font defaults'})
    return {key: property_value(value) for key, value in values.items()}


def _character_operand(sprm, operand, base, fonts, note):
    raw = operand.number(0, len(operand.data))
    if sprm in CHAR_TOGGLE:
        key = CHAR_TOGGLE[sprm]
        require(raw in (0, 1, 0x80, 0x81), operand.location(), 'Invalid character toggle')
        value = bool(raw) if raw < 2 else bool(base[key]['value']) ^ bool(raw & 1)
        return key, value
    if sprm in FONT_FIELDS:
        return FONT_FIELDS[sprm], _font(signed(operand), fonts, note, operand.location())
    if sprm in (0x4A43, 0x4A61):
        require(2 <= raw <= 3276, operand.location(), 'Invalid half-point font size')
        return ('size' if sprm == 0x4A43 else 'size_complex_script'), {'pt': raw / 2, 'raw_half_points': raw}
    if sprm == 0x2A3E:
        require(raw in UNDERLINE, operand.location(), 'Invalid underline type')
        return 'underline', UNDERLINE[raw]
    if sprm == 0x2A42:
        return 'color', indexed_color(raw, operand.location())
    if sprm == 0x6870:
        return 'color', rgb_color(operand)
    return None


class CharacterFormatting:
    """Evaluate the supported character subset over paragraph and character styles."""

    def __init__(self, styles, fonts, note, charge):
        self.styles = styles
        self.fonts = fonts
        self.note = note
        self.charge = charge
        self.defaults = character_defaults(styles, fonts, note)

    def apply(self, properties, prls, base, source, istd=None):
        self.charge(len(prls))
        for sprm, operand in prls:
            self._apply(properties, sprm, operand, base, source, istd)

    def _apply(self, properties, sprm, operand, base, source, istd):
        if sprm in CHAR_NONFORMAT:
            return
        if sprm in CHAR_OBJECTS:
            self.note('undecoded_graphic_object', operand.location(), sprm=hex(sprm))
            return
        if sprm == 0x6A09:
            self.note('undecoded_symbol_glyph', operand.location(), sprm=hex(sprm))
            return
        if sprm not in CHAR_TOGGLE and sprm not in FONT_FIELDS and sprm not in (0x4A43, 0x4A61, 0x2A3E, 0x2A42, 0x6870):
            self.note('uninterpreted_sprm', operand.location(), group='CHPX', sprm=hex(sprm))
            return
        key, value = _character_operand(sprm, operand, base, self.fonts, self.note)
        properties[key] = property_value(value, source, operand, sprm, istd)

    def apply_styles(self, properties, chain):
        for style in chain:
            self.apply(properties, style['groups'].get('chpx', ()), properties.copy(), 'style', style['istd'])

    def direct(self, base, prls):
        self.charge(len(prls))
        properties = base.copy()
        toggle_base = base
        char_style = 10
        for sprm, operand in prls:
            if sprm not in (0x4A30, 0x2A33):
                self._apply(properties, sprm, operand, toggle_base, 'direct', None)
                continue
            preserved = {key: properties[key] for key in RESET_PRESERVED}
            properties = base.copy()
            char_style = operand.number(0, 2) if sprm == 0x4A30 else 10
            if sprm == 0x4A30:
                self.apply_styles(properties, self.styles.chain(char_style, 'character', self.note, operand.location()))
            properties.update(preserved)
            toggle_base = properties.copy()
        return char_style, properties
