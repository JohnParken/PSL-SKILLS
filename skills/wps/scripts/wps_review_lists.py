"""Bounded MS-DOC list-numbering evidence from PlfLst and PlfLfo."""

from wps_access import ParseError
from wps_binary_fib import Region, require

MAX_LISTS = 4096
MAX_LFOS = 2046
MAX_LFO_BYTES = 4 * 1024 * 1024
MAX_LEVEL_ARRAY_BYTES = 8 * 1024 * 1024
MAX_LEVEL_TEXT_UNITS = 4096
MAX_LEVEL_PROPERTY_BYTES = 65536
MAX_DIAGNOSTICS = 1000
NO_LIST_ILFOS = (0, -2047)
INVALID_NFC = frozenset((0x08, 0x09, 0x0F, 0x13))
NFC_NAMES = {
    0x00: 'arabic', 0x01: 'upper_roman', 0x02: 'lower_roman',
    0x03: 'upper_letter', 0x04: 'lower_letter', 0x05: 'ordinal',
    0x06: 'cardinal_text', 0x07: 'ordinal_text', 0x08: 'hex',
    0x09: 'chicago', 0x0A: 'ideograph_digital', 0x0B: 'japanese_counting',
    0x0C: 'aiueo', 0x0D: 'iroha', 0x0E: 'decimal_full_width',
    0x0F: 'decimal_half_width', 0x10: 'japanese_legal',
    0x11: 'japanese_digital_ten_thousand', 0x12: 'decimal_enclosed_circle',
    0x13: 'decimal_full_width2', 0x14: 'aiueo_full_width',
    0x15: 'iroha_full_width', 0x16: 'decimal_zero', 0x17: 'bullet',
    0x18: 'ganada', 0x19: 'chosung', 0x1A: 'decimal_enclosed_full_stop',
    0x1B: 'decimal_enclosed_parentheses', 0x1C: 'decimal_enclosed_circle_chinese',
    0x1D: 'ideograph_enclosed_circle', 0x1E: 'ideograph_traditional',
    0x1F: 'ideograph_zodiac', 0x20: 'ideograph_zodiac_traditional',
    0x21: 'taiwanese_counting', 0x22: 'ideograph_legal_traditional',
    0x23: 'taiwanese_counting_thousand', 0x24: 'taiwanese_digital',
    0x25: 'chinese_counting', 0x26: 'chinese_legal_simplified',
    0x27: 'chinese_counting_thousand', 0x28: 'decimal',
    0x29: 'korean_digital', 0x2A: 'korean_counting', 0x2B: 'korean_legal',
    0x2C: 'korean_digital2', 0x2D: 'hebrew1', 0x2E: 'arabic_alpha',
    0x2F: 'hebrew2', 0x30: 'arabic_abjad', 0x31: 'hindi_vowels',
    0x32: 'hindi_consonants', 0x33: 'hindi_numbers', 0x34: 'hindi_counting',
    0x35: 'thai_letters', 0x36: 'thai_numbers', 0x37: 'thai_counting',
    0x38: 'vietnamese_counting', 0x39: 'number_in_dash',
    0x3A: 'russian_lower', 0x3B: 'russian_upper', 0xFF: 'none',
}


def _emit(note, diagnostics, code, location, **details):
    """Keep parser diagnostics bounded while forwarding each retained item."""
    if len(diagnostics) >= MAX_DIAGNOSTICS:
        return
    item = {'code': code, 'location': location, **details}
    diagnostics.append(item)
    if note is not None:
        note(code, location, **details)


def _level(region, offset, ilvl, note, diagnostics):
    """Decode one LVL whose complete extent must fit within region."""
    header = region.region(offset, 28)
    start_at = header.number(0, 4)
    require(start_at <= 0x7FFF, header.location(), 'Invalid LVL start value')
    nfc = header.number(4, 1)
    flags = header.number(5, 1)
    placeholder_positions = list(header.view(6, 9))
    follow = header.number(15, 1)
    indent_saved = int.from_bytes(header.view(16, 4), 'little', signed=True)
    chpx_size = header.number(24, 1)
    papx_size = header.number(25, 1)
    restart_limit = header.number(26, 1)
    require(chpx_size + papx_size <= MAX_LEVEL_PROPERTY_BYTES,
            header.location(24), 'LVL property byte budget exceeded', 'resource_limit')
    cursor = offset + 28
    papx = region.region(cursor, papx_size)
    cursor += papx_size
    chpx = region.region(cursor, chpx_size)
    cursor += chpx_size
    text_count = region.number(cursor, 2)
    require(text_count <= MAX_LEVEL_TEXT_UNITS, region.location(cursor),
            'LVL template text budget exceeded', 'resource_limit')
    text_units = [region.number(cursor + 2 + 2 * index, 2) for index in range(text_count)]
    cursor += 2 + 2 * text_count
    template = bytes(region.view(offset + 28 + papx_size + chpx_size + 2, 2 * text_count))
    text_offset = offset + 28 + papx_size + chpx_size + 2
    try:
        template_text = template.decode('utf-16le', errors='strict')
    except UnicodeDecodeError as exc:
        raise ParseError('corrupt', region.location(text_offset + exc.start),
                         'Invalid UTF-16 LVL template') from exc
    placeholders = []
    ended = False
    for position in placeholder_positions:
        if position == 0:
            ended = True
            continue
        require(not ended, header.location(6), 'Nonzero LVL placeholder after terminator')
        require(position <= text_count, region.location(cursor), 'LVL placeholder outside template')
        level_number = text_units[position - 1]
        require(level_number <= ilvl, region.location(cursor), 'LVL placeholder references a future level')
        placeholders.append({'position_1based': position, 'level': level_number})
    require(0 <= follow <= 2, header.location(15), 'Unsupported LVL number follow value', 'unsupported')
    if nfc in INVALID_NFC:
        _emit(note, diagnostics, 'invalid_number_format', header.location(4), nfc=nfc)
    if nfc not in NFC_NAMES:
        _emit(note, diagnostics, 'unsupported_number_format', header.location(4), nfc=nfc)
    return {
        'level_index': ilvl,
        'start_at': start_at,
        'nfc': nfc,
        'nfc_name': NFC_NAMES.get(nfc),
        'number_sequence': nfc not in (0xFF, 0x17),
        'justification': ('left', 'center', 'right', 'invalid')[flags & 3],
        'legal_numbering': bool(flags & 4),
        'no_restart': bool(flags & 8),
        'restart_limit': restart_limit,
        'indent_saved': indent_saved,
        'number_follow': follow,
        'template_text': template_text,
        'template_placeholders': placeholders,
        'grpprl_papx': papx,
        'grpprl_chpx': chpx,
        'next_offset': cursor,
    }


def _parse_list_table(region, level_tail, note, diagnostics):
    """Decode LSTFs and the separately bounded LVL array."""
    count = region.number(0, 2)
    require(count <= MAX_LISTS, region.location(), 'List count budget exceeded', 'resource_limit')
    expected_size = 2 + count * 28
    require(expected_size == len(region.data), region.location(), 'Invalid PlfLst size')
    lists = []
    ids = set()
    for index in range(count):
        offset = 2 + index * 28
        item = region.region(offset, 28)
        list_id = int.from_bytes(item.view(0, 4), 'little', signed=True)
        require(list_id != -1 and list_id not in ids, item.location(), 'Invalid or duplicate list ID')
        ids.add(list_id)
        style_ids = [item.number(8 + 2 * level, 2)
                     for level in range(9)]
        flags = item.number(26, 1)
        require(not flags & 0xE0, item.location(26), 'Reserved LSTF flags are nonzero')
        lists.append({
            'list_id': list_id,
            'template_id': item.number(4, 4),
            'style_ids': style_ids,
            'simple': bool(flags & 1),
            'auto_number_field': bool(flags & 4),
            'hybrid': bool(flags & 0x10),
            'html_compatibility': item.number(27, 1),
            'levels': {},
        })
    level_bytes = 0
    if level_tail is None:
        if count:
            _emit(note, diagnostics, 'missing_level_array', region.location(len(region.data)),
                  list_count=count)
        return lists, level_bytes
    cursor = 0
    for item in lists:
        level_count = 1 if item['simple'] else 9
        for ilvl in range(level_count):
            require(cursor <= MAX_LEVEL_ARRAY_BYTES, level_tail.location(cursor),
                    'LVL array byte budget exceeded', 'resource_limit')
            parsed = _level(level_tail, cursor, ilvl, note, diagnostics)
            cursor = parsed.pop('next_offset')
            require(cursor <= MAX_LEVEL_ARRAY_BYTES, level_tail.location(cursor),
                    'LVL array byte budget exceeded', 'resource_limit')
            item['levels'][ilvl] = parsed
    level_bytes = cursor
    return lists, level_bytes


def _parse_lfo_table(region, note, diagnostics):
    """Decode bounded LFO entries, per-entry CPs and optional LVL overrides."""
    require(len(region.data) <= MAX_LFO_BYTES, region.location(),
            'PlfLfo byte budget exceeded', 'resource_limit')
    count = region.number(0, 4)
    require(count <= MAX_LFOS, region.location(), 'LFO count budget exceeded', 'resource_limit')
    entries_end = 4 + count * 16
    region.view(0, entries_end)
    entries = []
    for index in range(count):
        offset = 4 + index * 16
        entry = region.region(offset, 16)
        level_count = entry.number(12, 1)
        require(level_count <= 9, entry.location(12), 'LFO level override count exceeds nine')
        entries.append({
            'list_id': int.from_bytes(entry.view(0, 4), 'little', signed=True),
            'level_count': level_count,
            'auto_number_field': entry.number(13, 1),
            'html_compatibility': entry.number(14, 1),
            'start_cp': None,
            'overrides': {},
        })
    cursor = entries_end
    for entry in entries:
        start_cp = region.number(cursor, 4)
        entry['start_cp'] = None if start_cp == 0xFFFFFFFF else start_cp
        cursor += 4
        seen_levels = set()
        for _ in range(entry['level_count']):
            raw_start = region.number(cursor, 4)
            flags = region.number(cursor + 4, 2)
            reserved = region.number(cursor + 6, 2)
            ilvl = flags & 0x0F
            start_override = bool(flags & 0x10)
            formatting_override = bool(flags & 0x20)
            require(ilvl <= 8, region.location(cursor + 4), 'Invalid LFOLVL level')
            require(ilvl not in seen_levels, region.location(cursor + 4), 'Duplicate LFOLVL level')
            seen_levels.add(ilvl)
            cursor += 8
            level = None
            if formatting_override:
                level = _level(region, cursor, ilvl, note, diagnostics)
                cursor = level.pop('next_offset')
            entry['overrides'][ilvl] = {
                'start_at': raw_start,
                'start_override': start_override,
                'formatting_override': formatting_override,
                'compatibility_flags': (flags >> 6) & 0xFF,
                'reserved_flags': reserved,
                'level': level,
            }
    require(cursor == len(region.data), region.location(cursor), 'Unexpected trailing PlfLfo bytes')
    return entries


class ListResolver:
    """Resolve paragraph list references to stored level evidence."""

    def __init__(self, lists, lfos, note, diagnostics, level_bytes, level_tail_size):
        self.lists = lists
        self.lfos = lfos
        self.note = note
        self.diagnostics = diagnostics
        self.level_bytes = level_bytes
        self.level_tail_size = level_tail_size
        self._lists_by_id = {item['list_id']: item for item in lists}

    def _emit(self, code, location, **details):
        _emit(self.note, self.diagnostics, code, location, **details)

    @staticmethod
    def _signed_ilfo(ilfo):
        require(type(ilfo) is int and -32768 <= ilfo <= 0xFFFF,
                {'stage': 'list_reference'}, 'Invalid sprmPIlfo value')
        return ilfo - 0x10000 if ilfo > 0x7FFF else ilfo

    def _resolve(self, ilfo, ilvl):
        signed_ilfo = self._signed_ilfo(ilfo)
        base = {
            'ilfo': signed_ilfo,
            'ilvl': ilvl,
            'preserve_logical_indents': signed_ilfo < 0 and signed_ilfo != -2047,
            'list_count': len(self.lists),
            'lfo_count': len(self.lfos),
            'level_bytes': self.level_bytes,
            'limits': {'lists': MAX_LISTS, 'lfos': MAX_LFOS,
                       'level_text_units': MAX_LEVEL_TEXT_UNITS,
                       'level_property_bytes': MAX_LEVEL_PROPERTY_BYTES,
                       'lfo_bytes': MAX_LFO_BYTES,
                       'level_array_bytes': MAX_LEVEL_ARRAY_BYTES},
        }
        if signed_ilfo in NO_LIST_ILFOS:
            return {'status': 'not_in_list', **base}, None, None, None
        if not 1 <= abs(signed_ilfo) <= MAX_LFOS:
            self._emit('unsupported_ilfo', {'stage': 'list_reference', 'ilfo': signed_ilfo})
            return {'status': 'unsupported', **base}, None, None, None
        index = abs(signed_ilfo) - 1
        if index >= len(self.lfos):
            self._emit('missing_lfo', {'stage': 'list_reference', 'ilfo': signed_ilfo},
                       lfo_index=index + 1)
            return {'status': 'missing', 'lfo_index': index + 1, **base}, None, None, None
        lfo = self.lfos[index]
        result = {'status': 'resolved', 'lfo_index': index + 1,
                  'list_id': lfo['list_id'], 'start_cp': lfo['start_cp'], **base}
        lstf = self._lists_by_id.get(lfo['list_id'])
        if lstf is None:
            self._emit('missing_list_definition', {'stage': 'list_reference', 'ilfo': signed_ilfo},
                       list_id=lfo['list_id'])
            result['status'] = 'missing'
            return result, None, None, lfo
        result['simple_list'] = lstf['simple']
        result['auto_number_field'] = lstf['auto_number_field']
        if type(ilvl) is not int:
            self._emit('unsupported_ilvl', {'stage': 'list_reference', 'ilfo': signed_ilfo},
                       ilvl=ilvl)
            result['status'] = 'unsupported'
            return result, lstf, None, lfo
        if ilvl == 0x0C:
            result['status'] = 'skipped_level'
            return result, lstf, None, lfo
        if not 0 <= ilvl <= 8 or (lstf['simple'] and ilvl != 0):
            self._emit('unsupported_ilvl', {'stage': 'list_reference', 'ilfo': signed_ilfo},
                       ilvl=ilvl, simple_list=lstf['simple'])
            result['status'] = 'unsupported'
            return result, lstf, None, lfo
        level = lstf['levels'].get(ilvl)
        override = lfo['overrides'].get(ilvl)
        if override and override['formatting_override']:
            level = override['level']
        if level is None:
            self._emit('missing_level_definition', {'stage': 'list_reference', 'ilfo': signed_ilfo},
                       list_id=lstf['list_id'], ilvl=ilvl)
            result['status'] = 'missing'
            return result, lstf, None, lfo
        result['linked_style_id'] = None if lstf['style_ids'][ilvl] == 0x0FFF else lstf['style_ids'][ilvl]
        result['level_overrides'] = [
            {'ilvl': level_index,
             'start_at': value['start_at'] if value['start_override'] and not value['formatting_override'] else None,
             'formatting': value['formatting_override']}
            for level_index, value in sorted(lfo['overrides'].items())
        ]
        result['applied_override'] = None
        if override is not None:
            result['applied_override'] = {
                'start_at': override['start_at'] if override['start_override'] and not override['formatting_override'] else None,
                'formatting': override['formatting_override'],
            }
        return result, lstf, level, lfo

    def describe(self, ilfo, ilvl):
        """Return numbering evidence without computing rendered counter text."""
        diagnostic_start = len(self.diagnostics)
        result, _, level, lfo = self._resolve(ilfo, ilvl)
        if level is None:
            result['diagnostics'] = self.diagnostics[diagnostic_start:]
            return result
        override = lfo['overrides'].get(ilvl)
        override_start = (override['start_at'] if override and override['start_override']
                          and not override['formatting_override'] else None)
        result.update({
            'nfc': level['nfc'],
            'nfc_name': level['nfc_name'],
            'number_sequence': level['number_sequence'],
            'start_at': override_start if override_start is not None else level['start_at'],
            'start_at_source': 'lfo_override' if override_start is not None else 'level',
            'restart_after_more_significant_level': not level['no_restart'],
            'restart_limit': level['restart_limit'] if level['no_restart'] else None,
            'template_text': level['template_text'],
            'template_placeholders': level['template_placeholders'],
            'number_follow': level['number_follow'],
            'level_justification': level['justification'],
        })
        result['diagnostics'] = self.diagnostics[diagnostic_start:]
        return result

    def paragraph_formatting(self, ilfo, ilvl):
        """Return the linked style ID and selected level's bounded PAPX PRLs."""
        _, lstf, level, _ = self._resolve(ilfo, ilvl)
        if level is None or lstf is None:
            return None, None
        style_id = lstf['style_ids'][ilvl]
        if style_id == 0x0FFF:
            style_id = None
        return style_id, level['grpprl_papx']


def parse_lists(plf_lst, level_tail, plf_lfo, note):
    """Parse bounded MS-DOC list tables and return a paragraph resolver."""
    require(note is None or callable(note), {'stage': 'lists'}, 'Invalid list diagnostic callback')
    require(level_tail is None or isinstance(level_tail, Region),
            {'stage': 'lists'}, 'Level tail must be a bounded Region')
    diagnostics = []
    lists = []
    lfos = []
    level_bytes = 0
    level_tail_size = len(level_tail.data) if isinstance(level_tail, Region) else 0
    if plf_lst is not None:
        require(isinstance(plf_lst, Region), {'stage': 'lists'}, 'PlfLst must be a bounded Region')
        if level_tail is not None:
            require(isinstance(level_tail, Region), plf_lst.location(), 'Level tail must be a bounded Region')
        lists, level_bytes = _parse_list_table(plf_lst, level_tail, note, diagnostics)
    if plf_lfo is not None:
        require(isinstance(plf_lfo, Region), {'stage': 'lists'}, 'PlfLfo must be a bounded Region')
        lfos = _parse_lfo_table(plf_lfo, note, diagnostics)
    return ListResolver(lists, lfos, note, diagnostics, level_bytes, level_tail_size)
